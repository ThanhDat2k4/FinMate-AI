import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from botocore.exceptions import ClientError

from common.bedrock_helper import InvalidExtraction, extract, parse_expenses, receipt_from_image
from common.core import LOG, client
from common.db_helper import get, request_marker_key, save_expenses
from common.media import RECEIPT_LIMIT, created, records, status
from handlers._v5 import media_records, update_job

INVALID_DOCUMENT = {"UnsupportedDocumentException", "BadDocumentException", "DocumentTooLargeException"}


def details(result, *, line_limit=30, value_limit=160):
    """Lấy tổng tiền, tên cửa hàng và các dòng từ kết quả Textract."""
    documents = result.get("ExpenseDocuments", [])
    if not documents:
        raise InvalidExtraction("no_receipt")
    document = documents[0]
    summary = {}
    for field in document.get("SummaryFields", []):
        kind = field.get("Type", {}).get("Text")
        text = field.get("ValueDetection", {}).get("Text", "")
        currency = field.get("Currency", {}).get("Code")
        if kind in {"VENDOR_NAME", "TOTAL"} and text:
            summary[kind] = text
            if kind == "TOTAL" and currency:
                summary["CURRENCY"] = currency
    lines = []
    for group in document.get("LineItemGroups", []):
        for row in group.get("LineItems", []):
            lines.append({field["Type"]["Text"]: field["ValueDetection"]["Text"][:value_limit]
                          for field in row.get("LineItemExpenseFields", [])
                          if field.get("Type", {}).get("Text") and field.get("ValueDetection", {}).get("Text")})
    return {"summary": summary, "lineItems": lines[:line_limit]}


def textract_hints(bucket, key):
    try:
        result = client("textract").analyze_expense(Document={"S3Object": {"Bucket": bucket, "Name": key}})
        return details(result)
    except ClientError as error:
        if error.response["Error"]["Code"] not in INVALID_DOCUMENT:
            raise
    except InvalidExtraction:
        pass
    return {}


def extract_receipt(bucket, key, language):
    hints = textract_hints(bucket, key)
    summary = hints.get("summary", {})
    if language == "en" and summary.get("TOTAL") and summary.get("CURRENCY") in {None, "VND", "XXX"}:
        try:
            rows = extract(hints, "RECEIPT_OCR")
            if len(rows) == 1:
                return rows, hints, "textract"
        except InvalidExtraction:
            pass
    response = client("s3").get_object(Bucket=bucket, Key=key)
    stream = response["Body"]
    try:
        image = stream.read(RECEIPT_LIMIT + 1)
    finally:
        stream.close()
    if not image.startswith(b"\xff\xd8\xff") or len(image) > RECEIPT_LIMIT:
        raise InvalidExtraction("invalid_jpeg")
    try:
        rows = receipt_from_image(image)
    except ClientError as error:
        if error.response["Error"]["Code"] != "ValidationException":
            raise
        raise InvalidExtraction("invalid_receipt_image") from error
    if len(rows) != 1:
        raise InvalidExtraction("expected_one_receipt")
    return rows, hints, "bedrock_image"


def lambda_handler(event, context):
    """Xử lý sự kiện hóa đơn theo định dạng khóa S3 của từng phiên bản."""
    bucket = os.environ["BUCKET_NAME"]
    for key, sub, job_id, _ in media_records(event, "receipts"):
        match = {"s3Key": key, "sourceType": "RECEIPT"}
        if not update_job(sub, job_id, "AWAITING_UPLOAD", "PROCESSING", match_fields=match):
            continue
        try:
            result = client("textract").analyze_expense(Document={"S3Object": {"Bucket": bucket, "Name": key}})
            receipt = details(result, line_limit=None, value_limit=None)
            today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
            draft = parse_expenses("RECEIPT", {**receipt["summary"], "LineItems": receipt["lineItems"]},
                                   today, today - timedelta(days=1))
        except Exception as error:
            code = "AI_PARSE_ERROR" if isinstance(error, InvalidExtraction) and str(error) == "AI_PARSE_ERROR" else "INTERNAL"
            update_job(sub, job_id, "PROCESSING", "FAILED", match_fields=match, error=code)
        else:
            update_job(sub, job_id, "PROCESSING", "PREVIEW", match_fields=match, draft=draft)
    for key, sub, _, _, _, item in records(event, "receipt"):
        event_id = "receipt:" + key
        if get(sub, request_marker_key(event_id)):
            status(item, "COMPLETED")
            continue
        try:
            rows, hints, method = extract_receipt(bucket, key, item.get("receiptLanguage", "vi"))
            raw = json.dumps({"textract": hints, "extraction": method}, ensure_ascii=False)
            save_expenses(sub, event_id, raw, rows, "RECEIPT_OCR", key, created(item))
            status(item, "COMPLETED")
            LOG.info("operation=receipt outcome=completed method=%s", method)
        except InvalidExtraction:
            status(item, "FAILED", "Chưa đọc được tổng tiền VND. Hãy thử ảnh hóa đơn JPEG rõ hơn.")
