"""Cold start: a 1-minute "which reply sounds more like you?" quiz, and pasted samples.

Each quiz answer sets one profile field with source=calibration. Real sent mail and edits
later refine those values (calibration is a starting point, not a lock).
"""

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.ai.providers import ChatMessage, LLMError, LLMProvider, ModelRole

Choice = Literal["a", "b", "either"]


@dataclass(frozen=True)
class Dimension:
    key: str
    question: str
    a_label: str
    b_label: str
    a_instruction: str
    b_instruction: str
    path: str
    a_value: Any
    b_value: Any


DIMENSIONS = [
    Dimension(
        "formality",
        "Which tone sounds more like you?",
        "Relaxed",
        "Polished",
        "relaxed and conversational, contractions, short sentences",
        "polished and professional, no contractions, complete sentences",
        "formality",
        2,
        4,
    ),
    Dimension(
        "length",
        "How much do you usually write?",
        "Short and direct",
        "Thorough",
        "two or three sentences, straight to the point",
        "three short paragraphs with context and next steps",
        "length",
        {"words_min": 15, "words_max": 60, "paragraphs_max": 1},
        {"words_min": 80, "words_max": 180, "paragraphs_max": 3},
    ),
    Dimension(
        "greeting",
        "How do you open?",
        "Hi Sam,",
        "Dear Sam,",
        "open with 'Hi Sam,'",
        "open with 'Dear Sam,'",
        "greeting",
        {"default": "Hi {first_name},", "variants": []},
        {"default": "Dear {first_name},", "variants": []},
    ),
    Dimension(
        "sign_off",
        "How do you sign off?",
        "Thanks,",
        "Kind regards,",
        "end with 'Thanks,'",
        "end with 'Kind regards,'",
        "sign_off",
        {"default": "Thanks,", "variants": []},
        {"default": "Kind regards,", "variants": []},
    ),
    Dimension(
        "energy",
        "Which energy fits you?",
        "Warm and upbeat",
        "Calm and neutral",
        "warm and upbeat, one exclamation mark is fine",
        "calm and neutral, no exclamation marks",
        "sentences",
        {"avg_words": None, "contractions": "usually", "exclamations": "sometimes"},
        {"avg_words": None, "contractions": "rarely", "exclamations": "never"},
    ),
]
BY_KEY = {d.key: d for d in DIMENSIONS}

SAMPLE_EMAIL = (
    "Hi, could we move Thursday's call to Friday morning? Also, could you send over the "
    "updated proposal before then? Thanks, Sam"
)


class SamplePair(BaseModel):
    dimension: str
    a: str = Field(description="Reply written in style A.")
    b: str = Field(description="Reply written in style B.")


class QuizSamples(BaseModel):
    pairs: list[SamplePair]


def _fallback_pair(d: Dimension) -> SamplePair:
    short_a = "Friday morning works for me. I'll send the updated proposal by Thursday."
    if d.key == "formality":
        return SamplePair(
            dimension=d.key,
            a="Sure, Friday's great! I'll get the proposal over to you tomorrow.",
            b="Friday morning would suit me well. I will send "
            "you the updated proposal before then.",
        )
    if d.key == "length":
        return SamplePair(
            dimension=d.key,
            a=short_a,
            b="Thanks for letting me know. Friday "
            "morning works well for me, so let's move the call.\n\nI'll send the "
            "updated proposal by Thursday so you have time to review it. If "
            "anything is unclear, we can go through it on the call.",
        )
    if d.key == "greeting":
        return SamplePair(dimension=d.key, a=f"Hi Sam,\n\n{short_a}", b=f"Dear Sam,\n\n{short_a}")
    if d.key == "sign_off":
        return SamplePair(
            dimension=d.key, a=f"{short_a}\n\nThanks,", b=f"{short_a}\n\nKind regards,"
        )
    return SamplePair(
        dimension=d.key,
        a="Friday's perfect! Proposal coming your way tomorrow.",
        b="Friday morning works. I will send the proposal tomorrow.",
    )


async def quiz(llm: LLMProvider | None) -> list[dict[str, str]]:
    pairs = {d.key: _fallback_pair(d) for d in DIMENSIONS}
    if llm is not None:
        spec = "\n".join(
            f"- dimension '{d.key}': A = {d.a_instruction}; B = {d.b_instruction}"
            for d in DIMENSIONS
        )
        messages = [
            ChatMessage(
                "system",
                "Write pairs of short email replies that differ ONLY in the named dimension, so "
                "a person can pick the one that sounds like them. Keep everything else equal.",
            ),
            ChatMessage("user", f"Email to reply to:\n{SAMPLE_EMAIL}\n\nPairs:\n{spec}"),
        ]
        try:
            result = await llm.complete_json(messages, QuizSamples, role=ModelRole.FAST)
            for pair in result.pairs:
                if pair.dimension in BY_KEY and pair.a.strip() and pair.b.strip():
                    pairs[pair.dimension] = pair
        except LLMError:
            pass  # templates are good enough
    return [
        {
            "dimension": d.key,
            "question": d.question,
            "a_label": d.a_label,
            "b_label": d.b_label,
            "a": pairs[d.key].a,
            "b": pairs[d.key].b,
        }
        for d in DIMENSIONS
    ]


def answers_to_fields(answers: dict[str, Choice]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, choice in answers.items():
        d = BY_KEY.get(key)
        if d is None or choice == "either":
            continue
        fields[d.path] = d.a_value if choice == "a" else d.b_value
    if "formality" in fields:
        fields["tone"] = ["relaxed", "friendly"] if fields["formality"] <= 2 else ["professional"]
    return fields


def pasted_id(text: str) -> str:
    return "pasted:" + hashlib.sha256(text.strip().encode()).hexdigest()[:40]


def now() -> datetime:
    return datetime.now(UTC)
