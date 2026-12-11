"""The writing profile: schema, per-field provenance (source/confidence/lock), layering
(base -> language -> context) and rendering into the reply prompt.

Precedence when the same field is set in several places:
    safety/business rules (AI settings)  >  fields the user set or locked
    >  learned context profile  >  learned base profile  >  AI-settings communication defaults
"""

import copy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.exceptions import InvalidInputError
from app.modules.ai_config.schemas import AiConfig, Communication, ResponseLength, Tone

Frequency = Literal["never", "rarely", "sometimes", "usually", "always"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Variant(_Model):
    when: str = Field(max_length=200)
    use: str = Field(max_length=200)


class Phrase(_Model):
    default: str = Field(default="", max_length=200)
    variants: list[Variant] = Field(default_factory=list, max_length=6)


class LengthRange(_Model):
    words_min: int = Field(default=0, ge=0, le=2000)
    words_max: int = Field(default=0, ge=0, le=2000)
    paragraphs_max: int = Field(default=0, ge=0, le=30)


class Sentences(_Model):
    avg_words: float | None = Field(default=None, ge=0, le=80)
    contractions: Frequency | None = None
    exclamations: Frequency | None = None


class Formatting(_Model):
    bullets: str = Field(default="", max_length=200)
    emoji: Frequency | None = None


class Vocabulary(_Model):
    prefer: list[str] = Field(default_factory=list, max_length=20)
    avoid: list[str] = Field(default_factory=list, max_length=40)


class Profile(_Model):
    summary: str = Field(default="", max_length=600)
    formality: int | None = Field(default=None, ge=1, le=5)
    tone: list[str] = Field(default_factory=list, max_length=6)
    greeting: Phrase = Field(default_factory=Phrase)
    sign_off: Phrase = Field(default_factory=Phrase)
    length: LengthRange = Field(default_factory=LengthRange)
    sentences: Sentences = Field(default_factory=Sentences)
    formatting: Formatting = Field(default_factory=Formatting)
    vocabulary: Vocabulary = Field(default_factory=Vocabulary)
    structure: list[str] = Field(default_factory=list, max_length=10)
    spelling: str = Field(default="", max_length=10)
    do_not: list[str] = Field(default_factory=list, max_length=15)


# Fields the user can see, edit, lock and that learning manages (one provenance entry each).
FIELD_PATHS = (
    "summary",
    "formality",
    "tone",
    "greeting",
    "sign_off",
    "length",
    "sentences",
    "formatting",
    "vocabulary.prefer",
    "vocabulary.avoid",
    "structure",
    "spelling",
    "do_not",
)
FIELD_LABELS = {
    "summary": "Voice summary",
    "formality": "Formality",
    "tone": "Tone",
    "greeting": "Greeting",
    "sign_off": "Sign-off",
    "length": "Length",
    "sentences": "Sentences",
    "formatting": "Formatting",
    "vocabulary.prefer": "Phrases you use",
    "vocabulary.avoid": "Phrases you never use",
    "structure": "Structure habits",
    "spelling": "Spelling",
    "do_not": "Things you don't do",
}
# Changes MailPrint may apply by itself (when auto-apply is on); others are only suggested.
LOW_RISK_PATHS = {
    "greeting",
    "sign_off",
    "vocabulary.avoid",
    "vocabulary.prefer",
    "length",
    "sentences",
    "formatting",
    "spelling",
}


class Source:
    USER = "user"
    LEARNED = "learned"
    FEEDBACK = "feedback"
    CALIBRATION = "calibration"


def get_path(data: dict[str, Any], path: str) -> Any:
    node: Any = data
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def set_path(data: dict[str, Any], path: str, value: Any) -> None:
    """Copy-on-write: nested dicts along the path are copied, never changed in place, so a
    shallow copy of a stored profile can be edited without touching the stored row (which
    would hide the change from diffing and from SQLAlchemy)."""
    parts = path.split(".")
    node = data
    for part in parts[:-1]:
        child = dict(node.get(part) or {})
        node[part] = child
        node = child
    node[parts[-1]] = value


def validate_value(path: str, value: Any) -> Any:
    """Validate one field's value through the full schema; returns the normalised value."""
    data = Profile().model_dump(mode="json")
    set_path(data, path, value)
    try:
        profile = Profile.model_validate(data)
    except ValidationError as exc:
        problem = exc.errors()[0].get("msg", "invalid value") if exc.errors() else "invalid value"
        raise InvalidInputError(f"{FIELD_LABELS.get(path, path)}: {problem}.") from exc
    return get_path(profile.model_dump(mode="json"), path)


def meta_entry(
    source: str, *, confidence: float = 1.0, evidence: int = 0, locked: bool = False
) -> dict[str, Any]:
    return {
        "source": source,
        "confidence": round(confidence, 3),
        "evidence": evidence,
        "locked": locked,
        "at": datetime.now(UTC).isoformat(),
    }


def is_locked(meta: dict[str, Any], path: str) -> bool:
    return bool(meta.get(path, {}).get("locked"))


@dataclass
class ProfileChange:
    path: str
    before: Any
    after: Any


def diff_profiles(before: dict[str, Any], after: dict[str, Any]) -> list[ProfileChange]:
    return [
        ProfileChange(p, get_path(before, p), get_path(after, p))
        for p in FIELD_PATHS
        if get_path(before, p) != get_path(after, p)
    ]


# --- Layering ---------------------------------------------------------------------------------


@dataclass
class Layer:
    profile: dict[str, Any]
    meta: dict[str, Any]


@dataclass
class ResolvedStyle:
    profile: Profile
    meta: dict[str, Any] = field(default_factory=dict)  # path -> provenance of the winning value
    context_key: str = "professional"
    language: str = "und"

    def has(self, path: str) -> bool:
        return path in self.meta


def resolve(layers: list[Layer]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Later layers override earlier ones, field by field (only fields they actually set)."""
    data = Profile().model_dump(mode="json")
    meta: dict[str, Any] = {}
    for layer in layers:
        for path in FIELD_PATHS:
            if path in layer.meta:
                set_path(data, path, copy.deepcopy(get_path(layer.profile, path)))
                meta[path] = layer.meta[path]
    return data, meta


_LENGTH_FROM_SETTING = {
    ResponseLength.SHORT: (20, 70, 2),
    ResponseLength.MEDIUM: (50, 160, 3),
    ResponseLength.DETAILED: (120, 320, 6),
}
_FORMALITY_FROM_TONE = {
    Tone.FORMAL: 5,
    Tone.PROFESSIONAL: 4,
    Tone.TECHNICAL: 4,
    Tone.FRIENDLY_PROFESSIONAL: 3,
    Tone.EMPATHETIC: 3,
    Tone.PERSUASIVE: 3,
    Tone.INFORMAL: 2,
}


def manual_layer(comm: Communication) -> Layer:
    """Communication settings the user changed by hand in AI settings, as a locked layer.

    Values still at their defaults are not treated as choices, so learned values can fill them.
    """
    defaults = Communication()
    data = Profile().model_dump(mode="json")
    meta: dict[str, Any] = {}
    if comm.greeting.strip():
        set_path(data, "greeting", {"default": comm.greeting.strip(), "variants": []})
        meta["greeting"] = meta_entry(Source.USER, locked=True)
    if comm.sign_off.strip():
        set_path(data, "sign_off", {"default": comm.sign_off.strip(), "variants": []})
        meta["sign_off"] = meta_entry(Source.USER, locked=True)
    if comm.response_length != defaults.response_length:
        lo, hi, paras = _LENGTH_FROM_SETTING[comm.response_length]
        set_path(data, "length", {"words_min": lo, "words_max": hi, "paragraphs_max": paras})
        meta["length"] = meta_entry(Source.USER, locked=True)
    if comm.tone != defaults.tone:
        set_path(data, "formality", _FORMALITY_FROM_TONE[comm.tone])
        set_path(data, "tone", [comm.tone.value.replace("_", " ")])
        meta["formality"] = meta_entry(Source.USER, locked=True)
        meta["tone"] = meta_entry(Source.USER, locked=True)
    if comm.use_emojis != defaults.use_emojis:
        set_path(data, "formatting", {"bullets": "", "emoji": "sometimes"})
        meta["formatting"] = meta_entry(Source.USER, locked=True)
    return Layer(data, meta)


# --- Rendering --------------------------------------------------------------------------------

_FORMALITY_WORDS = {
    1: "very casual",
    2: "casual",
    3: "friendly but professional",
    4: "professional",
    5: "formal",
}


def _must(meta: dict[str, Any], path: str) -> str:
    return " (required)" if meta.get(path, {}).get("source") == Source.USER else ""


def render_style(style: ResolvedStyle) -> list[str]:
    """Compact WRITING STYLE lines for the reply prompt (only fields that are actually set)."""
    p, m = style.profile, style.meta
    lines: list[str] = []
    if style.has("summary") and p.summary:
        lines.append(f"Voice: {p.summary}")
    if style.has("formality") and p.formality:
        lines.append(f"Formality: {p.formality}/5 ({_FORMALITY_WORDS[p.formality]}).")
    if style.has("tone") and p.tone:
        lines.append(f"Tone: {', '.join(p.tone)}.{_must(m, 'tone')}")
    for path, label in (("greeting", "Greeting"), ("sign_off", "Sign-off")):
        phrase: Phrase = getattr(p, path)
        if style.has(path) and (phrase.default or phrase.variants):
            text = f'{label}: "{phrase.default}"' if phrase.default else f"{label}: none"
            if phrase.variants:
                text += "; " + "; ".join(f'when {v.when}: "{v.use}"' for v in phrase.variants)
            lines.append(text + "." + _must(m, path))
    if style.has("greeting") and "{" in p.greeting.default:
        lines.append(
            "Fill {first_name}/{last_name} from the recipient's name; if unknown, drop the name."
        )
    if style.has("length") and p.length.words_max:
        text = f"Length: about {p.length.words_min}-{p.length.words_max} words"
        if p.length.paragraphs_max:
            text += f", at most {p.length.paragraphs_max} short paragraphs"
        lines.append(text + "." + _must(m, "length"))
    if style.has("sentences"):
        s = p.sentences
        bits = []
        if s.avg_words:
            bits.append(f"about {round(s.avg_words)} words per sentence")
        if s.contractions:
            bits.append(f"contractions: {s.contractions}")
        if s.exclamations:
            bits.append(f"exclamation marks: {s.exclamations}")
        if bits:
            lines.append("Sentences: " + "; ".join(bits) + ".")
    if style.has("formatting"):
        f = p.formatting
        if f.bullets:
            lines.append(f"Lists: {f.bullets}.")
        if f.emoji:
            lines.append(f"Emojis: {f.emoji}.")
    if style.has("vocabulary.prefer") and p.vocabulary.prefer:
        lines.append(
            "Phrases they naturally use: " + "; ".join(f'"{x}"' for x in p.vocabulary.prefer)
        )
    if style.has("vocabulary.avoid") and p.vocabulary.avoid:
        lines.append("Never use: " + "; ".join(f'"{x}"' for x in p.vocabulary.avoid) + ".")
    if style.has("structure") and p.structure:
        lines.append("Structure: " + "; ".join(p.structure) + ".")
    if style.has("spelling") and p.spelling:
        lines.append(f"Spelling: {p.spelling}.")
    if style.has("do_not") and p.do_not:
        lines.append("Don't: " + "; ".join(p.do_not) + ".")
    return lines


def describe_for_user(profile: Profile) -> str:
    """One plain-language sentence for the MailPrint page."""
    bits: list[str] = []
    if profile.tone:
        bits.append(", ".join(profile.tone[:3]).capitalize())
    if profile.length.words_max:
        bits.append(f"{profile.length.words_min}-{profile.length.words_max} words")
    if profile.greeting.default:
        bits.append(f'opens with "{profile.greeting.default}"')
    if profile.sign_off.default:
        bits.append(f'signs off "{profile.sign_off.default}"')
    return "; ".join(bits)


def layers_for(config: AiConfig, stored: list[Layer]) -> list[Layer]:
    """Learned layers, then the AI-settings communication values the user changed by hand on top
    (manual choices beat learned ones). A field the user edited on the MailPrint page itself is
    the most specific choice, so it is not overridden by the AI-settings value."""
    manual = manual_layer(config.communication)
    user_set = {
        path
        for layer in stored
        for path, entry in layer.meta.items()
        if entry.get("source") == Source.USER
    }
    manual.meta = {p: m for p, m in manual.meta.items() if p not in user_set}
    return [*stored, manual]
