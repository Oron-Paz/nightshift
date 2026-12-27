import re

HIDDEN = "[secret hidden by NightShift]"
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|(?<![A-Za-z0-9_-])(?:"
    r"ns_[\w-]{43}"
    r"|sk-[\w-]{20,}"
    r"|[srp]k_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{36,}"
    r"|github_pat_\w{22,}"
    r"|glpat-[\w-]{20,}"
    r"|xox[abeprs]-[\w-]{10,}"
    r"|xai-[A-Za-z0-9]{40,}"
    r"|hf_[A-Za-z0-9]{30,}"
    r"|npm_[A-Za-z0-9]{36}"
    r"|A(?:KIA|SIA)[0-9A-Z]{16}"
    r"|AIza[\w-]{35}"
    r"|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"
    r")"
    r"|(?<=://)[^\s/@:]+:[^\s/@]+(?=@)",
    re.ASCII | re.DOTALL,
)


def hide(text: str) -> str:
    """Replace keys and passwords whose shape gives them away. Anything subtler gets through."""
    return SECRET.sub(HIDDEN, text)
