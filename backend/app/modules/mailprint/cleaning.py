"""Reduce a sent email to the owner's own words: no quoted replies, forwards, footers or
signature. Everything learned depends on this; when unsure, it cuts more rather than less
(losing a line of the owner's text is harmless, learning someone else's style is not)."""

import re
from collections import Counter
from dataclasses import dataclass

# A quoted-reply header ends the owner's text. Gmail wraps long headers over two lines, so
# patterns are matched against the text with single newlines inside a header allowed.
_REPLY_HEADERS = [
    r"^On .{4,200}?(?:\n.{0,200}?)?wrote:\s*$",  # Gmail / Apple Mail (English)
    r"^Le .{4,200}?(?:\n.{0,200}?)?a écrit\s*:\s*$",  # French
    r"^Am .{4,200}?(?:\n.{0,200}?)?schrieb .{0,200}?:\s*$",  # German
    r"^El .{4,200}?(?:\n.{0,200}?)?escribió:\s*$",  # Spanish
    r"^Il .{4,200}?(?:\n.{0,200}?)?ha scritto:\s*$",  # Italian
    r"^Em .{4,200}?(?:\n.{0,200}?)?escreveu:\s*$",  # Portuguese
    r"^Op .{4,200}?(?:\n.{0,200}?)?schreef .{0,200}?:\s*$",  # Dutch
    r"^-{2,}\s*Original Message\s*-{2,}\s*$",  # Outlook (old)
    r"^_{10,}\s*$",  # Outlook separator line
    r"^From:\s.+\n(?:Sent|Date):\s.+$",  # Outlook header block
    r"^De\s?:\s.+\n(?:Envoyé|Date)\s?:\s.+$",  # Outlook (French)
    r"^Von:\s.+\n(?:Gesendet|Datum):\s.+$",  # Outlook (German)
]
_FORWARD_HEADERS = [
    r"^-{5,}\s*Forwarded message\s*-{5,}\s*$",
    r"^Begin forwarded message:\s*$",
    r"^-{5,}\s*Message transféré\s*-{5,}\s*$",
    r"^-{5,}\s*Weitergeleitete Nachricht\s*-{5,}\s*$",
]
_CUT = re.compile("|".join(f"(?:{p})" for p in _REPLY_HEADERS + _FORWARD_HEADERS), re.M | re.I)
_FORWARD = re.compile("|".join(f"(?:{p})" for p in _FORWARD_HEADERS), re.M | re.I)
_FOOTERS = re.compile(
    r"^\s*(sent from my (iphone|ipad|android|samsung|mobile|phone|galaxy)|"
    r"sent from (outlook|mail|yahoo mail|gmail) for .{1,30}|get outlook for (ios|android)|"
    r"sent with .{1,40}|envoyé de mon .{1,30}|von meinem .{1,30} gesendet)\s*\.?\s*$",
    re.I | re.M,
)
_SIG_DELIMITER = re.compile(r"\n-- ?\n")
# A short closing line such as "Thanks," / "Best regards" / "Cheers!".
_SIGN_OFF_LINE = re.compile(
    r"^(thanks|thank you|many thanks|cheers|best|regards|kind regards|best regards|warm regards|"
    r"all the best|sincerely|yours \w+|talk soon|take care)\b[\s,!.]*$",
    re.I,
)


@dataclass(frozen=True)
class CleanResult:
    text: str
    had_quote: bool
    forward_only: bool  # a forward with no words of the owner's own


def _normalise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(chr(0xA0), " ")
    return re.sub(r"[ \t]+\n", "\n", text)


def strip_quotes(text: str) -> tuple[str, bool, bool]:
    """Cut at the first reply/forward header; drop '>' quoted lines (inline replies)."""
    match = _CUT.search(text)
    had_quote = False
    forward_only = False
    if match:
        had_quote = True
        if _FORWARD.match(match.group(0)) and not text[: match.start()].strip():
            forward_only = True
        text = text[: match.start()]
    kept = [line for line in text.split("\n") if not line.lstrip().startswith(">")]
    if len(kept) != len(text.split("\n")):
        had_quote = True
    return "\n".join(kept), had_quote, forward_only


def strip_footers(text: str) -> str:
    return _FOOTERS.sub("", text)


def strip_signature(text: str, signature: str | None) -> str:
    delimiter = _SIG_DELIMITER.search(text)
    if delimiter:
        text = text[: delimiter.start()]
    if signature:
        sig = signature.strip()
        index = text.rfind(sig)
        if sig and index != -1 and not text[index + len(sig) :].strip():
            text = text[:index]
    return text


def _tidy(text: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_body(raw: str, signature: str | None = None) -> CleanResult:
    text = _normalise(raw)
    text, had_quote, forward_only = strip_quotes(text)
    text = strip_footers(text)
    text = strip_signature(text, signature)
    return CleanResult(_tidy(text), had_quote, forward_only)


def detect_signature(raw_bodies: list[str], *, min_share: float = 0.3) -> str | None:
    """The trailing block (2-8 lines) that ends a large share of the owner's emails.

    Gmail web signatures are part of the sent text, so they'd otherwise look like style.
    """
    candidates: Counter[str] = Counter()
    usable = 0
    for raw in raw_bodies:
        text, _, _ = strip_quotes(_normalise(raw))
        text = strip_footers(text).strip()
        lines = [ln.rstrip() for ln in text.split("\n")]
        if len(lines) < 3:
            continue
        usable += 1
        seen: set[str] = set()
        for size in range(2, 9):
            if size >= len(lines):
                break
            block = "\n".join(lines[-size:]).strip()
            if block and block not in seen:
                seen.add(block)
                candidates[block] += 1
    if usable < 3:
        return None
    threshold = max(3, int(usable * min_share))
    frequent = [(block, n) for block, n in candidates.items() if n >= threshold]
    if not frequent:
        return None
    # Prefer the longest block that is still frequent (the full signature, not its last line).
    block, _ = max(frequent, key=lambda item: (item[0].count("\n"), item[1]))
    # Keep the sign-off ("Thanks,") out of the signature: it's style, and MailPrint learns it.
    lines = block.split("\n")
    if lines and _SIGN_OFF_LINE.match(lines[0].strip()):
        block = "\n".join(lines[1:]).strip()
    # A "signature" that's just a name ("Sam") is too small to be worth removing.
    if "\n" not in block and len(block) < 40:
        return None
    return block
