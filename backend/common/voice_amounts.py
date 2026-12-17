import re
from unicodedata import normalize

from common.core import positive_amount


DIGITS = {
    "một": 1, "mốt": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4,
    "năm": 5, "lăm": 5, "sáu": 6, "bảy": 7, "tám": 8, "chín": 9,
}
UNITS = "|".join(DIGITS)
TENS = rf"(?:mười(?:\s+(?:{UNITS}))?|(?:{UNITS})\s+(?:mươi|chục)(?:\s+(?:{UNITS}))?|{UNITS})"
SPOKEN = rf"(?:(?:{UNITS})\s+trăm(?:\s+(?:(?:lẻ|linh)\s+)?{TENS})?|{TENS})"
SCALES = {"k": 1000, "nghìn": 1000, "ngàn": 1000, "triệu": 1_000_000, "tỷ": 1_000_000_000, "tỉ": 1_000_000_000}
AMOUNT = re.compile(
    rf"(?<![\w.,+\-])(?P<number>[0-9]+(?:[.,][0-9]+)*|{SPOKEN})\s*"
    r"(?:(?P<scale>k|nghìn|ngàn|triệu|tỷ|tỉ)(?:\s*(?:đồng|vnd|₫))?|đồng|vnd|₫|đ)(?!\w)"
)
CLAUSES = re.compile(r"(?<!\d)[.,]|[.,](?!\d)|[;!?]|\bvà\b")
CONTEXT = re.compile(
    r"\b(?:tổng cộng|tổng chi|tổng tiền|tạm tính|mỗi|còn lại|thối|trả lại|tiền khách|giảm|"
    r"chiết khấu|nợ|hoặc|hay|khoảng|âm|trừ)\b"
)
COMPOUND_PREFIX = re.compile(r"\b(?:trăm|nghìn|ngàn|triệu|tỷ|tỉ|lẻ|linh|phẩy)$")
CLAUSE_END = re.compile(r"\s*(?:ạ|nhé)?")


def literal_value(number, scale):
    multiplier = SCALES.get(scale, 1)
    if number[0].isdigit():
        if len(number) > 16:
            return None
        if re.fullmatch(r"[0-9]+", number):
            return int(number) * multiplier
        if scale and re.fullmatch(r"[0-9]+[.,][0-9]{1,2}", number):
            whole, fraction = re.split(r"[.,]", number)
            return int(whole) * multiplier + int(fraction) * multiplier // (10 ** len(fraction))
        if not scale and re.fullmatch(r"[0-9]{1,3}(?P<sep>[.,])[0-9]{3}(?:(?P=sep)[0-9]{3})*", number):
            return int(number.replace(".", "").replace(",", ""))
        return None
    words = number.split()
    value = 0
    if len(words) >= 2 and words[1] == "trăm":
        value = DIGITS[words[0]] * 100
        words = words[2:]
        if words and words[0] in {"lẻ", "linh"}:
            words = words[1:]
    if words:
        if words[0] == "mười":
            value += 10 + (DIGITS[words[1]] if len(words) == 2 else 0)
        elif len(words) > 1:
            value += DIGITS[words[0]] * 10 + (DIGITS[words[2]] if len(words) == 3 else 0)
        else:
            value += DIGITS[words[0]]
    return value * multiplier


def explicit_expense_parts(text):
    """Read descriptions and amounts from simple clauses ending in explicit VND."""
    text = normalize("NFC", text).lower()
    if CONTEXT.search(text):
        return None
    parts = []
    for clause in filter(None, (part.strip() for part in CLAUSES.split(text))):
        matches = list(AMOUNT.finditer(clause))
        if len(matches) != 1:
            return None
        match = matches[0]
        description = clause[:match.start()].strip()
        if (not description or not description[-1].isalpha()
                or COMPOUND_PREFIX.search(description) or not CLAUSE_END.fullmatch(clause[match.end():])):
            return None
        amount = literal_value(match["number"], match["scale"])
        if not positive_amount(amount):
            return None
        parts.append((description, amount))
    return parts or None


def explicit_expense_amounts(text):
    parts = explicit_expense_parts(text)
    return [amount for _, amount in parts] if parts else None
