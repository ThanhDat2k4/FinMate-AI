import hashlib
import os
import time
from datetime import datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from botocore.exceptions import BotoCoreError, ClientError

from common.core import LOG, HttpError, client
from common.db_helper import commit, get, new_item, pack, put_op, query_month


def subscribe(sub, claims):
    email = claims.get("email", "")
    if not email or str(claims.get("email_verified", "")).lower() != "true":
        raise HttpError(400, "Hãy xác nhận email trong Cognito trước khi bật cảnh báo.")
    if len(email) > 254:
        raise HttpError(400, "Địa chỉ email không hợp lệ.")
    previous = get(sub, "PROFILE")
    if previous and previous["email"] == email:
        return previous
    recipient = hashlib.sha256(f"{sub}:{email}".encode()).hexdigest()[:40]
    topic = client("sns").create_topic(Name=os.environ["TOPIC_PREFIX"] + recipient)["TopicArn"]
    client("sns").subscribe(TopicArn=topic, Protocol="email", Endpoint=email)
    return new_item(sub, "PROFILE", email=email, snsTopicArn=topic)


def claim_notice(sub, sk, now):
    token = uuid4().hex
    try:
        client("dynamodb").update_item(
            TableName=os.environ["TABLE_NAME"], Key=pack(new_item(sub, sk)),
            UpdateExpression="SET leaseUntil = :until, leaseToken = :token",
            ConditionExpression="#state = :pending AND (attribute_not_exists(leaseUntil) OR leaseUntil < :now)",
            ExpressionAttributeNames={"#state": "status"},
            ExpressionAttributeValues=pack({
                ":pending": "PENDING", ":now": now, ":until": now + 90, ":token": token,
            }),
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return None
        raise
    return token


def finish_notice(sub, sk, token, status):
    expression = "REMOVE leaseUntil, leaseToken"
    values = {":token": token}
    names = {}
    if status:
        expression = "SET #state = :state " + expression + ", noticeQueue, queuedAt"
        values[":state"] = status
        names["#state"] = "status"
    client("dynamodb").update_item(
        TableName=os.environ["TABLE_NAME"], Key=pack(new_item(sub, sk)),
        UpdateExpression=expression, ConditionExpression="leaseToken = :token",
        ExpressionAttributeValues=pack(values), **({"ExpressionAttributeNames": names} if names else {}),
    )


def deliver(item):
    sub, sk = item["PK"].split("#", 1)[1], item["SK"]
    now = int(time.time())
    token = claim_notice(sub, sk, now)
    if not token:
        return
    result = None
    try:
        current = get(sub, sk)
        profile = get(sub, "PROFILE")
        if now >= current["queuedAt"] + 86400:
            result = "EXPIRED"
        elif not profile:
            result = "NO_RECIPIENT"
        else:
            sns = client("sns")
            pages = sns.get_paginator("list_subscriptions_by_topic").paginate(TopicArn=profile["snsTopicArn"])
            subscriptions = (row for page in pages for row in page["Subscriptions"])
            confirmed = any(row.get("Endpoint") == profile["email"] and row.get("SubscriptionArn", "").startswith("arn:")
                            for row in subscriptions)
            if confirmed:
                sns.publish(TopicArn=profile["snsTopicArn"], Subject=current["subject"], Message=current["message"])
                result = "SENT"
                LOG.info("operation=notice_delivery outcome=published")
    finally:
        finish_notice(sub, sk, token, result)


def check_budget_alerts(user_id, month_key, *, previous_limit=None):
    """Ghi cảnh báo v5 một lần mỗi ngưỡng và chỉ đặt lại cờ khi tăng hạn mức."""
    if previous_limit is not None:
        if type(previous_limit) not in (int, Decimal):
            raise HttpError(400, "Hạn mức trước phải là số nguyên VND.")
        previous_limit = Decimal(previous_limit)
        if (not previous_limit.is_finite() or previous_limit < 0
                or previous_limit != previous_limit.to_integral_value()):
            raise HttpError(400, "Hạn mức trước phải là số nguyên VND.")
    sk = f"BUDGET#{month_key}"
    for attempt in range(8):
        budget = get(user_id, sk)
        if not budget or budget["monthlyLimit"] <= 0:
            return
        limit = budget["monthlyLimit"]
        raised_limit = previous_limit is not None and limit > previous_limit
        total = sum((row["amount"] for row in query_month(user_id, month_key, "EXPENSE")), Decimal(0))
        created = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
        values = {":version": budget["version"], ":nextVersion": budget["version"] + Decimal(1), ":limit": limit}
        assignments = ["#v = :nextVersion"]
        conditions = ["#v = :version", "monthlyLimit = :limit"]
        notices = []
        for threshold in (80, 100):
            flag = f"alertSent{threshold}"
            previous = budget[flag]
            above = total * 100 >= limit * threshold
            current = above if raised_limit else previous or above
            if current == previous:
                continue
            assignments.append(f"{flag} = :new{threshold}")
            conditions.append(f"{flag} = :old{threshold}")
            values.update({f":old{threshold}": previous, f":new{threshold}": current})
            if current:
                spent_vnd = f"{total:,.0f}".replace(",", ".")
                limit_vnd = f"{limit:,.0f}".replace(",", ".")
                message = (f"FinMate: Bạn đã dùng {threshold}% ngân sách tháng {month_key} "
                           f"({spent_vnd}đ / {limit_vnd}đ).")
                notices.append(new_item(user_id, f"NOTIF#{created.isoformat()}#{uuid4()}",
                                        type=f"BUDGET_{threshold}", message=message, read=False,
                                        ttl=Decimal(int(created.timestamp()) + 60 * 86400)))
        if len(assignments) == 1:
            return

        profile = get(user_id, "PROFILE") if notices else None
        topic = os.environ["SNS_TOPIC_ARN"] if profile and profile.get("notifyEmail") is True else None
        operations = [{"Update": {
            "TableName": os.environ["TABLE_NAME"], "Key": pack(new_item(user_id, sk)),
            "UpdateExpression": "SET " + ", ".join(assignments),
            "ConditionExpression": " AND ".join(conditions), "ExpressionAttributeNames": {"#v": "version"},
            "ExpressionAttributeValues": pack(values),
        }}]
        operations.extend(put_op(notice_row, "attribute_not_exists(PK)") for notice_row in notices)
        if commit(operations):
            break
        time.sleep(0.015 * (attempt + 1))
    else:
        raise HttpError(503, "Đang có nhiều cập nhật ngân sách. Hãy thử lại.")

    if not topic:
        return
    # Boto3 cũng không thử lại Publish khi kết quả gửi không xác định.
    sns = client("sns", short_timeout=True)
    failure = None
    for notice_row in notices:
        try:
            sns.publish(TopicArn=topic, Subject=f"FinMate: Cảnh báo ngân sách {month_key}",
                        Message=notice_row["message"],
                        MessageAttributes={"userId": {"DataType": "String", "StringValue": user_id}})
        except (BotoCoreError, ClientError) as error:
            failure = failure or error
    if failure is not None:
        raise failure
