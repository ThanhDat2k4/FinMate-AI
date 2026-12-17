import json
import os
from collections import Counter
from datetime import datetime, timedelta
from time import perf_counter
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from common.bedrock_helper import InvalidExtraction, extract, parse_expenses
from common.core import LOG, client
from common.db_helper import get, get_job, request_marker_key
from common.media import job_key, parse_key, status, transcript_text
from common.voice_amounts import explicit_expense_amounts
from handlers._v5 import media_key, update_job


def lambda_handler(event, context):
    """Xử lý bản chép lời hoàn tất cho job v5 và sự kiện của bản demo v4."""
    detail = event.get("detail", {})
    name = detail.get("TranscriptionJobName", "")
    if not isinstance(name, str):
        return
    if name.startswith("fm__"):
        _finish_v5(event, "COMPLETED")
        return
    prefix = os.environ.get("TRANSCRIBE_PREFIX")
    if not prefix or not name.startswith(prefix):
        return
    parts = name[len(prefix):].split("__")
    if len(parts) != 4:
        return
    sub, timestamp, upload_id, extension = parts
    key = f"voices/{sub}/{timestamp}_{upload_id}.{extension}"
    if not parse_key(key, "voice"):
        return
    item = get(sub, job_key(key))
    if not item or item["status"] != "PENDING":
        return
    if detail.get("TranscriptionJobStatus") == "FAILED":
        status(item, "FAILED", "Không chuyển được ghi âm thành văn bản.")
        return
    if detail.get("TranscriptionJobStatus") != "COMPLETED":
        return
    event_id = "voice:" + key
    if get(sub, request_marker_key(event_id)):
        status(item, "COMPLETED")
        return
    started = perf_counter()
    raw = transcript_text(name)
    if not 1 <= len(raw) <= 8000:
        status(item, "FAILED", "Không đọc được bản chép lời. Hãy ghi âm lại.")
        return
    read = perf_counter()
    rows = []
    message = None
    try:
        expected = explicit_expense_amounts(raw)
        if not expected:
            raise InvalidExtraction("voice_amount_unclear")
        rows = extract(raw, "VOICE_AI", expected_amounts=expected)
        if Counter(row["totalAmount"] for row in rows) != Counter(expected):
            raise InvalidExtraction("voice_amount_mismatch")
    except InvalidExtraction as error:
        LOG.info("operation=voice outcome=manual_review reason=%s", error)
        rows = []
        message = "Chưa xác định chắc chắn các khoản chi. Bạn có thể điền theo bản chép lời hoặc ghi lại."
    extracted = perf_counter()
    status(item, "REVIEW_REQUIRED", message, review={"transcript": raw, "rows": rows})
    LOG.info("operation=voice outcome=review_required transcript_ms=%d extract_ms=%d persist_ms=%d",
             (read - started) * 1000, (extracted - read) * 1000, (perf_counter() - extracted) * 1000)


def failed_handler(event, context):
    """Đánh dấu job v5 thất bại khi Transcribe phát sự kiện FAILED."""
    _finish_v5(event, "FAILED")


def _finish_v5(event, expected):
    if event.get("source") != "aws.transcribe" or event.get("detail-type") != "Transcribe Job State Change":
        return
    detail = event.get("detail", {})
    name = detail.get("TranscriptionJobName")
    if not isinstance(name, str) or not name.startswith("fm__") or detail.get("TranscriptionJobStatus") != expected:
        return
    job_id = name.removeprefix("fm__")
    try:
        if str(UUID(job_id)) != job_id:
            return
    except ValueError:
        return
    provider_job = client("transcribe").get_transcription_job(TranscriptionJobName=name)["TranscriptionJob"]
    media = urlsplit(provider_job.get("Media", {}).get("MediaFileUri", ""))
    bucket = os.environ["BUCKET_NAME"]
    if (provider_job.get("TranscriptionJobName") != name or provider_job.get("TranscriptionJobStatus") != expected
            or media.scheme != "s3" or media.netloc != bucket or media.query or media.fragment):
        return
    key = media.path.removeprefix("/")
    owner = media_key(key, "voices")
    if not owner or owner[1] != job_id:
        return
    sub = owner[0]
    match = {"s3Key": key, "sourceType": "VOICE", "transcribeJobName": name}
    if expected == "FAILED":
        update_job(sub, job_id, "PROCESSING", "FAILED", match_fields=match, error="INTERNAL")
        return

    job = get_job(sub, job_id)
    if not job or job["status"] != "PROCESSING" or any(job.get(field) != value for field, value in match.items()):
        LOG.info("jobId=%s", job_id)
        return
    try:
        stream = client("s3").get_object(Bucket=bucket, Key=f"transcripts/{job_id}.json")["Body"]
        try:
            transcript = json.load(stream)["results"]["transcripts"][0]["transcript"]
        finally:
            stream.close()
        if not isinstance(transcript, str) or not transcript.strip():
            raise InvalidExtraction("invalid_transcript")
        today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
        draft = parse_expenses("VOICE", transcript, today, today - timedelta(days=1))
    except Exception as error:
        code = "AI_PARSE_ERROR" if isinstance(error, InvalidExtraction) and str(error) == "AI_PARSE_ERROR" else "INTERNAL"
        update_job(sub, job_id, "PROCESSING", "FAILED", match_fields=match, error=code)
    else:
        update_job(sub, job_id, "PROCESSING", "PREVIEW", match_fields=match, draft=draft)
