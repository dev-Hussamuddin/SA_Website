"""Order identifiers by numeric runs while retaining their exact printed spelling."""
import re


def roll_key(roll):
    parts = re.split(r"([0-9]+)", roll)
    return tuple(int(part) if i % 2 else part.casefold() for i, part in enumerate(parts)), roll
