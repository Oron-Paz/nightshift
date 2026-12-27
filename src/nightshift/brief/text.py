import re
from datetime import datetime, timedelta

from nightshift.quoting import one_line

PLAIN_WORDS = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{1,20}(?![0-9A-Za-z])| ")
IDENTIFIER = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
COMMON_SCRIPTS = re.compile("[\u0080-\u0dff\u2000-\u9fff\uac00-\ud7ff\uf900-\uffff]")
TOKENS_PER_PLAIN_CHAR = 0.3
TOKENS_PER_SYMBOL = 1
TOKENS_PER_COMMON_BYTE = 0.5
TOKENS_PER_RARE_BYTE = 1


def estimate_tokens(text: str) -> float:
    text = IDENTIFIER.sub("0" * 36, text)
    plain = sum(map(len, PLAIN_WORDS.findall(text)))
    symbols = sum(map(str.isascii, text)) - plain
    common = len("".join(COMMON_SCRIPTS.findall(text)).encode())
    rare = len(text.encode()) - plain - symbols - common
    return (
        plain * TOKENS_PER_PLAIN_CHAR
        + symbols * TOKENS_PER_SYMBOL
        + common * TOKENS_PER_COMMON_BYTE
        + rare * TOKENS_PER_RARE_BYTE
    )


def owner_lines(text: str) -> str:
    return "\n  ".join(line for line in map(one_line, text.splitlines()) if line)


def ago(then: datetime, now: datetime) -> str:
    return "just now" if now - then < timedelta(minutes=1) else f"{span(now - then)} ago"


def span(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return f"{max(minutes, 1)}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // (24 * 60)}d"
