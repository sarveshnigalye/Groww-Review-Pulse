"""Clean review text and redact personal data.

Wording is never changed beyond removing markup, invisible characters, extra
whitespace and personal data, because quotes must be verbatim. Choosing which
reviews to keep is the job of filters.py.

When a pattern is uncertain it redacts. The cost is one review that cannot be
quoted; the cost of the opposite mistake is leaked personal data.
"""

from __future__ import annotations

import html
import re
import unicodedata
from typing import NamedTuple

_FLAGS = re.IGNORECASE

# Only real tags, so "price < 100 and > 50" and "<3" survive.
_BLOCK_TAG = re.compile(r"</?(?:br|p|div|li|ul|ol|h[1-6])\b[^<>]*>", _FLAGS)
_INLINE_TAG = re.compile(r"</?(?:a|b|i|u|s|em|strong|span|font|img|small|big)\b[^<>]*>", _FLAGS)

# Zero-width and text-direction characters. The joiners U+200C and U+200D stay:
# Hindi spelling and combined emoji depend on them.
_INVISIBLE = re.compile("[­​‎‏‪-‮⁠-⁤⁦-⁩﻿]")

_MAIL_HOSTS = r"(?:gmail|googlemail|yahoo|ymail|hotmail|outlook|live|icloud|rediffmail|proton(?:mail)?)"
_ID_LABEL = (
    r"(?:user|customer|client|device|demat|dp|bo|ticket|complaint|request|order|"
    r"transaction|txn|payment|ref(?:erence)?|folio|application)"
)
_ID_VALUE = r"(?=[\w/-]*\d)[\w/-]{4,}"

# Earlier entries win when matches overlap.
_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("URL", re.compile(r"(?:https?://|www\.|\b(?:t|wa)\.me/|\bbit\.ly/)\S*[^\s.,;:!?)\]}'\"]", _FLAGS)),
    ("EMAIL", re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+", _FLAGS)),
    # "name @ gmail.com", "name at gmail dot com", "name@gmail com"
    ("EMAIL", re.compile(
        rf"[\w.+%-]+\s*(?:@|[(\[]\s*at\s*[)\]]|\bat\b)\s*{_MAIL_HOSTS}\s*(?:\.|\bdot\b|\s)\s*(?:com|in|co)\b",
        _FLAGS)),
    ("UPI", re.compile(r"[\w.-]{2,}@[a-z][a-z0-9]+\b", _FLAGS)),
    ("USERNAME", re.compile(r"(?<![\w@])@(?!groww)[a-z_][\w.]*\w", _FLAGS)),
    ("NAME", re.compile(r"(?<=\bmy name is )(?!not\b)[^\W\d_]+(?:\s+(?-i:[A-Z])[^\W\d_]+){0,2}", _FLAGS)),
    ("DEVICE_ID", re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", _FLAGS)),
    ("DEVICE_ID", re.compile(r"\b[0-9a-f]{2}(?:([:-])[0-9a-f]{2})(?:\1[0-9a-f]{2}){4}\b", _FLAGS)),  # MAC
    ("IP_ADDRESS", re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.]*\d)")),
    ("CARD", re.compile(r"(?<!\d)(?!(?:(?:19|20)\d\d[\s-]){3})\d{4}([\s-])\d{4}\1\d{4}\1\d{4}(?!\d)")),
    ("PAN", re.compile(r"\b[a-z]{5}\d{4}[a-z]\b", _FLAGS)),
    ("ACCOUNT", re.compile(
        r"\b(?:a/?c|acct?|account)\s*(?:no|number|num)\b\.?\s*(?:is\b)?[\s:#-]*\d[\d\s-]{3,20}\d", _FLAGS)),
    ("ID", re.compile(
        rf"\b{_ID_LABEL}[\s_-]*(?:id|no|number|num|code)\b\.?\s*(?:is\b)?[\s:#=-]*{_ID_VALUE}", _FLAGS)),
    ("ID", re.compile(rf"\b(?:utr|imei|ucc|uid)\b(?:\s*(?:no|number))?\.?\s*(?:is\b)?[\s:#=-]*{_ID_VALUE}", _FLAGS)),
    # 4-4-4 digits, but not three years in a row such as "2023 2024 2025".
    ("AADHAAR", re.compile(
        r"(?<!\d)(?!(?:(?:19|20)\d\d[\s-]){2}(?:19|20)\d\d)[2-9]\d{3}([\s-]?)\d{4}\1\d{4}(?!\d)")),
    # Indian mobile: 10 digits together, or grouped 5-5, 3-3-4 or 4-3-3. Two round
    # numbers such as "60000-70000" or "77500 78000" are prices, not a phone number.
    ("PHONE", re.compile(
        r"(?<!\d)(?:(?:\+|00)?91[\s-]?|0)?(?!\d{3}00[\s-]\d{3}00(?!\d))"
        r"[6-9](?:\d{9}|\d{4}[\s.-]\d{5}|\d{2}[\s.-]\d{3}[\s.-]\d{4}|\d{3}[\s.-]\d{3}[\s.-]\d{3})(?!\d)")),
    ("PHONE", re.compile(r"(?<![\d.])0\d{2,4}[\s-]\d{6,8}(?!\d)")),          # landline
    ("PHONE", re.compile(r"\+\d{1,3}(?:[\s-]?\d){9,12}(?!\d)")),             # international
    ("ACCOUNT", re.compile(r"(?<!\d)(?<!\d\.)(?<!₹)\d{9,18}(?!\d)")),
]


class CleanText(NamedTuple):
    text: str
    has_redaction: bool


def _ascii_digits(text: str) -> str:
    """Same-length copy with digits from any script as 0-9, so ९८७... is also caught."""
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


def _pii_spans(text: str) -> list[tuple[int, int, str]]:
    shadow = _ascii_digits(text)
    spans: list[tuple[int, int, str]] = []
    for label, pattern in _PII_PATTERNS:
        for match in pattern.finditer(shadow):
            start, end = match.span()
            overlapping = [s for s in spans if s[0] < end and start < s[1]]
            if overlapping:
                # Cover everything matched, keeping the earlier label.
                label_kept = overlapping[0][2]
                start = min(start, *(s[0] for s in overlapping))
                end = max(end, *(s[1] for s in overlapping))
                spans = [s for s in spans if s not in overlapping]
                spans.append((start, end, label_kept))
            else:
                spans.append((start, end, label))
    return sorted(spans)


def find_pii(text: str) -> list[str]:
    """Labels of the personal data found. Never returns the data itself."""
    return [label for _, _, label in _pii_spans(text)]


def redact(text: str) -> CleanText:
    spans = _pii_spans(text)
    for start, end, label in reversed(spans):
        text = f"{text[:start]}[REDACTED_{label}]{text[end:]}"
    return CleanText(text, bool(spans))


def normalise(text: str) -> str:
    """Remove markup, invisible characters and extra whitespace."""
    text = html.unescape(text)  # first, so "&lt;br&gt;" is also seen as a tag
    text = _INLINE_TAG.sub("", _BLOCK_TAG.sub(" ", text))
    text = unicodedata.normalize("NFC", _INVISIBLE.sub("", text))
    text = "".join(" " if unicodedata.category(c) == "Cc" else c for c in text)
    return " ".join(text.split())


def clean_text(text: str) -> CleanText:
    return redact(normalise(text))
