import os
from uuid import UUID, uuid4

from common.core import HttpError, body, response, user
from common.db_helper import _new_expense_item, commit, get_job, pack, put_op
from handlers._v5 import category_write_ops, clock, expense_fields, http_endpoint, public_row, refresh_alerts, route_params, update_job

_SOURCES = {"RECEIPT": "RECEIPT_OCR", "VOICE": "VOICE_AI", "TEXT": "TEXT_AI"}


@http_endpoint
def lambda_handler(event):
    """Đọc, xác nhận hoặc bỏ bản nháp job của người dùng đã xác thực."""
    sub, _ = user(event)
    path, _ = route_params(event)
    job_id = path.get("jobId", "")
    try:
        if str(UUID(job_id)) != job_id:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise HttpError(404, "Không tìm thấy job.") from None
    job = get_job(sub, job_id)
    if not job or job["ttl"] <= int(clock().timestamp()):
        raise HttpError(404, "Không tìm thấy job.")
    route = event["httpMethod"], event["resource"]
    if route == ("GET", "/jobs/{jobId}"):
        return response(200, {k: job[k] for k in ("jobId", "sourceType", "status", "draft", "error") if k in job})
    if route == ("POST", "/jobs/{jobId}/discard"):
        if not update_job(sub, job_id, "PREVIEW", "DISCARDED"):
            raise HttpError(409, "Job không còn ở trạng thái xem trước.")
        return response(200, {"status": "DISCARDED"})
    if route == ("POST", "/jobs/{jobId}/confirm"):
        return response(201, _confirm(sub, job, body(event).get("transactions")))
    raise HttpError(404, "Không tìm thấy đường dẫn.")


def _confirm(sub, job, rows):
    if job["status"] != "PREVIEW":
        raise HttpError(409, "Job không còn ở trạng thái xem trước.")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 99:
        raise HttpError(400, "Cần từ 1 đến 99 khoản chi để xác nhận trong một giao dịch.")
    created = clock()
    media = {"s3Key": job["s3Key"]} if "s3Key" in job else {}
    items = [_new_expense_item(sub, {**expense_fields(sub, row), **media, "expenseId": str(uuid4()),
                                    "source": _SOURCES[job["sourceType"]], "jobId": job["jobId"]}, created)
             for row in rows]
    operations = [{"Update": {
        "TableName": os.environ["TABLE_NAME"], "Key": pack({"PK": job["PK"], "SK": job["SK"]}),
        "UpdateExpression": "SET #s = :confirmed, updatedAt = :updated",
        "ConditionExpression": "#s = :preview AND #ttl > :now",
        "ExpressionAttributeNames": {"#s": "status", "#ttl": "ttl"},
        "ExpressionAttributeValues": pack({":preview": "PREVIEW", ":confirmed": "CONFIRMED",
                                           ":updated": created.isoformat(), ":now": int(created.timestamp())}),
    }}]
    operations.extend(put_op(item, "attribute_not_exists(PK)") for item in items)
    operations.extend(category_write_ops(sub, (item["categoryId"] for item in items)))
    if len(operations) > 100:
        raise HttpError(409, "Bản nháp vượt giới hạn ghi cùng giao dịch.")
    if not commit(operations):
        raise HttpError(409, "Job đã đổi trạng thái trong khi xác nhận.")
    refresh_alerts(sub, (item["monthKey"] for item in items))
    return {"createdCount": len(items), "expenses": [public_row(item) for item in items]}
