import os
import re
from decimal import Decimal
from urllib.parse import unquote
from uuid import uuid4

from botocore.exceptions import ClientError

from common.core import HttpError, body, client, response, user
from common.db_helper import _date_string, _positive_integer, commit, get, new_item, pack, put, put_op, query, query_month
from handlers._v5 import (DEFAULT_CATEGORIES, category_write_ops, clock, http_endpoint, integer_param, month_key,
                          public_row, refresh_alerts, route_params, validate_category)


@http_endpoint
def lambda_handler(event):
    """Xử lý ngân sách, thu nhập và danh mục theo phân vùng Cognito."""
    sub, _ = user(event)
    path, params = route_params(event)
    method, resource = event["httpMethod"], event["resource"]
    if resource == "/budget" and method in {"GET", "PUT"}:
        if method == "PUT":
            return response(200, _save_budget(sub, body(event)))
        period = month_key(params.get("month"))
        return response(200, _budget_view(period, get(sub, f"BUDGET#{period}") or {}))
    if resource == "/income" and method in {"GET", "POST"}:
        if method == "POST":
            return response(201, {"income": public_row(_save_income(sub, body(event)))})
        period = month_key(params.get("month"))
        rows = query_month(sub, period, "INCOME")
        return response(200, {"month": period, "totalIncome": sum((row["amount"] for row in rows), Decimal(0)),
                              "items": [public_row(row) for row in rows]})
    if (method, resource) == ("DELETE", "/income/{sk}"):
        _delete_income(sub, unquote(path.get("sk", "")), integer_param(params.get("version")))
        return response(200, {"deleted": True})
    if resource == "/categories" and method in {"GET", "POST"}:
        if method == "POST":
            return response(201, {"category": _add_category(sub, body(event))})
        categories = [{"id": category, "name": name, "isDefault": True} for category, name in DEFAULT_CATEGORIES.items()]
        categories.extend(_category_view(row) for row in query(sub, prefix="CATEGORY#"))
        return response(200, {"categories": categories})
    if (method, resource) == ("DELETE", "/categories/{id}"):
        _delete_category(sub, path.get("id"), body(event).get("moveTo"))
        return response(200, {"deleted": True})
    raise HttpError(404, "Không tìm thấy đường dẫn.")


def _budget_view(period, row):
    return {"month": period, "monthlyLimit": row.get("monthlyLimit", Decimal(0)),
            "categoryLimits": row.get("categoryLimits", {}), "version": row.get("version", Decimal(0))}


def _save_budget(sub, data):
    period = month_key(data.get("month"))
    limit = _positive_integer(data.get("monthlyLimit"))
    sk = f"BUDGET#{period}"
    old = get(sub, sk)
    version = data.get("version")
    if old and (version is None or _positive_integer(version) != old["version"]):
        raise HttpError(409, "Phiên bản ngân sách không khớp.")
    if not old and version is not None and (type(version) not in (int, Decimal) or version != 0):
        raise HttpError(409, "Ngân sách chưa được tạo.")
    limits = data.get("categoryLimits", (old or {}).get("categoryLimits", {}))
    if not isinstance(limits, dict):
        raise HttpError(400, "Hạn mức danh mục không hợp lệ.")
    limits = {validate_category(sub, key): _positive_integer(value) for key, value in limits.items()}
    item = new_item(sub, sk, monthlyLimit=limit, categoryLimits=limits,
                    alertSent80=(old or {}).get("alertSent80", False), alertSent100=(old or {}).get("alertSent100", False),
                    version=(old or {}).get("version", Decimal(0)) + Decimal(1))
    operation = put_op(item, "attribute_not_exists(PK)")
    if old:
        operation = put_op(item, "#v = :version", {":version": old["version"]})
        operation["Put"]["ExpressionAttributeNames"] = {"#v": "version"}
    if not commit([operation]):
        raise HttpError(409, "Ngân sách đã thay đổi. Hãy tải lại.")
    refresh_alerts(sub, [period], previous_limit=old["monthlyLimit"] if old else None)
    return _budget_view(period, get(sub, sk) or item)


def _save_income(sub, data):
    kind, note = data.get("incomeType"), data.get("note", "")
    if kind not in ("ALLOWANCE", "SALARY", "PARTTIME", "OTHER") or not isinstance(note, str):
        raise HttpError(400, "Loại thu nhập hoặc ghi chú không hợp lệ.")
    created = clock()
    spent = _date_string(data.get("spentDate", created.date()))
    identifier = str(uuid4())
    item = new_item(sub, f"INCOME#{spent}#{identifier}", incomeId=identifier, amount=_positive_integer(data.get("amount")),
                    incomeType=kind, note=note, spentDate=spent, monthKey=spent[:7], createdAt=created.isoformat(),
                    version=Decimal(1))
    if not put(item, once=True):
        raise HttpError(409, "Khoản thu đã tồn tại.")
    return item


def _delete_income(sub, sk, version):
    if not re.fullmatch(r"INCOME#\d{4}-\d{2}-\d{2}#[0-9a-f-]{36}", sk) or not get(sub, sk):
        raise HttpError(404, "Không tìm thấy khoản thu.")
    try:
        client("dynamodb").delete_item(
            TableName=os.environ["TABLE_NAME"], Key=pack(new_item(sub, sk)), ConditionExpression="#v = :version",
            ExpressionAttributeNames={"#v": "version"}, ExpressionAttributeValues=pack({":version": version}),
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise HttpError(409, "Phiên bản khoản thu không khớp.") from None


def _category_view(row):
    return {"id": row["SK"].removeprefix("CATEGORY#"), "name": row["name"], "isDefault": False,
            **({"icon": row["icon"]} if "icon" in row else {})}


def _add_category(sub, data):
    name, icon = data.get("name"), data.get("icon")
    if not isinstance(name, str) or not name.strip() or (icon is not None and not isinstance(icon, str)):
        raise HttpError(400, "Tên hoặc icon danh mục không hợp lệ.")
    row = new_item(sub, f"CATEGORY#cat_{uuid4()}", name=name.strip(), createdAt=clock().isoformat(),
                   version=Decimal(1), **({"icon": icon} if icon is not None else {}))
    if not put(row, once=True):
        raise HttpError(409, "Danh mục đã tồn tại.")
    return _category_view(row)


def _delete_category(sub, category, target):
    if not isinstance(category, str) or category in DEFAULT_CATEGORIES or category == target:
        raise HttpError(400, "Chỉ được xóa danh mục tùy chỉnh và cần chọn moveTo khác.")
    validate_category(sub, target)
    source_key = f"CATEGORY#{category}"
    source = get(sub, source_key)
    if not source:
        raise HttpError(404, "Không tìm thấy danh mục.")
    table = os.environ["TABLE_NAME"]
    delete = {"TableName": table, "Key": pack(new_item(sub, source_key)),
              "ConditionExpression": "attribute_exists(PK) AND attribute_not_exists(#v)",
              "ExpressionAttributeNames": {"#v": "version"}}
    if "version" in source:
        delete.update(ConditionExpression="#v = :version", ExpressionAttributeValues=pack({":version": source["version"]}))
    operations = [{"Delete": delete}, *category_write_ops(sub, [target])]
    changed_at = clock().isoformat()
    for row in query(sub, prefix="EXPENSE#"):
        if row.get("categoryId") != category:
            continue
        if len(operations) == 100:
            raise HttpError(409, "Danh mục có quá nhiều khoản chi để chuyển trong một giao dịch.")
        operations.append({"Update": {
            "TableName": table, "Key": pack({"PK": row["PK"], "SK": row["SK"]}),
            "UpdateExpression": "SET categoryId = :dest, #v = :next, updatedAt = :at",
            "ConditionExpression": "categoryId = :source AND #v = :version", "ExpressionAttributeNames": {"#v": "version"},
            "ExpressionAttributeValues": pack({":dest": target, ":source": category, ":version": row["version"],
                                               ":next": row["version"] + Decimal(1), ":at": changed_at}),
        }})
    try:
        saved = commit(operations)
    except ClientError as error:
        detail = error.response["Error"]
        validation_messages = [
            reason.get("Message", "") for reason in error.response.get("CancellationReasons", [])
            if reason.get("Code") == "ValidationError"
        ]
        if detail["Code"] == "ValidationException":
            validation_messages.append(detail.get("Message", ""))
        if any("size" in message.lower() or "4 mb" in message.lower() for message in validation_messages):
            raise HttpError(409, "Giao dịch chuyển danh mục vượt giới hạn DynamoDB.") from None
        raise
    if not saved:
        raise HttpError(409, "Danh mục hoặc khoản chi đã thay đổi. Hãy thử lại.")
