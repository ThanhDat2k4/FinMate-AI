import os
import re
from datetime import datetime
from decimal import Decimal
from functools import wraps
from urllib.parse import unquote_plus
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError

from common.core import LOG, HttpError, client, response
from common.db_helper import _date_string, _positive_integer, get, new_item, pack, unpack


_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_MEDIA_KEY = re.compile(rf"(receipts|voices)/({_UUID})/({_UUID})\.(jpg|webm|mp4)")
_ERROR_CODES = {400: "VALIDATION_ERROR", 401: "UNAUTHORIZED", 404: "NOT_FOUND",
                409: "CONFLICT", 429: "QUOTA_EXCEEDED"}
DEFAULT_CATEGORIES = {"food": "Ăn uống", "groceries": "Siêu thị & Sinh hoạt", "study": "Học tập",
                      "transport": "Di chuyển", "entertainment": "Giải trí", "other": "Khác"}
VN_TIMEZONE = "Asia/Ho_Chi_Minh"


def created_endpoint(handler):
    """Trả HTTP 201 hoặc lỗi theo hợp đồng API v5."""
    @http_endpoint
    @wraps(handler)
    def created(event):
        return response(201, handler(event))
    return created


def http_endpoint(handler):
    """Đóng gói lỗi HTTP v5 và giữ mã trạng thái của từng thao tác."""
    @wraps(handler)
    def wrapped(event, context):
        try:
            return handler(event)
        except HttpError as error:
            return response(error.status, {"error": {"code": _ERROR_CODES.get(error.status, "INTERNAL"),
                                                    "message": str(error)}})
        except Exception as error:
            LOG.error("operation=%s failure=%s", handler.__module__, type(error).__name__)
            return response(500, {"error": {"code": "INTERNAL", "message": "Có lỗi khi xử lý. Hãy thử lại."}})
    return wrapped


def clock():
    """Lấy thời điểm hiện tại theo múi giờ Việt Nam."""
    return datetime.now(ZoneInfo(VN_TIMEZONE))


def month_key(value):
    """Kiểm tra tháng YYYY-MM theo lịch Việt Nam."""
    return _date_string(f"{value}-01")[:7]


def route_params(event):
    """Lấy path và query parameters từ sự kiện API Gateway."""
    return event.get("pathParameters") or {}, event.get("queryStringParameters") or {}


def public_row(item):
    """Trả bản ghi công khai và khóa sắp xếp dùng cho thao tác tiếp theo."""
    return {"sk": item["SK"], **{key: value for key, value in item.items() if key not in {"PK", "SK"}}}


def integer_param(value):
    """Chuyển số nguyên dương trong query thành Decimal."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+", value):
        raise HttpError(400, "Cần cung cấp số nguyên dương hợp lệ.")
    return _positive_integer(int(value))


def validate_category(user_id, category):
    """Kiểm tra danh mục mặc định hoặc danh mục riêng của đúng người dùng."""
    if not isinstance(category, str) or (
            category not in DEFAULT_CATEGORIES and not get(user_id, f"CATEGORY#{category}")):
        raise HttpError(400, "Danh mục không hợp lệ.")
    return category


def category_write_ops(user_id, categories):
    """Tăng phiên bản danh mục tùy chỉnh trong cùng giao dịch gán khoản chi."""
    return [{"Update": {
        "TableName": os.environ["TABLE_NAME"], "Key": pack(new_item(user_id, f"CATEGORY#{category}")),
        "UpdateExpression": "ADD #v :one", "ConditionExpression": "attribute_exists(PK)",
        "ExpressionAttributeNames": {"#v": "version"},
        "ExpressionAttributeValues": pack({":one": Decimal(1)}),
    }} for category in sorted(set(categories) - DEFAULT_CATEGORIES.keys())]


def expense_fields(user_id, data, *, partial=False):
    """Kiểm tra các trường được phép ghi cho khoản chi v5."""
    allowed = {"spentDate", "merchant", "categoryId", "amount", "note"}
    if not partial:
        allowed.add("items")
    if not isinstance(data, dict) or data.keys() - allowed:
        raise HttpError(400, "Dữ liệu khoản chi không hợp lệ.")
    if not partial and not {"merchant", "categoryId", "amount"} <= data.keys():
        raise HttpError(400, "Cần nhập tên, danh mục và số tiền.")
    fields = dict(data)
    if "spentDate" in data:
        fields["spentDate"] = _date_string(data["spentDate"])
    if "amount" in data:
        fields["amount"] = _positive_integer(data["amount"])
    if "categoryId" in data:
        fields["categoryId"] = validate_category(user_id, data["categoryId"])
    if "merchant" in data and (not isinstance(data["merchant"], str) or not data["merchant"].strip()):
        raise HttpError(400, "Cần nhập tên khoản chi.")
    if "note" in data and not isinstance(data["note"], str):
        raise HttpError(400, "Ghi chú phải là văn bản.")
    if "items" in data:
        if not isinstance(data["items"], list) or any(
                not isinstance(item, dict) or set(item) != {"name", "amount"} or not isinstance(item["name"], str)
                for item in data["items"]):
            raise HttpError(400, "Danh sách dòng chi không hợp lệ.")
        fields["items"] = [{"name": item["name"], "amount": _positive_integer(item["amount"])} for item in data["items"]]
    return fields


def refresh_alerts(user_id, months, **options):
    """Kiểm tra cảnh báo sau khi thao tác tài chính đã được ghi."""
    from common.budget_alert import check_budget_alerts

    for month in sorted(set(months)):
        try:
            check_budget_alerts(user_id, month, **options)
        except Exception as error:
            LOG.error("operation=budget_alert failure=%s", type(error).__name__)


def media_key(key, directory):
    """Lấy chủ job và ID từ khóa S3 v5 có đúng tiền tố và định dạng."""
    match = _MEDIA_KEY.fullmatch(key)
    if not match or match[1] != directory or (directory == "receipts") != (match[4] == "jpg"):
        return None
    return match[2], match[3], match[4]


def media_records(event, directory):
    """Lọc sự kiện tạo đối tượng S3 cho đúng bucket và luồng v5."""
    bucket = os.environ["BUCKET_NAME"]
    for record in event.get("Records", []):
        if not record.get("eventName", "").startswith("ObjectCreated:") or record.get("eventSource") != "aws:s3":
            continue
        s3 = record.get("s3", {})
        if s3.get("bucket", {}).get("name") != bucket:
            continue
        key = unquote_plus(s3.get("object", {}).get("key", ""))
        if identity := media_key(key, directory):
            yield key, *identity


def update_job(user_id, job_id, before, after, *, match_fields=None, **fields):
    """Cập nhật trạng thái và dữ liệu job trong một lần ghi có điều kiện."""
    names = {"#state": "status"}
    values = {":before": before, ":after": after, ":updated": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat()}
    assignments = ["#state = :after", "updatedAt = :updated"]
    conditions = ["#state = :before"]
    for index, (field, value) in enumerate(fields.items()):
        names[f"#set{index}"] = field
        values[f":set{index}"] = value
        assignments.append(f"#set{index} = :set{index}")
    for index, (field, value) in enumerate((match_fields or {}).items()):
        names[f"#match{index}"] = field
        values[f":match{index}"] = value
        conditions.append(f"#match{index} = :match{index}")
    try:
        result = client("dynamodb").update_item(
            TableName=os.environ["TABLE_NAME"], Key=pack(new_item(user_id, f"JOB#{job_id}")),
            UpdateExpression="SET " + ", ".join(assignments), ConditionExpression=" AND ".join(conditions),
            ExpressionAttributeNames=names, ExpressionAttributeValues=pack(values), ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        LOG.info("jobId=%s", job_id)
        return None
    return unpack(result["Attributes"])
