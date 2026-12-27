from nightshift.errors import Invalid


def text(value: str, field: str, limit: int, *, required: bool = True) -> str:
    cleaned = value.replace("\x00", "").encode(errors="replace").decode().strip()
    if required and not cleaned:
        raise Invalid(f"{field} can't be empty.")
    if len(cleaned) > limit:
        raise Invalid(f"{field} is {len(cleaned)} characters. The limit is {limit}. Shorten it and try again.")
    return cleaned
