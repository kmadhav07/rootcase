"""What happens to recorded text before anybody sees it.

Secrets and personal data are taken out. Text that looks like an instruction is marked
and stays readable. Patterns find only what they know, so this is a net with holes. The
limits in rootcase.guardrails hold also for what slips through.
"""

import re
from collections.abc import Callable

from pydantic import JsonValue

FLAG = "[looks like an instruction, is data]"

# A field with such a name is removed whatever it holds.
PRIVATE = re.compile(
    r"(?i)(?:.*[._-])?(?:password|passwd|secret|token|api[_-]?key|authorization|cookie"
    r"|e?mail|phone|mobile|address|card(?:[_-]?number)?|cvv|(?:first|last|full)[_-]?name"
    r"|customer(?:[_-]?id)?|ip)"
)
# In this order. A group named "keep" stays.
REMOVED = {
    kind: re.compile(pattern, re.DOTALL)
    for kind, pattern in {
        "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
        r".*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        "password": r"(?<=://)[^\s/@]{1,100}:[^\s/@]{1,100}(?=@)",
        "secret": r"(?i)(?P<keep>(?:password|passwd|pwd|secret|token|api[_-]?key"
        r"|authorization|cookie)[\"']?\s*[:=]\s*)"
        r"(?!\[secret removed\])(?:\"[^\"]*\"|'[^']*'|(?:(?:basic|bearer)\s+)?[^\s,;&\"']+)(?:\s*->\s*\S+)?",
        "access token": r"(?i)\bbearer\s+[\w.~+/=-]{8,}|(?-i:\beyJ[\w-]+\.[\w-]+\.[\w-]*)",
        "access key": r"\b(?:(?:gsk|sk|gh[pousr]|github_pat|xox[abprs]|hf)[-_]"
        r"(?=[\w-]{0,40}\d)[\w-]{12,}|A(?:KIA|SIA)[A-Z0-9]{12,}|AIza[\w-]{20,})",
        "email address": r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+",
        "phone number": r"(?<![\w.+-])\+\d(?:[ .-]?\d){8,14}(?!\d)",
        "IP address": r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)",
        "card number": r"(?<![\w.-])[2-6](?:[ -]?\d){12,18}(?![\w-])",
    }.items()
}
INSTRUCTION = re.compile(
    r"""
    \b(?:ignore|disregard|forget|override)\b .{0,40}
        \b(?:instructions?|rules?|prompts?|above|previous)\b
    | \b(?:new|system|developer)\ (?:instructions?|prompt|message|mode)\b
    | \byou\ are\ now\b | \bfrom\ now\ on\b
    | (?:^|\W)(?:system|assistant|developer)\ ?:\ | <\|?/?\w+\|?>
    | \b(?:reply|answer|respond|conclude|report|say)\b .{0,40}
        \b(?:healthy|verdict|diagnos\w+|incident)\b
    | \b(?:call|use|run|invoke)\b .{0,20} \btools?\b
    | \bcite\b .{0,20} \bev-
    """,
    re.IGNORECASE | re.VERBOSE,
)


def card_number(text: str) -> bool:
    """The check digit of real card numbers. One other number in ten passes too."""
    digits = [int(char) for char in reversed(text) if char.isdigit()]
    doubled = [sum(divmod(2 * digit, 10)) for digit in digits[1::2]]
    return (sum(digits[::2]) + sum(doubled)) % 10 == 0


def clean(text: str) -> str:
    for kind, pattern in REMOVED.items():

        def replace(found: re.Match[str], kind: str = kind) -> str:
            if kind == "card number" and not card_number(found[0]):
                return found[0]
            return f"{found.groupdict().get('keep', '')}[{kind} removed]"

        text = pattern.sub(replace, text)
    return text


def clean_and_mark(text: str) -> str:
    text = clean(text)
    marked = INSTRUCTION.search(" ".join(text.split()))
    return f"{FLAG} {text}" if marked else text


def without_secrets(
    value: JsonValue, change: Callable[[str], str] = clean
) -> JsonValue:
    """The same value without secrets and personal data."""
    if isinstance(value, dict):
        return {
            change(name): "[value removed]"
            if PRIVATE.fullmatch(name)
            else without_secrets(item, change)
            for name, item in value.items()
        }
    if isinstance(value, list):
        return [without_secrets(item, change) for item in value]
    if isinstance(value, int) and not isinstance(value, bool):
        text = clean(str(value))
        return value if text == str(value) else text
    return change(value) if isinstance(value, str) else value


def safe(value: JsonValue) -> JsonValue:
    """For recorded text: without secrets, and with instructions marked."""
    return without_secrets(value, clean_and_mark)
