import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache, wraps

import boto3
from botocore.config import Config

VN = timezone(timedelta(hours=7))
CATEGORIES = ("Ăn uống", "Siêu thị & Sinh hoạt", "Học tập", "Di chuyển", "Giải trí", "Khác")
INCOME_CATEGORIES = ("Lương", "Học bổng", "Hỗ trợ", "Thưởng", "Khác")
LOG = logging.getLogger("finmate")
LOG.setLevel(logging.INFO)
MAX_VND = 1_000_000_000
USER_PATTERN = re.compile(r"[0-9a-fA-F-]{36}")
MEDIA = {"receipt": {"image/jpeg": "jpg"}, "voice": {
    "audio/webm": "webm", "audio/mp4": "mp4", "audio/ogg": "ogg",
}}


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@lru_cache
def client(service, *, short_timeout=False):
    if service == "s3":
        return boto3.client(service, config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "virtual", "us_east_1_regional_endpoint": "regional"},
        ))
    if short_timeout:
        return boto3.client(service, config=Config(connect_timeout=2, read_timeout=6,
                                                   retries={"total_max_attempts": 1}))
    return boto3.client(service)


def now():
    return datetime.now(VN)


def stamp(value):
    return value.astimezone(VN).isoformat(timespec="microseconds")


def user(event):
    claims = event.get("requestContext", {}).get("authorizer", {}).get("claims") or {}
    sub = claims.get("sub", "")
    if not USER_PATTERN.fullmatch(sub) or claims.get("token_use") != "id":
        raise HttpError(401, "Phiên đăng nhập không hợp lệ.")
    return sub, claims


def body(event):
    try:
        data = json.loads(event.get("body") or "{}")
        if isinstance(data, dict):
            return data
    except (ValueError, TypeError):
        pass
    raise HttpError(400, "Dữ liệu JSON không hợp lệ.")


def month(value):
    if value is None:
        return now().strftime("%Y-%m")
    if not isinstance(value, str) or not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", value):
        raise HttpError(400, "Tháng phải có định dạng YYYY-MM.")
    return value


def positive_amount(value):
    return type(value) is int and 0 < value <= MAX_VND


def _encode(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(type(value).__name__)


def response(status, payload):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173"),
            "Cache-Control": "no-store",
        },
        "body": json.dumps(payload, ensure_ascii=False, default=_encode),
    }


def endpoint(handler):
    @wraps(handler)
    def wrapped(event, context):
        try:
            return response(200, handler(event))
        except HttpError as error:
            return response(error.status, {"message": str(error)})
        except Exception as error:
            LOG.error("operation=%s failure=%s", handler.__module__, type(error).__name__)
            return response(500, {"message": "Có lỗi khi xử lý. Hãy thử lại."})
    return wrapped
