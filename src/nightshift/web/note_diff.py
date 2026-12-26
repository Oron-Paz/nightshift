from dataclasses import dataclass
from difflib import unified_diff

LINES_AROUND_A_CHANGE = 2
CHANGES = {"+": "added", "-": "removed", "@": "gap"}


@dataclass(frozen=True)
class DiffLine:
    change: str
    text: str


def compare(old: str, new: str) -> list[DiffLine]:
    lines = unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=LINES_AROUND_A_CHANGE)
    return [DiffLine(CHANGES.get(line[0], "same"), line[1:]) for line in list(lines)[2:]]
