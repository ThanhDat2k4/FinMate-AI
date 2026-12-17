import base64
import binascii
import json
import os
import re
from datetime import date
from decimal import Decimal
from urllib.parse import unquote
from uuid import uuid4

from common.budget_alert import subscribe
from common.core import HttpError, body, client, endpoint, month, positive_amount, response, user
from common.db_helper import (_date_string, delete_expense_with_version, get, mutate, pack, public_expense,
                              put_expense, query, query_month, summarize, unpack, update_expense_with_version)
from common.ledger import delete_transaction, ledger_rows, ledger_totals, public_transaction, save_transaction, transaction_key
from common.reports import report, shift_month
from handlers._v5 import (DEFAULT_CATEGORIES, category_write_ops, expense_fields, http_endpoint, integer_param, month_key,
                          public_row, refresh_alerts, route_params)


@http_endpoint
def lambda_handler_v5(event):
    """Thực hiện truy vấn hoặc thay đổi khoản chi v5 trong phân vùng Cognito."""
    route = event["httpMethod"], event["resource"]
    if route == ("GET", "/health"):
        return response(200, {"status": "ok"})
    sub, _ = user(event)
    path, params = route_params(event)
    if route == ("GET", "/expenses"):
        return response(200, _list_v5(sub, params))
    if route == ("POST", "/expenses"):
        data = expense_fields(sub, body(event))
        saved = put_expense(sub, {**data, "expenseId": str(uuid4()), "source": "MANUAL"},
                            extra_ops=category_write_ops(sub, [data["categoryId"]]))
        refresh_alerts(sub, [saved["monthKey"]])
        return response(201, {"expense": public_row(saved)})
    if route in {("PATCH", "/expenses/{sk}"), ("DELETE", "/expenses/{sk}")}:
        sk = unquote(path.get("sk", ""))
        if not re.fullmatch(r"EXPENSE#\d{4}-\d{2}-\d{2}#[0-9a-f-]{36}", sk):
            raise HttpError(404, "Không tìm thấy khoản chi.")
        current = get(sub, sk)
        if not current:
            raise HttpError(404, "Không tìm thấy khoản chi.")
        if route[0] == "PATCH":
            data = body(event)
            version = data.pop("version", None)
            changes = expense_fields(sub, data, partial=True)
            ops = category_write_ops(sub, [changes.get("categoryId", current["categoryId"])])
            saved = update_expense_with_version(sub, sk, version, changes, extra_ops=ops)
            refresh_alerts(sub, [current["monthKey"], saved["monthKey"]])
            return response(200, {"expense": public_row(saved)})
        version = integer_param(params.get("version"))
        if current.get("version") != version:
            raise HttpError(409, "Phiên bản khoản chi không khớp.")
        if current.get("s3Key"):
            raise HttpError(409, "Khoản chi có tệp đính kèm và đang chờ quy trình dọn tệp.")
        removed = delete_expense_with_version(sub, sk, version)
        refresh_alerts(sub, [removed["monthKey"]])
        return response(200, {"deleted": True})
    raise HttpError(404, "Không tìm thấy đường dẫn.")


def _cursor(token, pk, prefix):
    try:
        cursor = json.loads(base64.b64decode(token, altchars=b"-_", validate=True))
        if isinstance(cursor, dict) and set(cursor) == {"PK", "SK"} and all(
                isinstance(field, dict) and set(field) == {"S"} and isinstance(field["S"], str)
                for field in cursor.values()):
            values = unpack(cursor)
            if values["PK"] != pk or not values["SK"].startswith(prefix):
                raise ValueError
            _date_string(values["SK"].split("#")[1])
            return cursor
    except (ValueError, TypeError, AttributeError, KeyError, binascii.Error, HttpError):
        pass
    raise HttpError(400, "nextToken không hợp lệ.")


def _list_v5(sub, params):
    period = month_key(params.get("month"))
    limit = int(integer_param(params.get("limit", "50")))
    category, source = params.get("categoryId"), params.get("source")
    search = params.get("q", "").casefold()
    pk, prefix = f"USER#{sub}", f"EXPENSE#{period}-"
    cursor = _cursor(params["nextToken"], pk, prefix) if "nextToken" in params else None
    items = []
    while len(items) < limit:
        page = client("dynamodb").query(
            TableName=os.environ["TABLE_NAME"], KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
            ExpressionAttributeValues=pack({":pk": pk, ":prefix": prefix}), ScanIndexForward=False,
            ConsistentRead=True, Limit=limit - len(items), **({"ExclusiveStartKey": cursor} if cursor else {}),
        )
        for raw in page["Items"]:
            row = unpack(raw)
            if ((not category or row["categoryId"] == category) and (not source or row["source"] == source)
                    and (search in row["merchant"].casefold() or search in row.get("note", "").casefold())):
                items.append(public_row(row))
        cursor = page.get("LastEvaluatedKey")
        if not cursor:
            break

    totals = dict.fromkeys(DEFAULT_CATEGORIES, Decimal(0))
    for row in query_month(sub, period, "EXPENSE"):
        totals[row["categoryId"]] = totals.get(row["categoryId"], Decimal(0)) + row["amount"]
    budget = get(sub, f"BUDGET#{period}") or {}
    return {"month": period, "totalSpent": sum(totals.values(), Decimal(0)), "monthlyLimit": budget.get("monthlyLimit", Decimal(0)),
            "byCategory": totals, "items": items,
            "nextToken": base64.urlsafe_b64encode(json.dumps(cursor).encode()).decode() if cursor else None}
