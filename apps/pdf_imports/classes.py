"""Academic class identifiers printed in college headings."""
import re


def class_key(value):
    value = re.sub(r"^\s*class\s*[:–-]\s*", "", value, flags=re.I)
    value = re.sub(r"\b(first|second|third)\s+year\b", lambda m: {"first":"FY","second":"SY","third":"TY"}[m[1].lower()], value, flags=re.I)
    text = re.sub(r"[^A-Z0-9]", "", value.upper())
    level = re.match(r"(FY|SY|TY)", text)
    if not level:
        return ""
    course = text[2:]
    course = {"BACHELOROFARTS":"BA", "BACHELOROFCOMMERCE":"BCOM", "COMPUTERSCIENCE":"CS", "BACHELOROFSCIENCE":"BSC"}.get(course, course)
    if course.startswith("BCOM") and ("ACCOUNTING" in course or "ACCOUNTANCY" in course) and "FINANCE" in course:
        course = "BAF"
    elif course.startswith("BCOM") and "MANAGEMENT" in course:
        course = "BMS"
    elif course.startswith("BSC") and ("COMPUTERSCIENCE" in course or course.startswith("BSCCS")):
        course = "CS"
    for code in ("BAF", "BMS", "BCOM", "BSC", "CS", "BA"):
        if course == code or course.startswith(code + "SEMESTER"):
            return level[0] + code
    return ""

def registered_code(value, codes):
    """Return the registered spelling only for an unambiguous heading."""
    heading = re.sub(r"^\s*class\s*[:–-]\s*", "", value, flags=re.I).strip()
    exact = [code for code in codes if code.casefold() == heading.casefold()]
    if len(exact) == 1:
        return exact[0]
    label = re.split(r"\s+sem(?:ester)?\.?\s*[:.-]?\s*(?:[ivxl]+|\d+)\b", heading, maxsplit=1, flags=re.I)[0]
    def identity(text):
        return class_key(text) or "".join(c for c in text.casefold() if c.isalnum())
    matches = [code for code in codes if identity(code) == identity(label)]
    return matches[0] if len(matches) == 1 else ""
