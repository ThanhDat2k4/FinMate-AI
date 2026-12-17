import os
from decimal import Decimal

from botocore.exceptions import ClientError

from common.core import HttpError, body, client, response, user
from common.db_helper import new_item, pack, query
from handlers._v5 import clock, http_endpoint, integer_param, route_params


@http_endpoint
def lambda_handler(event):
    """Liệt kê và đánh dấu thông báo trong phân vùng người dùng đã xác thực."""
    sub, _ = user(event)
    _, params = route_params(event)
    route = event["httpMethod"], event["resource"]
    now = Decimal(int(clock().timestamp()))
    if route == ("GET", "/notifications"):
        limit = int(integer_param(params.get("limit", "20")))
        items, unread = [], 0
        for row in query(sub, prefix="NOTIF#"):
            if row["ttl"] <= now:
                continue
            unread += row["read"] is False
            if len(items) < limit:
                items.append({"id": row["SK"], **{key: row[key] for key in ("type", "message", "read", "ttl")}})
        return response(200, {"items": items, "unreadCount": unread})
    if route != ("POST", "/notifications/read"):
        raise HttpError(404, "Không tìm thấy đường dẫn.")
    data = body(event)
    if "ids" in data:
        ids = data["ids"]
        if not isinstance(ids, list) or any(not isinstance(sk, str) or not sk.startswith("NOTIF#") for sk in ids):
            raise HttpError(400, "Danh sách ID thông báo không hợp lệ.")
        keys = dict.fromkeys(ids)
    else:
        keys = (row["SK"] for row in query(sub, prefix="NOTIF#") if row["read"] is False and row["ttl"] > now)
    return response(200, {"updated": sum(_mark_read(sub, sk, now) for sk in keys)})


def _mark_read(sub, sk, now):
    try:
        client("dynamodb").update_item(
            TableName=os.environ["TABLE_NAME"], Key=pack(new_item(sub, sk)), UpdateExpression="SET #r = :yes",
            ConditionExpression="#r = :no AND #ttl > :now", ExpressionAttributeNames={"#r": "read", "#ttl": "ttl"},
            ExpressionAttributeValues=pack({":yes": True, ":no": False, ":now": now}),
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return 0
    return 1
