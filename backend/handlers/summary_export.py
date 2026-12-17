import csv
import os
from datetime import date, timedelta
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from io import StringIO

from common.core import HttpError, client, response, user
from common.db_helper import _date_string, get, pack, query_month, unpack
from common.reports import shift_month
from handlers._v5 import DEFAULT_CATEGORIES, VN_TIMEZONE, clock, http_endpoint, integer_param, month_key, route_params

_MAX_TREND_ITEMS = 2000


@http_endpoint
def lambda_handler(event):
    """Trả tổng hợp, xu hướng hoặc CSV thu chi của người dùng."""
    sub, _ = user(event)
    _, params = route_params(event)
    route = event["httpMethod"], event["resource"]
    if route == ("GET", "/trends/weekly"):
        return response(200, _weekly_trends(sub, params))
    if route == ("GET", "/summary"):
        return response(200, _summary(sub, month_key(params.get("month"))))
    if route == ("GET", "/export"):
        period = month_key(params.get("month"))
        result = response(200, {})
        result["headers"].update({"Content-Type": "text/csv; charset=utf-8",
                                  "Content-Disposition": f'attachment; filename="finmate-{period}.csv"'})
        result["body"] = _csv(sub, period)
        return result
    raise HttpError(404, "Không tìm thấy đường dẫn.")


def _weekly_trends(sub, params):
    raw_count = params.get("weeks", "8")
    if not isinstance(raw_count, str) or len(raw_count) > 2:
        raise HttpError(400, "Số tuần phải từ 1 đến 12.")
    count = int(integer_param(raw_count))
    if count > 12:
        raise HttpError(400, "Số tuần phải từ 1 đến 12.")
    today = clock().date()
    end = date.fromisoformat(_date_string(params.get("endDate", today)))
    if end > today or end.toordinal() <= end.weekday() + (count - 1) * 7:
        raise HttpError(400, "Ngày kết thúc không hợp lệ cho khoảng tuần đã chọn.")
    first = end - timedelta(days=end.weekday() + (count - 1) * 7)
    weeks = []
    for index in range(count):
        start = first + timedelta(weeks=index)
        sunday = start + timedelta(days=6)
        weeks.append({"weekStart": start.isoformat(), "weekEnd": sunday.isoformat(), "isPartial": sunday > end,
                      "totalSpent": Decimal(0), "byCategory": dict.fromkeys(DEFAULT_CATEGORIES, Decimal(0))})

    pages = client("dynamodb").get_paginator("query").paginate(
        TableName=os.environ["TABLE_NAME"],
        KeyConditionExpression="PK = :owner AND SK BETWEEN :first AND :last",
        ExpressionAttributeValues=pack({":owner": f"USER#{sub}", ":first": f"EXPENSE#{first}#",
                                        ":last": f"EXPENSE#{end}#~"}),
        ProjectionExpression="spentDate, amount, categoryId",
        ConsistentRead=True,
        PaginationConfig={"PageSize": _MAX_TREND_ITEMS + 1, "MaxItems": _MAX_TREND_ITEMS + 1},
    )
    item_count = 0
    for page in pages:
        item_count += len(page["Items"])
        if item_count > _MAX_TREND_ITEMS:
            raise HttpError(400, "Khoảng thời gian quá lớn, hãy giảm số tuần")
        for item in map(unpack, page["Items"]):
            row = weeks[(date.fromisoformat(item["spentDate"]) - first).days // 7]
            category = item["categoryId"]
            row["totalSpent"] += item["amount"]
            row["byCategory"][category] = row["byCategory"].get(category, Decimal(0)) + item["amount"]
    complete = [week["totalSpent"] for week in weeks if not week["isPartial"]]
    average = (sum(complete) / len(complete)).quantize(Decimal(1), rounding=ROUND_HALF_UP) if complete else Decimal(0)
    return {"timezone": VN_TIMEZONE, "weekStartDay": "MONDAY", "weeks": weeks, "averagePerWeek": average}


def _summary(sub, period):
    start = date.fromisoformat(f"{period}-01")
    stop = shift_month(start, 1)
    today = clock().date()
    elapsed = max(0, (min(today + timedelta(days=1), stop) - start).days)
    cutoff = min(today, stop - timedelta(days=1)).isoformat()
    total_income = sum((row["amount"] for row in query_month(sub, period, "INCOME")
                        if row["spentDate"] <= cutoff), Decimal(0))
    total_spent = sum((row["amount"] for row in query_month(sub, period, "EXPENSE")
                       if row["spentDate"] <= cutoff), Decimal(0))
    previous = shift_month(start, -1).isoformat()[:7]
    previous_spent = sum((row["amount"] for row in query_month(sub, previous, "EXPENSE")), Decimal(0))
    average = total_spent / elapsed if elapsed else Decimal(0)
    days = (stop - start).days
    result = {
        "balance": total_income - total_spent,
        "avgDailySpent": average.quantize(Decimal(1), rounding=ROUND_HALF_UP),
        "vsLastMonthPct": ((total_spent - previous_spent) * 100 / previous_spent).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP) if previous_spent else None,
        "forecastMonthEnd": (average * days).quantize(Decimal(1), rounding=ROUND_HALF_UP),
    }
    budget = get(sub, f"BUDGET#{period}") or {}
    limit = budget.get("monthlyLimit", 0)
    if limit > 0 and average > 0:
        day = int((limit / average).to_integral_value(rounding=ROUND_FLOOR)) + 1
        if day <= days:
            result["forecastExceedDate"] = (start + timedelta(days=day - 1)).isoformat()
    return result


def _cell(value):
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _csv(sub, period):
    buffer = StringIO(newline="")
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(("loai", "ngay", "so_tien_vnd", "danh_muc", "ten_giao_dich", "ghi_chu", "nguon"))
    for kind, label in (("EXPENSE", "Chi"), ("INCOME", "Thu")):
        for row in query_month(sub, period, kind):
            writer.writerow((label, row["spentDate"], str(int(row["amount"])),
                             _cell(row.get("categoryId", row.get("incomeType", ""))), _cell(row.get("merchant", "")),
                             _cell(row.get("note", "")), row.get("source", "")))
    return buffer.getvalue()
