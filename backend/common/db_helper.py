import hashlib
import json
import os
import time
from datetime import date as calendar_date, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from common.core import CATEGORIES, HttpError, client, now, stamp

SER = TypeSerializer()
DES = TypeDeserializer()


def pack(data):
    return {key: SER.serialize(value) for key, value in data.items()}


def unpack(data):
    return {key: DES.deserialize(value) for key, value in data.items()}


def get(sub, sk):
    result = client("dynamodb").get_item(
        TableName=os.environ["TABLE_NAME"], Key=pack({"PK": f"USER#{sub}", "SK": sk}), ConsistentRead=True,
    )
    return unpack(result["Item"]) if "Item" in result else None


def put(item, once=False):
    args = {"TableName": os.environ["TABLE_NAME"], "Item": pack(item)}
    if once:
        args["ConditionExpression"] = "attribute_not_exists(SK)"
    try:
        client("dynamodb").put_item(**args)
    except ClientError as error:
        if once and error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def new_item(sub, sk, **values):
    return {"PK": f"USER#{sub}", "SK": sk, **values}


def query(sub, prefix=None, start=None, end=None, kind="EXPENSE"):
    values = {":pk": f"USER#{sub}"}
    if prefix is not None:
        values[":prefix"] = prefix
        condition = "PK = :pk AND begins_with(SK, :prefix)"
    else:
        values.update({":from": f"{kind}#{stamp(start)}", ":to": f"{kind}#{stamp(end)}"})
        condition = "PK = :pk AND SK BETWEEN :from AND :to"
    paginator = client("dynamodb").get_paginator("query")
    for page in paginator.paginate(
        TableName=os.environ["TABLE_NAME"], KeyConditionExpression=condition,
        ExpressionAttributeValues=pack(values), ScanIndexForward=False, ConsistentRead=True,
    ):
        yield from map(unpack, page["Items"])


def profiles():
    paginator = client("dynamodb").get_paginator("scan")
    for page in paginator.paginate(
        TableName=os.environ["TABLE_NAME"], FilterExpression="SK = :profile",
        ExpressionAttributeValues=pack({":profile": "PROFILE"}),
    ):
        yield from map(unpack, page["Items"])


def summarize(rows):
    by_category = dict.fromkeys(CATEGORIES, 0)
    for row in rows:
        by_category[row["category"]] += int(row["totalAmount"])
    return {"totalSpent": sum(by_category.values()), "byCategory": by_category}


def public_expense(item):
    keys = ("merchant", "category", "totalAmount", "items", "source", "s3Key")
    return {"sk": item["SK"], "createdAt": item.get("createdAt", item["SK"].split("#")[1]), **{
        key: item[key] for key in keys if key in item
    }}


def put_op(item, condition=None, values=None):
    args = {"TableName": os.environ["TABLE_NAME"], "Item": pack(item)}
    if condition:
        args["ConditionExpression"] = condition
    if values:
        args["ExpressionAttributeValues"] = pack(values)
    return {"Put": args}


def commit(operations):
    try:
        client("dynamodb").transact_write_items(TransactItems=operations)
        return True
    except ClientError as error:
        reasons = {reason.get("Code") for reason in error.response.get("CancellationReasons", [])}
        retryable = {"ConditionalCheckFailed", "TransactionConflict", "None"}
        if error.response["Error"]["Code"] == "TransactionCanceledException" and reasons and reasons <= retryable:
            return False
        if error.response["Error"]["Code"] == "TransactionConflictException":
            return False
        raise


def notice(sub, sk, subject, message):
    queued_at = int(time.time())
    return new_item(sub, sk, subject=subject, message=message, status="PENDING",
                    noticeQueue="PENDING", queuedAt=queued_at, expiresAt=queued_at + 45 * 86400)


def enqueue(sub, sk, subject, message):
    return put(notice(sub, sk, subject, message), once=True)


def budget_operations(sub, period, delta, *, limit=None, profile=None):
    sk = f"BUDGET#{period}"
    budget = get(sub, sk) or new_item(sub, sk, monthlyLimit=0, alertSent80=False, alertSent100=False)
    old_version = budget.get("version")
    if "totalSpent" not in budget:
        budget["totalSpent"] = summarize(query(sub, prefix=f"EXPENSE#{period}-"))["totalSpent"]
    budget["version"] = int(old_version or 0) + 1
    budget["totalSpent"] += delta
    if limit is not None:
        budget["monthlyLimit"] = limit
    if profile:
        budget.update({k: profile[k] for k in ("email", "snsTopicArn")})
    operations = []
    if budget["monthlyLimit"] and (delta > 0 or limit is not None) and (profile or get(sub, "PROFILE")):
        for threshold in (80, 100):
            flag = f"alertSent{threshold}"
            if not budget.get(flag) and 100 * budget["totalSpent"] >= threshold * budget["monthlyLimit"]:
                budget[flag] = True
                operations.append(put_op(notice(
                    sub, f"NOTICE#BUDGET#{period}#{threshold}",
                    subject=f"FinMate AI: Ngân sách tháng {period} đạt {threshold}%",
                    message=f"Chi tiêu hiện tại: {int(budget['totalSpent']):,} đồng. "
                            f"Hạn mức: {int(budget['monthlyLimit']):,} đồng.",
                ), "attribute_not_exists(SK)"))
    operations.append(put_op(budget, "attribute_not_exists(version)" if old_version is None else "version = :old",
                             None if old_version is None else {":old": old_version}))
    return operations


def prior_result(sub, marker):
    previous = get(sub, marker["SK"])
    if previous and previous["inputHash"] != marker["inputHash"]:
        raise HttpError(409, "Mã yêu cầu đã được dùng cho dữ liệu khác.")
    return previous["result"] if previous else None


def mutate(sub, period, *, expenses=(), limit=None, profile=None, marker=None, review=None):
    for attempt in range(8):
        current = get(sub, review["SK"]) if review else None
        if marker:
            previous = prior_result(sub, marker)
            if previous:
                return previous
        if review:
            if (not current or current.get("status") != "REVIEW_REQUIRED"
                    or current.get("reviewVersion") != review["reviewVersion"]
                    or current.get("expiresAt", 0) <= int(time.time())):
                raise HttpError(409, "Bản ghi đã được xử lý hoặc hết hạn.")
        delta = sum(row["totalAmount"] for row in expenses)
        operations = budget_operations(sub, period, delta, limit=limit, profile=profile)
        operations.extend(put_op(row, "attribute_not_exists(SK)") for row in expenses)
        if profile:
            operations.append(put_op(profile))
        if marker:
            operations.append(put_op(marker, "attribute_not_exists(SK)"))
        if review:
            operations.append({"Update": {
                "TableName": os.environ["TABLE_NAME"], "Key": pack(new_item(sub, review["SK"])),
                "UpdateExpression": "SET #state = :completed REMOVE transcript, draftRows, #message",
                "ConditionExpression": "#state = :ready AND reviewVersion = :version AND expiresAt > :now",
                "ExpressionAttributeNames": {"#state": "status", "#message": "message"},
                "ExpressionAttributeValues": pack({
                    ":completed": "COMPLETED", ":ready": "REVIEW_REQUIRED",
                    ":version": review["reviewVersion"], ":now": int(time.time()),
                }),
            }})
        if commit(operations):
            return marker["result"] if marker else None
        time.sleep(0.015 * (attempt + 1))
    raise HttpError(503, "Đang có nhiều cập nhật. Hãy thử lại.")


def request_marker_key(event_id):
    return "REQUEST#" + hashlib.sha256(event_id.encode()).hexdigest()


def save_expenses(sub, event_id, raw, rows, source, s3_key=None, created=None, *, review=None):
    created = created or now()
    marker_key = request_marker_key(event_id)
    content = json.dumps(rows, sort_keys=True, ensure_ascii=False) if review else raw
    digest = hashlib.sha256(content.encode()).hexdigest()
    expenses = []
    for index, row in enumerate(rows):
        expense_id = uuid5(NAMESPACE_URL, f"{sub}:{event_id}:{index}")
        item = new_item(sub, f"EXPENSE#{stamp(created)}#{expense_id}",
                        **row, source=source, rawInput=raw[:8000])
        if s3_key:
            item["s3Key"] = s3_key
        expenses.append(item)
    result = {"createdCount": len(expenses), "expenses": [public_expense(row) for row in expenses]}
    marker = new_item(sub, marker_key, inputHash=digest, result=result,
                      expiresAt=int(time.time()) + 7 * 86400)
    return mutate(sub, created.strftime("%Y-%m"), expenses=expenses, marker=marker, review=review)


def text_result(sub, event_id, raw):
    marker = get(sub, request_marker_key(event_id))
    if marker and marker["inputHash"] != hashlib.sha256(raw.encode()).hexdigest():
        raise HttpError(409, "Mã yêu cầu đã được dùng cho dữ liệu khác.")
    return marker["result"] if marker else None


def put_job(user_id, job, *, charge_daily_quota=False):
    """Tạo job v5 có TTL 30 ngày, kèm quota cùng giao dịch nếu được yêu cầu."""
    created = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
    item = _new_job_item(user_id, job, created)
    if charge_daily_quota:
        operations = [put_op(item, "attribute_not_exists(PK)"), {"Update": _usage_update(user_id, created.date())}]
        try:
            client("dynamodb").transact_write_items(TransactItems=operations, ClientRequestToken=item["jobId"])
        except ClientError as error:
            if error.response["Error"]["Code"] == "TransactionCanceledException":
                reasons = [reason.get("Code") for reason in error.response.get("CancellationReasons", [])]
                if len(reasons) > 1 and reasons[1] == "ConditionalCheckFailed":
                    raise HttpError(429, "Đã vượt quota AI trong ngày.") from None
                if reasons and reasons[0] == "ConditionalCheckFailed":
                    raise HttpError(409, "Job đã tồn tại.") from None
            raise
        return item
    if not put(item, once=True):
        raise HttpError(409, "Job đã tồn tại.")
    return item


def _new_job_item(user_id, job, created):
    fields = ("s3Key", "transcribeJobName", "draft", "error")
    return new_item(user_id, f"JOB#{job['jobId']}", jobId=job["jobId"], sourceType=job["sourceType"],
                    status=job["status"], **{key: job[key] for key in fields if key in job},
                    createdAt=created.isoformat(), updatedAt=created.isoformat(),
                    ttl=Decimal(int(created.timestamp()) + 30 * 86400))


def get_job(user_id, job_id):
    """Đọc job v5 từ phân vùng của người dùng đã xác thực."""
    return get(user_id, f"JOB#{job_id}")


def transition_job(job_id, from_status, to_status, *, user_id):
    """Chuyển trạng thái job trong phân vùng người dùng nếu trạng thái cũ khớp."""
    if from_status == to_status:
        raise HttpError(400, "Trạng thái mới phải khác trạng thái hiện tại.")
    try:
        result = client("dynamodb").update_item(
            TableName=os.environ["TABLE_NAME"], Key=pack(new_item(user_id, f"JOB#{job_id}")),
            UpdateExpression="SET #state = :next, updatedAt = :timestamp",
            ConditionExpression="#state = :previous", ExpressionAttributeNames={"#state": "status"},
            ExpressionAttributeValues=pack({
                ":previous": from_status, ":next": to_status,
                ":timestamp": datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat(),
            }), ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise HttpError(409, "Job không còn ở trạng thái yêu cầu.") from None
    return unpack(result["Attributes"])


def check_dedupe(user_id, key, *, job=None, charge_daily_quota=False):
    """Tìm job theo khóa thô hoặc giữ chỗ job, khóa và quota cùng giao dịch."""
    if not isinstance(key, str) or not key:
        raise HttpError(400, "Khóa chống trùng không hợp lệ.")
    sk = "DEDUPE#" + hashlib.sha256(key.encode()).hexdigest()
    previous = get(user_id, sk)
    if previous is None and job is not None:
        created = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
        item = _new_job_item(user_id, job, created)
        marker = new_item(user_id, sk, jobId=item["jobId"],
                          ttl=Decimal(int(created.timestamp()) + 7 * 86400))
        operations = [put_op(item, "attribute_not_exists(PK)"), put_op(marker, "attribute_not_exists(PK)")]
        if charge_daily_quota:
            operations.append({"Update": _usage_update(user_id, created.date())})
        for attempt in range(8):
            reasons = []
            if charge_daily_quota:
                try:
                    client("dynamodb").transact_write_items(TransactItems=operations, ClientRequestToken=item["jobId"])
                except ClientError as error:
                    code = error.response["Error"]["Code"]
                    reasons = [reason.get("Code") for reason in error.response.get("CancellationReasons", [])]
                    if code != "TransactionConflictException" and (code != "TransactionCanceledException"
                            or not reasons or set(reasons) - {"None", "ConditionalCheckFailed", "TransactionConflict"}):
                        raise
                else:
                    return item
            elif commit(operations):
                return item
            previous = get(user_id, sk)
            if previous is not None:
                break
            if len(reasons) > 2 and reasons[2] == "ConditionalCheckFailed":
                raise HttpError(429, "Đã vượt quota AI trong ngày.")
            time.sleep(0.015 * (attempt + 1))
        if previous is None:
            raise HttpError(409, "Không thể tạo job với khóa chống trùng này.")
    if previous is None:
        return None
    existing = get_job(user_id, previous["jobId"])
    if existing is None:
        raise HttpError(409, "Job gắn với khóa chống trùng không còn tồn tại.")
    return existing


def _positive_integer(value):
    if type(value) not in (int, Decimal):
        raise HttpError(400, "Giá trị phải là số nguyên dương.")
    number = Decimal(value)
    if not number.is_finite() or number < 1 or number != number.to_integral_value():
        raise HttpError(400, "Giá trị phải là số nguyên dương.")
    return number.to_integral_value()


def _date_string(value):
    value = str(value)
    try:
        if calendar_date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise HttpError(400, "Ngày phải hợp lệ và có dạng YYYY-MM-DD.")


def put_expense(user_id, expense, *, extra_ops=()):
    """Ghi khoản chi v5 mới với số tiền VND nguyên và phiên bản đầu."""
    item = _new_expense_item(user_id, expense, datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")))
    saved = commit([put_op(item, "attribute_not_exists(PK)"), *extra_ops]) if extra_ops else put(item, once=True)
    if not saved:
        raise HttpError(409, "Khoản chi đã tồn tại.")
    return item


def _new_expense_item(user_id, expense, created):
    fields = ("rawInput", "note", "s3Key", "jobId")
    spent_date = _date_string(expense.get("spentDate", created.date()))
    return new_item(user_id, f"EXPENSE#{spent_date}#{expense['expenseId']}", expenseId=expense["expenseId"],
                    merchant=expense["merchant"], categoryId=expense["categoryId"], source=expense["source"],
                    **{key: expense[key] for key in fields if key in expense},
                    spentDate=spent_date, monthKey=spent_date[:7], amount=_positive_integer(expense["amount"]),
                    items=[{"name": row["name"], "amount": _positive_integer(row["amount"])}
                           for row in expense.get("items", [])],
                    version=Decimal(1), createdAt=created.isoformat(), updatedAt=created.isoformat())


def update_expense_with_version(user_id, sk, version, changes, *, extra_ops=()):
    """Sửa khoản chi v5 có khóa lạc quan, kể cả khi chuyển sang ngày khác."""
    current, guard = _expense_guard(user_id, sk, version)
    if changes.keys() - {"spentDate", "merchant", "categoryId", "amount", "note"}:
        raise HttpError(400, "Có trường không được phép sửa.")
    updated = {**current, **changes}
    spent_date = _date_string(updated["spentDate"])
    updated.update(SK=f"EXPENSE#{spent_date}#{current['expenseId']}", spentDate=spent_date,
                   monthKey=spent_date[:7], amount=_positive_integer(updated["amount"]),
                   version=current["version"] + Decimal(1),
                   updatedAt=datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).isoformat())
    if updated["SK"] == sk:
        operations = [{"Put": {**guard, "Item": pack(updated)}}]
    else:
        operations = [{"Delete": {**guard, "Key": pack(new_item(user_id, sk))}},
                      put_op(updated, "attribute_not_exists(PK)")]
    if not commit([*operations, *extra_ops]):
        raise HttpError(409, "Khoản chi đã thay đổi. Hãy tải lại dữ liệu.")
    return updated


def delete_expense_with_version(user_id, sk, version):
    """Xóa khoản chi v5 khi phiên bản được yêu cầu vẫn còn hiệu lực."""
    current, guard = _expense_guard(user_id, sk, version)
    try:
        client("dynamodb").delete_item(**guard, Key=pack(new_item(user_id, sk)))
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise HttpError(409, "Khoản chi đã thay đổi. Hãy tải lại dữ liệu.") from None
    return current


def _expense_guard(user_id, sk, version):
    version = _positive_integer(version)
    row = get(user_id, sk) if sk.startswith("EXPENSE#") else None
    if not row:
        raise HttpError(404, "Không tìm thấy khoản chi.")
    if row.get("version") != version or not {"expenseId", "spentDate", "amount"} <= row.keys():
        raise HttpError(409, "Phiên bản khoản chi không khớp.")
    return row, {
        "TableName": os.environ["TABLE_NAME"],
        "ConditionExpression": "#v = :version",
        "ExpressionAttributeNames": {"#v": "version"},
        "ExpressionAttributeValues": pack({":version": version}),
    }


def query_month(user_id, month_key, prefix):
    """Đọc các khoản thu hoặc chi của một người dùng trong tháng đã chọn."""
    prefix = prefix.removesuffix("#")
    if prefix not in {"EXPENSE", "INCOME"}:
        raise HttpError(400, "Tiền tố giao dịch không hợp lệ.")
    start = _date_string(f"{month_key}-01")
    return list(query(user_id, prefix=f"{prefix}#{start[:7]}-"))


def increment_usage(user_id, date):
    """Tăng bộ đếm AI trong một lần ghi có điều kiện, tối đa 30 lượt mỗi ngày."""
    try:
        result = client("dynamodb").update_item(
            **_usage_update(user_id, date), ReturnValues="UPDATED_NEW",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise HttpError(429, "Đã vượt quota AI trong ngày.") from None
    return unpack(result["Attributes"])["aiJobCount"]


def _usage_update(user_id, day):
    return {
        "TableName": os.environ["TABLE_NAME"], "Key": pack(new_item(user_id, f"USAGE#{_date_string(day)}")),
        "UpdateExpression": "ADD aiJobCount :one",
        "ConditionExpression": "attribute_not_exists(aiJobCount) OR aiJobCount < :limit",
        "ExpressionAttributeValues": pack({":one": Decimal(1), ":limit": Decimal(30)}),
    }
