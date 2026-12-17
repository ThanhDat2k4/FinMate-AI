import os
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from common.core import LOG, USER_PATTERN, client
from common.db_helper import commit, get, new_item, pack, put_op, unpack
from handlers._v5 import VN_TIMEZONE, clock

_MESSAGE = "Hôm nay bạn chưa ghi chi tiêu nào. Ghi nhanh một khoản để không quên nhé."
_SUBJECT = "FinMate AI: Nhắc ghi chép chi tiêu"


def lambda_handler(event, context):
    """Nhắc ghi chép tối đa một lần mỗi ngày theo giờ Việt Nam."""
    issued = clock()
    day = issued.date()
    if scheduled := event.get("scheduledTime"):
        intended = datetime.fromisoformat(scheduled)
        if intended.tzinfo is None:
            raise ValueError("daily_schedule_requires_timezone")
        if intended.astimezone(ZoneInfo(VN_TIMEZONE)).date() != day:
            LOG.info("operation=daily_reminder outcome=skipped_stale_schedule")
            return {"reminded": 0}

    reminded = failures = 0
    for sub in _enabled_users():
        try:
            reminded += _remind(sub, day, issued)
        except Exception as error:
            failures += 1
            LOG.error("operation=daily_reminder failure=%s", type(error).__name__)
    LOG.info("operation=daily_reminder reminded=%d failures=%d", reminded, failures)
    if failures:
        raise RuntimeError("daily_reminder_retry")
    return {"reminded": reminded}


def _enabled_users():
    pages = client("dynamodb").get_paginator("query").paginate(
        TableName=os.environ["TABLE_NAME"], IndexName="GSI2", KeyConditionExpression="GSI2PK = :reminder",
        ExpressionAttributeValues=pack({":reminder": "REMINDER"}),
    )
    for page in pages:
        for item in map(unpack, page["Items"]):
            prefix, _, sub = item["PK"].partition("#")
            if prefix == "USER" and item["SK"] == "PROFILE" and USER_PATTERN.fullmatch(sub):
                yield sub


def _has_transaction(sub, day):
    dynamodb = client("dynamodb")
    for kind in ("EXPENSE", "INCOME"):
        page = dynamodb.query(
            TableName=os.environ["TABLE_NAME"], ConsistentRead=True, Limit=1, Select="COUNT",
            KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=pack({":pk": f"USER#{sub}", ":prefix": f"{kind}#{day}#"}),
        )
        if page["Count"]:
            return True
    return False


def _remind(sub, day, issued):
    profile = get(sub, "PROFILE") or {}
    marker = f"REMINDER#{day}"
    if profile.get("dailyReminderEnabled") is not True or get(sub, marker) or _has_transaction(sub, day):
        return 0

    sent = new_item(sub, marker, sentAt=issued.isoformat(), ttl=Decimal(int((issued + timedelta(days=7)).timestamp())))
    notice = new_item(sub, f"NOTIF#{issued.isoformat()}#{uuid4()}", type="DAILY_REMINDER",
                      message=_MESSAGE, read=False, ttl=Decimal(int((issued + timedelta(days=60)).timestamp())))
    enabled = {"ConditionCheck": {"TableName": os.environ["TABLE_NAME"], "Key": pack(new_item(sub, "PROFILE")),
                                 "ConditionExpression": "dailyReminderEnabled = :enabled",
                                 "ExpressionAttributeValues": pack({":enabled": True})}}
    if not commit([enabled, put_op(sent, "attribute_not_exists(PK)"), put_op(notice, "attribute_not_exists(PK)")]):
        current = get(sub, "PROFILE") or {}
        if current.get("dailyReminderEnabled") is not True or get(sub, marker):
            return 0
        raise RuntimeError("daily_reminder_write_conflict")

    if profile.get("notifyEmail") is True:
        try:
            current = get(sub, "PROFILE") or {}
            if current.get("dailyReminderEnabled") is True and current.get("notifyEmail") is True:
                client("sns", short_timeout=True).publish(
                    TopicArn=os.environ["SNS_TOPIC_ARN"], Subject=_SUBJECT, Message=_MESSAGE,
                    MessageAttributes={"userId": {"DataType": "String", "StringValue": sub}},
                )
        except Exception as error:
            LOG.error("operation=daily_reminder_email failure=%s", type(error).__name__)
    return 1
