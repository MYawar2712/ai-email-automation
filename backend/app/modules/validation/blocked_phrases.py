"""Deterministic blocked-phrase check (no AI involved)."""

import re
import unicodedata

# Hyphen/dash look-alikes (e.g. U+2011 non-breaking hyphen, which LLMs often emit).
_DASH_CODEPOINTS = (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212, 0xFE63, 0xFF0D)
_DASHES = re.compile("[" + "".join(map(chr, _DASH_CODEPOINTS)) + "]")


def normalise_text(text: str) -> str:
    """Case-, width-, whitespace- and dash-insensitive form used for phrase matching."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _DASHES.sub("-", text)
    return re.sub(r"\s+", " ", text)


_normalise = normalise_text


def find_blocked_phrases(text: str, phrases: list[str]) -> list[str]:
    """Return the configured phrases that occur in `text` (case/whitespace-insensitive,
    whole-word boundaries where the phrase starts/ends with a word character)."""
    haystack = _normalise(text)
    found: list[str] = []
    for phrase in phrases:
        needle = _normalise(phrase).strip()
        if not needle:
            continue
        pattern = re.escape(needle)
        if needle[0].isalnum():
            pattern = r"(?<!\w)" + pattern
        if needle[-1].isalnum():
            pattern += r"(?!\w)"
        if re.search(pattern, haystack):
            found.append(phrase)
    return found
