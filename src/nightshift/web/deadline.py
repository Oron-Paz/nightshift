from datetime import UTC, datetime, timedelta

from nightshift.errors import Invalid

MAX_OFFSET_MINUTES = 14 * 60


def parse(local: str, utc_offset_minutes: str) -> datetime | None:
    """Read a datetime-local field. The offset uses JavaScript's sign: UTC minus local time. Blank means UTC."""
    if not local.strip():
        return None
    try:
        offset = int(utc_offset_minutes or 0)
        value = datetime.fromisoformat(local).replace(tzinfo=UTC)
        if abs(offset) > MAX_OFFSET_MINUTES:
            raise ValueError
        return value + timedelta(minutes=offset)
    except (ValueError, OverflowError) as error:
        raise Invalid("Deadline needs a date and a time, or leave it empty.") from error


def field_value(deadline: datetime | None) -> str:
    return deadline.astimezone(UTC).strftime("%Y-%m-%dT%H:%M") if deadline else ""
