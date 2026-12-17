import hashlib
import json
import os
import re
import time
from collections import defaultdict
from datetime import date, datetime, time as clock_time
from itertools import chain
from urllib.parse import unquote
from uuid import NAMESPACE_URL, uuid5

from common.core import CATEGORIES, INCOME_CATEGORIES, VN, HttpError, now, positive_amount, stamp
from common.db_helper import (budget_operations, commit, get, new_item, pack, prior_result,
                              public_expense, put_op, query, request_marker_key, summarize)

KEY_PATTERN = re.compile(r"(EXPENSE|INCOME)#(20[0-9]{2}-[0-9]{2}-[0-9]{2})([^#]{2,37})#[0-9a-f-]{36}")


def ledger_date(value):
    if isinstance(value, str) and re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise HttpError(400, "Ngày giao dịch phải hợp lệ và có dạng YYYY-MM-DD.")


def transaction_key(value, *, expense_only=False):
    key = unquote(value) if isinstance(value, str) else ""
    if not KEY_PATTERN.fullmatch(key) or (expense_only and not key.startswith("EXPENSE#")):
        raise HttpError(404, "Không tìm thấy giao dịch.")
    return key


def public_transaction(item):
    key = item["SK"]
    return {**public_expense(item), "kind": "income" if key.startswith("INCOME#") else "expense",
            "occurredOn": key.split("#")[1][:10], "note": item.get("note", ""),
            "revision": item.get("revision", 0)}


def ledger_rows(sub, start, end):
    lower = datetime.combine(start, clock_time.min, VN)
    upper = datetime.combine(end, clock_time.min, VN)
    return chain(query(sub, start=lower, end=upper), query(sub, start=lower, end=upper, kind="INCOME"))


def ledger_totals(rows):
    summary = summarize(row for row in rows if row["SK"].startswith("EXPENSE#"))
    income = sum(int(row["totalAmount"]) for row in rows if row["SK"].startswith("INCOME#"))
    return {**summary, "totalIncome": income, "balance": income - summary["totalSpent"], "count": len(rows)}


def transaction_fields(data):
    kind, category = data.get("kind"), data.get("category")
    if kind not in ("income", "expense") or category not in (INCOME_CATEGORIES if kind == "income" else CATEGORIES):
        raise HttpError(400, "Chọn loại và danh mục giao dịch hợp lệ.")
    amount = data.get("totalAmount")
    merchant, note = data.get("merchant"), data.get("note", "")
    if not positive_amount(amount) or not isinstance(merchant, str) or not 1 <= len(merchant.strip()) <= 120:
        raise HttpError(400, "Nhập tên giao dịch và số tiền nguyên từ 1 đến 1 tỷ đồng.")
    if not isinstance(note, str) or len(note.strip()) > 500:
        raise HttpError(400, "Ghi chú được nhập tối đa 500 ký tự.")
    occurred = ledger_date(data.get("occurredOn"))
    if occurred > now().date():
        raise HttpError(400, "Ngày giao dịch không được sau hôm nay.")
    return occurred, kind, {"merchant": merchant.strip(), "category": category,
                            "totalAmount": amount, "note": note.strip()}


def row_guard(row):
    if "revision" in row:
        return "revision = :old", {":old": row["revision"]}
    return "attribute_exists(SK) AND attribute_not_exists(revision)", None


def delete_op(row):
    condition, values = row_guard(row)
    return {"Delete": {"TableName": os.environ["TABLE_NAME"], "Key": pack({k: row[k] for k in ("PK", "SK")}),
                       "ConditionExpression": condition, **({"ExpressionAttributeValues": pack(values)} if values else {})}}


def budget_changes(sub, old, new):
    changes = defaultdict(int)
    for row, factor in ((old, -1), (new, 1)):
        if row and row["SK"].startswith("EXPENSE#"):
            changes[row["SK"].split("#")[1][:7]] += factor * int(row["totalAmount"])
    return [operation for period, delta in sorted(changes.items()) if delta
            for operation in budget_operations(sub, period, delta)]


def ledger_marker(sub, event_id, content):
    return new_item(sub, request_marker_key(event_id), inputHash=hashlib.sha256(content.encode()).hexdigest(),
                    expiresAt=int(time.time()) + 7 * 86400)


def save_transaction(sub, data, request_key, sk=None):
    occurred, kind, fields = transaction_fields(data)
    revision = data.get("revision") if sk else None
    if sk and (type(revision) is not int or revision < 0):
        raise HttpError(400, "Phiên bản giao dịch không hợp lệ.")
    content = json.dumps([sk, revision, occurred.isoformat(), kind, fields], ensure_ascii=False, sort_keys=True)
    marker = ledger_marker(sub, "ledger:" + request_key, content)
    created = stamp(now())
    for attempt in range(8):
        previous = prior_result(sub, marker)
        if previous:
            return previous
        row = get(sub, sk) if sk else None
        if sk and (not row or row.get("revision", 0) != revision):
            # An identical request may have committed between the marker and row reads.
            previous = prior_result(sub, marker)
            if previous:
                return previous
            if not row:
                raise HttpError(404, "Không tìm thấy giao dịch. Hãy tải lại danh sách.")
            raise HttpError(409, "Giao dịch đã thay đổi. Hãy tải lại danh sách.")
        date_stamp = sk.split("#")[1] if sk else created
        occurred_stamp = (occurred.isoformat() + date_stamp[10:] if sk
                          else stamp(datetime.combine(occurred, clock_time.min, VN)))
        identifier = sk.rsplit("#", 1)[1] if sk else uuid5(NAMESPACE_URL, f"{sub}:ledger:{request_key}")
        target = f"{kind.upper()}#{occurred_stamp}#{identifier}"
        updated = {**(row or {"PK": f"USER#{sub}", "source": "MANUAL", "items": []}), **fields,
                   "SK": target, "createdAt": row.get("createdAt", date_stamp) if row else created,
                   "revision": (revision or 0) + 1}
        marker["result"] = {"transaction": public_transaction(updated)}
        operations = budget_changes(sub, row, updated)
        if sk == target:
            operations.append(put_op(updated, *row_guard(row)))
        else:
            operations.append(put_op(updated, "attribute_not_exists(SK)"))
            if row:
                operations.append(delete_op(row))
        operations.append(put_op(marker, "attribute_not_exists(SK)"))
        if commit(operations):
            return marker["result"]
        time.sleep(0.015 * (attempt + 1))
    raise HttpError(503, "Đang có nhiều cập nhật. Hãy thử lại.")


def delete_transaction(sub, sk, *, revision=None, request_key=None):
    result = {"deleted": True}
    marker = None
    if revision is not None:
        marker = ledger_marker(sub, "ledger-delete:" + request_key, json.dumps([sk, revision]))
        marker["result"] = result
    for attempt in range(8):
        if marker and (previous := prior_result(sub, marker)):
            return previous
        row = get(sub, sk)
        if marker and (not row or row.get("revision", 0) != revision):
            if previous := prior_result(sub, marker):
                return previous
            if not row:
                raise HttpError(404, "Không tìm thấy giao dịch. Hãy tải lại danh sách.")
            raise HttpError(409, "Giao dịch đã thay đổi. Hãy kiểm tra lại trước khi xóa.")
        if not row:
            return result
        operations = [delete_op(row), *budget_changes(sub, row, None)]
        if marker:
            operations.append(put_op(marker, "attribute_not_exists(SK)"))
        if commit(operations):
            return result
        time.sleep(0.015 * (attempt + 1))
    raise HttpError(503, "Đang có nhiều cập nhật. Hãy thử lại.")
