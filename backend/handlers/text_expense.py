from collections import Counter
from datetime import date, datetime, timedelta
from unicodedata import normalize
from uuid import uuid4
from zoneinfo import ZoneInfo

from common.bedrock_helper import InvalidExtraction, extract, parse_expenses
from common.core import LOG, HttpError, body, endpoint, user
from common.db_helper import check_dedupe, save_expenses, text_result
from common.voice_amounts import AMOUNT, explicit_expense_parts
from handlers._v5 import created_endpoint, update_job


@created_endpoint
def lambda_handler_v5(event):
    """Giữ chỗ một lượt AI và trả bản nháp chi tiêu từ văn bản."""
    sub, _ = user(event)
    data = body(event)
    value = data.get("text")
    if not isinstance(value, str) or not value.strip():
        raise HttpError(400, "Cần nhập nội dung khoản chi.")
    headers = {key.lower(): val for key, val in (event.get("headers") or {}).items()}
    key = headers.get("idempotency-key")
    if not isinstance(key, str) or not key.strip() or len(key) > 128:
        raise HttpError(400, "Idempotency-Key không hợp lệ.")
    hint = data.get("spentDateHint")
    if hint is not None:
        try:
            if date.fromisoformat(hint).isoformat() != hint:
                raise ValueError
        except (TypeError, ValueError):
            raise HttpError(400, "Ngày gợi ý phải có dạng YYYY-MM-DD.") from None

    job_id = str(uuid4())
    job = check_dedupe(sub, key, job={"jobId": job_id, "sourceType": "TEXT", "status": "PROCESSING"},
                       charge_daily_quota=True)
    if job["jobId"] == job_id:
        today = datetime.fromisoformat(job["createdAt"]).astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).date()
        try:
            draft = parse_expenses("TEXT", {"text": value, "spentDateHint": hint}, today, today - timedelta(days=1))
        except Exception as error:
            code = "AI_PARSE_ERROR" if isinstance(error, InvalidExtraction) else "INTERNAL"
            update_job(sub, job_id, "PROCESSING", "FAILED", error=code)
            raise
        job = update_job(sub, job_id, "PROCESSING", "PREVIEW", draft=draft)
    if job and job["status"] == "FAILED":
        raise HttpError(500, "Lượt xử lý trước đã thất bại. Hãy thử với khóa yêu cầu mới.")
    if not job or job["status"] != "PREVIEW":
        raise HttpError(409, "Yêu cầu trùng đang được xử lý hoặc job đã đổi trạng thái.")
    return {name: job[name] for name in ("jobId", "status", "draft")}
