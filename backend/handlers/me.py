import json
import os

from botocore.exceptions import ClientError

from common.core import HttpError, body, client, response, user
from common.db_helper import get, new_item, pack
from handlers._v5 import VN_TIMEZONE, http_endpoint

_PREFERENCES = ("weeklyReportEnabled", "notifyEmail", "dailyReminderEnabled")
_PROFILE_FIELDS = ("email", "displayName", "timezone", *_PREFERENCES)


@http_endpoint
def lambda_handler(event):
    """Đọc hoặc cập nhật hồ sơ và tùy chọn thông báo của người dùng."""
    sub, claims = user(event)
    stored = get(sub, "PROFILE")
    current = {"email": "", "displayName": "", "timezone": VN_TIMEZONE,
               **dict.fromkeys(_PREFERENCES, False), **(stored or {})}
    if isinstance(claims.get("email"), str) and claims["email"]:
        current["email"] = claims["email"]
    route = event["httpMethod"], event["resource"]
    if route == ("GET", "/me"):
        return response(200, {key: current[key] for key in _PROFILE_FIELDS})
    if route != ("PUT", "/me"):
        raise HttpError(404, "Không tìm thấy đường dẫn.")
    data = body(event)
    if data.keys() - {"displayName", *_PREFERENCES}:
        raise HttpError(400, "Có trường hồ sơ không được phép sửa.")
    if "displayName" in data and not isinstance(data["displayName"], str):
        raise HttpError(400, "Tên hiển thị phải là văn bản.")
    if any(type(data[key]) is not bool for key in _PREFERENCES if key in data):
        raise HttpError(400, "Tùy chọn thông báo phải là giá trị boolean.")
    result = {**current, **data}
    if result["notifyEmail"] and (not current["notifyEmail"] or current["email"] != (stored or {}).get("email")):
        if not claims.get("email") or str(claims.get("email_verified", "")).lower() != "true":
            raise HttpError(400, "Cần xác nhận email trước khi bật nhận thông báo.")
        client("sns").subscribe(TopicArn=os.environ["SNS_TOPIC_ARN"], Protocol="email", Endpoint=claims["email"],
                                Attributes={"FilterPolicy": json.dumps({"userId": [sub]})})
    fields = {key: result[key] for key in _PROFILE_FIELDS}
    _save_profile(sub, fields, stored)
    return response(200, fields)


def _save_profile(sub, fields, stored):
    names = {f"#p{index}": field for index, field in enumerate(_PROFILE_FIELDS)}
    values = {f":new{index}": fields[field] for index, field in enumerate(_PROFILE_FIELDS)}
    sets = [f"#p{index} = :new{index}" for index in range(len(_PROFILE_FIELDS))]
    removes = []
    conditions = ["attribute_exists(PK)" if stored else "attribute_not_exists(PK)"]
    if stored:
        for index, field in enumerate(_PROFILE_FIELDS):
            if field in stored:
                values[f":old{index}"] = stored[field]
                conditions.append(f"#p{index} = :old{index}")
            else:
                conditions.append(f"attribute_not_exists(#p{index})")

    indexes = ((fields["weeklyReportEnabled"], "GSI1", "PROFILE", sub),
               (fields["dailyReminderEnabled"], "GSI2", "REMINDER", f"USER#{sub}"))
    for enabled, index, partition, sort in indexes:
        keys = [f"{index}PK", f"{index}SK"]
        if enabled:
            for key, value in zip(keys, (partition, sort)):
                values[f":{key}"] = value
                sets.append(f"{key} = :{key}")
        else:
            removes.extend(keys)
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)
    try:
        client("dynamodb").update_item(TableName=os.environ["TABLE_NAME"], Key=pack(new_item(sub, "PROFILE")),
                                       UpdateExpression=expression, ConditionExpression=" AND ".join(conditions),
                                       ExpressionAttributeNames=names, ExpressionAttributeValues=pack(values))
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise HttpError(409, "Hồ sơ đã thay đổi. Hãy tải lại.") from error
