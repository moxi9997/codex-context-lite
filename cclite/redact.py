"""Local privacy redaction helpers for shareable Markdown and CLI exports."""
import re

_RULES = (
    (re.compile(r"/Users/[^/\s\"'`<>|]+"), "/Users/<user>"),
    (re.compile(r"/home/[^/\s\"'`<>|]+"), "/home/<user>"),
    (re.compile(r"\b([A-Za-z]):\\Users\\[^\\\s\"'`<>|]+"), r"\1:\\Users\\<user>"),
    (re.compile(r"\b([A-Za-z]):/Users/[^/\s\"'`<>|]+"), r"\1:/Users/<user>"),
    (re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE), r"\1<redacted>"),
    (re.compile(r"\b((?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|password)\s*[=:]\s*[\"']?)[^\s\"'&;,]{8,}", re.IGNORECASE),
     r"\1<redacted>"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9_]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[0-9A-Z]{16})\b"),
     "<redacted-key>"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<redacted-email>"),
)


def redact_text(text):
    """Mask local user paths, emails, bearer tokens and common credential patterns."""
    value = "" if text is None else str(text)
    for pattern, replacement in _RULES:
        value = pattern.sub(replacement, value)
    return value
