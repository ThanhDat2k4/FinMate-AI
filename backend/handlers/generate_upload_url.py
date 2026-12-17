import os
import time
from datetime import timezone
from uuid import uuid4

from botocore.exceptions import ClientError

from common.core import CATEGORIES, HttpError, MEDIA, body, client, endpoint, now, positive_amount, stamp, user
from common.db_helper import get, new_item, pack, put, put_job, query, save_expenses
from common.media import created, job_key, parse_key
from handlers._v5 import created_endpoint

UPLOAD_URL_SECONDS = 300
_V5_UPLOADS = {
    "receipt": ("receipts", 5 * 1024 * 1024, {"image/jpeg": "jpg", "image/png": "jpg"}),
    "voice": ("voices", 10 * 1024 * 1024, {"audio/webm": "webm", "audio/mp4": "mp4"}),
}


@created_endpoint
def lambda_handler_v5(event):
    """Cấp presigned POST và tạo job tải lên trong phạm vi Cognito."""
    sub, _ = user(event)
    data = body(event)
    kind, content_type, size = data.get("type"), data.get("contentType"), data.get("sizeBytes")
    if not isinstance(kind, str) or kind not in _V5_UPLOADS or not isinstance(content_type, str):
        raise HttpError(400, "Loại tệp không được hỗ trợ.")
    directory, limit, formats = _V5_UPLOADS[kind]
    if content_type not in formats:
        raise HttpError(400, "Định dạng tệp không được hỗ trợ.")
    if type(size) is not int or not 1 <= size <= limit:
        raise HttpError(400, "Kích thước tệp ngoài giới hạn cho phép.")
    job_id = str(uuid4())
    key = f"{directory}/{sub}/{job_id}.{formats[content_type]}"
    form = client("s3").generate_presigned_post(
        Bucket=os.environ["BUCKET_NAME"], Key=key, ExpiresIn=UPLOAD_URL_SECONDS,
        Fields={"Content-Type": content_type},
        Conditions=[["content-length-range", 1, size], {"Content-Type": content_type}],
    )
    put_job(sub, {"jobId": job_id, "sourceType": kind.upper(), "status": "AWAITING_UPLOAD", "s3Key": key},
            charge_daily_quota=True)
    return {"jobId": job_id, "uploadUrl": form["url"], "fields": form["fields"], "s3Key": key,
            "expiresIn": UPLOAD_URL_SECONDS}
