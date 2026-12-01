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
