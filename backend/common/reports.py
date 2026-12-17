from datetime import date, timedelta

from common.core import HttpError, now
from common.ledger import ledger_date, ledger_rows, ledger_totals

MONTHS = {"month": 1, "quarter": 3, "year": 12}


def shift_month(value, offset):
    year, month_index = divmod(value.year * 12 + value.month - 1 + offset, 12)
    return date(year, month_index + 1, 1)


def bounds(kind, anchor):
    if kind == "day":
        return anchor, anchor + timedelta(days=1)
    if kind == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=7)
    size = MONTHS[kind]
    start = date(anchor.year, 1 + ((anchor.month - 1) // size) * size, 1)
    return start, shift_month(start, size)


def period_summary(sub, start, end):
    rows = list(ledger_rows(sub, start, end))
    return {"start": start.isoformat(), "end": (end - timedelta(days=1)).isoformat(), **ledger_totals(rows)}, rows


def report_periods(sub, params):
    today = now().date()
    kind = params.get("period", "month")
    if kind not in ("day", "week", *MONTHS):
        raise HttpError(400, "Kỳ báo cáo phải là ngày, tuần, tháng, quý hoặc năm.")
    anchor = ledger_date(params["date"]) if "date" in params else today
    if anchor > today:
        raise HttpError(400, "Chọn ngày báo cáo từ hôm nay trở về trước.")

    start, full_end = bounds(kind, anchor)
    previous_start, previous_full_end = bounds(kind, start - timedelta(days=1))
    end = min(full_end, today + timedelta(days=1))
    in_progress = start <= today < full_end
    previous_end = min(previous_full_end, previous_start + (end - start)) if in_progress else previous_full_end
    current, rows = period_summary(sub, start, end)
    previous, previous_rows = period_summary(sub, previous_start, previous_end)
    periods = {"period": kind, "inProgress": in_progress, "current": current, "previous": previous}
    return periods, rows, previous_rows


def category_increases(current, previous):
    if not previous["totalSpent"]:
        return []
    changes = [{"category": category, "current": amount, "previous": previous["byCategory"][category],
                "increase": amount - previous["byCategory"][category]}
               for category, amount in current["byCategory"].items() if amount > previous["byCategory"][category]]
    return sorted(changes, key=lambda entry: entry["increase"], reverse=True)


def report(sub, params):
    periods, rows, _ = report_periods(sub, params)
    kind, current, previous = periods["period"], periods["current"], periods["previous"]
    start = date.fromisoformat(current["start"])
    end = date.fromisoformat(current["end"]) + timedelta(days=1)

    series = {}
    step = start
    by_month = kind in ("quarter", "year")
    while step < end:
        series[step.isoformat()] = {"date": step.isoformat(), "income": 0, "expense": 0}
        step = shift_month(step, 1) if by_month else step + timedelta(days=1)
    for row in rows:
        prefix, stamp, _ = row["SK"].split("#")
        key = stamp[:7] + "-01" if by_month else stamp[:10]
        series[key][prefix.lower()] += int(row["totalAmount"])
    if kind == "day":
        trend = [{"date": previous["start"], "income": previous["totalIncome"], "expense": previous["totalSpent"]},
                 *series.values()]
    else:
        trend = list(series.values())

    categories = current["byCategory"]
    largest = max(categories, key=categories.get) if current["totalSpent"] else None
    return {**periods, "series": trend, "largestCategory": largest,
            "reviewCategories": category_increases(current, previous)[:3]}
