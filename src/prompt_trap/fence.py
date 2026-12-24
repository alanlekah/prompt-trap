"""Put untrusted text into a prompt so that it stays data.

Angle brackets are swapped for look-alike characters, so the text can neither close the tag around it nor
open a new one. Zero width and tag characters are removed, because a human reader cannot see them.
"""

import re
from html import escape

_INVISIBLE = re.compile("[\u200b\u200c\u200d\u2060-\u2064\ufeff\u00ad\u180e\U000e0000-\U000e007f]")
_NAME = re.compile(r"[A-Za-z][\w-]*")


def strip_invisible(text: object) -> str:
    """Return `text` without zero width characters, soft hyphens and Unicode tag characters.

    None becomes "". Emoji that are joined with a zero width joiner fall apart into their parts.
    """
    return _INVISIBLE.sub("", "" if text is None else str(text))


def neutral(text: object) -> str:
    """Return `text` without invisible characters and with < and > replaced by \u2039 and \u203a."""
    return strip_invisible(text).replace("<", "\u2039").replace(">", "\u203a")


def fence(tag: str, text: object, *, limit: int | None = None, **attrs: object) -> str:
    """Wrap untrusted `text` in `<tag>` ... `</tag>`, keeping at most `limit` characters of it.

    Attribute values are escaped. Tag and attribute names are meant to be your own constants: a name that is
    not `[A-Za-z][\\w-]*` raises ValueError.
    """
    for name in (tag, *attrs):
        if not _NAME.fullmatch(name):
            raise ValueError(f"not a valid tag or attribute name: {name!r}")
    head = "".join(f' {name}="{escape(strip_invisible(value))}"' for name, value in attrs.items())
    return f"<{tag}{head}>\n{neutral(text)[:limit]}\n</{tag}>"
