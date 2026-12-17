import json
import os
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from common.bedrock_helper import InvalidExtraction, build_weekly_summary, weekly_advice
from common.core import LOG, USER_PATTERN, VN, client, now
from common.db_helper import commit, enqueue, get, new_item, pack, profiles, put_op, query, summarize, unpack
from handlers._v5 import VN_TIMEZONE, clock


def lambda_handler_v5(event, context):
    """Tạo báo cáo tuần đúng kỳ và gửi email tối đa một lần cho mỗi người."""
    scheduled = event.get("scheduledTime") or event.get("time")
    timestamp = datetime.fromisoformat(scheduled) if scheduled else clock()
    if timestamp.tzinfo is None:
        raise ValueError("weekly_schedule_requires_timezone")
    day = timestamp.astimezone(ZoneInfo(VN_TIMEZONE)).date()
    end = day - timedelta(days=(day.weekday() + 1) % 7)
    start = end - timedelta(days=6)
    failures = 0
    for sub in _enabled_users():
        try:
            _send_report(sub, start, end)
        except Exception as error:
            failures += 1
            LOG.error("operation=weekly_report failure=%s", type(error).__name__)
    if failures:
        raise RuntimeError("weekly_report_retry")


def _enabled_users():
    paginator = client("dynamodb").get_paginator("query")
    for page in paginator.paginate(
        TableName=os.environ["TABLE_NAME"], IndexName="GSI1", KeyConditionExpression="GSI1PK = :profile",
        ExpressionAttributeValues=pack({":profile": "PROFILE"}),
    ):
        for item in page["Items"]:
            profile = unpack(item)
            prefix, _, sub = profile["PK"].partition("#")
            if prefix == "USER" and profile["SK"] == "PROFILE" and USER_PATTERN.fullmatch(sub):
                yield sub


def _report_data(sub, start, end):
    previous_start = start - timedelta(days=7)
    pages = client("dynamodb").get_paginator("query").paginate(
        TableName=os.environ["TABLE_NAME"], ConsistentRead=True,
        KeyConditionExpression="PK = :pk AND SK BETWEEN :first AND :last",
        ExpressionAttributeValues=pack({
            ":pk": f"USER#{sub}", ":first": f"EXPENSE#{previous_start}#",
            ":last": f"EXPENSE#{end}#~",
        }),
    )
    totals = defaultdict(Decimal)
    previous = Decimal(0)
    days = set()
    for page in pages:
        for item in map(unpack, page["Items"]):
            if item["spentDate"] < start.isoformat():
                previous += item["amount"]
                continue
            days.add(item["spentDate"])
            totals[item["categoryId"]] += item["amount"]
    top = sorted(totals.items(), key=lambda entry: (-entry[1], entry[0]))[:3]
    return {
        "totalSpent": int(sum(totals.values(), Decimal(0))), "previousTotalSpent": int(previous),
        "topCategories": [{"categoryId": category, "amount": int(amount)} for category, amount in top],
        "daysWithExpenses": len(days),
    }


def _send_report(sub, start, end):
    profile = next(query(sub, prefix="PROFILE"), None)
    if not profile or profile["SK"] != "PROFILE" or profile.get("weeklyReportEnabled") is not True:
        return
    marker = f"REPORT#{start}"
    if next(query(sub, prefix=marker), None):
        return
    message = build_weekly_summary(json.dumps(_report_data(sub, start, end), ensure_ascii=False))
    issued = clock()
    report = new_item(sub, marker, sentAt=issued.isoformat())
    notice = new_item(sub, f"NOTIF#{issued.isoformat()}#{uuid4()}", type="WEEKLY_REPORT",
                      message=message, read=False, ttl=Decimal(int((issued + timedelta(days=60)).timestamp())))
    if not commit([put_op(report, "attribute_not_exists(PK)"), put_op(notice, "attribute_not_exists(PK)")]):
        if next(query(sub, prefix=marker), None):
            return
        raise RuntimeError("weekly_report_write_conflict")
    profile = next(query(sub, prefix="PROFILE"), None)
    if profile and profile.get("notifyEmail") is True:
        try:
            client("sns", short_timeout=True).publish(
                TopicArn=os.environ["SNS_TOPIC_ARN"], Subject=f"FinMate AI: Tổng kết tuần {end:%d/%m/%Y}",
                Message=message, MessageAttributes={"userId": {"DataType": "String", "StringValue": sub}},
            )
        except Exception as error:
            LOG.error("operation=weekly_email failure=%s", type(error).__name__)
