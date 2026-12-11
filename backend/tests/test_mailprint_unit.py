"""MailPrint pure logic: cleaning, features, layered profiles, redaction, checks, learning."""

from app.ai.response_generation import build_reply_messages
from app.ai.schemas import EmailForAI, StyleGuidance
from app.modules.ai_config.schemas import Communication, ResponseLength, default_config
from app.modules.mailprint import calibration
from app.modules.mailprint import stylometrics as sm
from app.modules.mailprint.cleaning import clean_body, detect_signature
from app.modules.mailprint.contexts import detect_language, resolve_context
from app.modules.mailprint.discovery import kmeans
from app.modules.mailprint.learning import deterministic
from app.modules.mailprint.profile import (
    Layer,
    Profile,
    ResolvedStyle,
    Source,
    layers_for,
    manual_layer,
    meta_entry,
    render_style,
    resolve,
    set_path,
)
from app.modules.mailprint.redaction import redact
from app.modules.mailprint.style_check import check_style
from tests.helpers import classification

# --- Cleaning -------------------------------------------------------------------------------


def test_clean_body_drops_quoted_history_and_footer() -> None:
    raw = (
        "Hi Sam,\n\nThursday works for me.\n\nThanks,\nAli\n\nSent from my iPhone\n\n"
        "On Tue, 3 Dec 2026 at 10:00, Sam <sam@x.com> wrote:\n> Can we meet?\n> Sam"
    )
    result = clean_body(raw)
    assert "Can we meet" not in result.text
    assert "iPhone" not in result.text
    assert "Thursday works for me." in result.text
    assert result.had_quote


def test_detect_signature_finds_the_repeated_block_but_keeps_the_sign_off() -> None:
    sig = "Ali Khan\nHead of Sales | Acme\n+44 20 7946 0000"
    bodies = [f"Hi,\n\nMessage {i} here.\n\nThanks,\n{sig}" for i in range(6)] + ["Short."]
    found = detect_signature(bodies)
    assert found is not None and "Head of Sales" in found
    assert "Thanks" not in found
    assert detect_signature(["One.", "Two.", "Three."]) is None


# --- Features -------------------------------------------------------------------------------


def test_features_capture_greeting_sign_off_and_formality() -> None:
    casual = sm.message_features("Hey Sam,\n\nYep that's fine, I'll sort it!\n\nCheers", "Sam")
    formal = sm.message_features(
        "Dear Mr Smith,\n\nI would be grateful if you could confirm the arrangement at your "
        "earliest convenience.\n\nKind regards,",
        "Mr Smith",
    )
    assert casual["greeting"] == "Hey {first_name},"
    assert casual["sign_off"] == "Cheers"
    assert formal["sign_off"] == "Kind regards,"
    assert casual["formality"] < formal["formality"]


def test_simhash_marks_near_duplicates() -> None:
    base = "Thanks for your order, it will ship within {} working days from our warehouse"
    a = sm.simhash(base.format("two"))
    b = sm.simhash(base.format("three"))
    c = sm.simhash("Can we move our meeting to Friday afternoon instead, something came up")
    assert sm.hamming(a, b) < sm.hamming(a, c)


def test_language_detection() -> None:
    assert detect_language("Thanks for the update, I will have a look at it tomorrow.") == "en"
    assert detect_language("Gracias por la información, lo reviso mañana y te escribo.") == "es"


# --- Layered profile -------------------------------------------------------------------------


def _layer(**fields: object) -> Layer:
    data = Profile().model_dump(mode="json")
    meta = {}
    for path, value in fields.items():
        set_path(data, path, value)
        meta[path] = meta_entry(Source.LEARNED, confidence=0.8)
    return Layer(data, meta)


def test_manual_ai_settings_beat_learned_values_but_defaults_do_not() -> None:
    learned = _layer(
        greeting={"default": "Hey {first_name},", "variants": []},
        length={"words_min": 10, "words_max": 40, "paragraphs_max": 1},
    )
    config = default_config()
    # Nothing set by hand: learned values pass through.
    data, meta = resolve(layers_for(config, [learned]))
    assert data["greeting"]["default"] == "Hey {first_name},"
    assert data["length"]["words_max"] == 40
    # A greeting typed in AI settings wins and is a requirement.
    config.communication = Communication(greeting="Hello", response_length=ResponseLength.DETAILED)
    data, meta = resolve(layers_for(config, [learned]))
    assert data["greeting"]["default"] == "Hello"
    assert meta["greeting"]["source"] == Source.USER
    assert data["length"]["words_max"] == 320


def test_value_set_on_the_mailprint_page_beats_ai_settings() -> None:
    mine = Layer(*_layer(greeting={"default": "Hiya,", "variants": []}).__dict__.values())
    mine.meta["greeting"] = meta_entry(Source.USER, locked=True)
    config = default_config()
    config.communication = Communication(greeting="Hello")
    data, _ = resolve(layers_for(config, [mine]))
    assert data["greeting"]["default"] == "Hiya,"
    assert manual_layer(config.communication).meta["greeting"]["locked"] is True


def test_render_style_only_mentions_set_fields() -> None:
    data, meta = resolve([_layer(formality=2, **{"vocabulary.avoid": ["per my last email"]})])
    lines = render_style(ResolvedStyle(Profile.model_validate(data), meta))
    text = "\n".join(lines)
    assert "Formality: 2/5" in text
    assert '"per my last email"' in text
    assert "Greeting" not in text


def test_context_resolution_prefers_user_choice_then_relationship() -> None:
    assert resolve_context("colleague", 0.9, category_key=None, user_set=False).key == "colleague"
    assert resolve_context("unknown", 0.0, category_key="support", user_set=False).key in {
        "customer_support",
        "professional",
    }
    assert resolve_context("unknown", 0.0, category_key=None, user_set=False).key == "professional"


# --- Retrieval safety -------------------------------------------------------------------------


def test_redaction_removes_facts_but_keeps_rhythm() -> None:
    text = (
        "Hi Sarah, the price is £1,200 and I can do 12 March. Call 020 7946 0000 or see "
        "https://acme.com/q/123. Ref INV-20931."
    )
    out = redact(text, ["Sarah"])
    for leaked in ("£1,200", "12 March", "7946", "acme.com", "Sarah"):
        assert leaked not in out
    assert out.startswith("Hi {name}, the price is {amount}")


# --- Style check ------------------------------------------------------------------------------


def _style(**fields: object) -> ResolvedStyle:
    data, meta = resolve([_layer(**fields)])
    return ResolvedStyle(Profile.model_validate(data), meta)


def test_style_check_flags_mismatches() -> None:
    style = _style(
        greeting={"default": "Hi {first_name},", "variants": []},
        sign_off={"default": "Thanks,", "variants": []},
        length={"words_min": 5, "words_max": 20, "paragraphs_max": 1},
        **{"vocabulary.avoid": ["circle back"]},
    )
    good = check_style("Hi Sam,\n\nFriday works. I'll send it over today.\n\nThanks,", style)
    assert good == []
    bad = check_style(
        "Dear Sam,\n\n" + "Let me circle back on this. " * 12 + "\n\nBest regards,", style
    )
    codes = {i.code for i in bad}
    assert {"greeting", "sign_off", "too_long", "avoid_phrase"} <= codes
    assert not any(i.blocking for i in bad)


def test_style_check_blocks_facts_copied_from_old_emails() -> None:
    style = _style()
    # Examples to the same recipient aren't redacted, so their facts could leak into a reply.
    example = "Sure, the discounted price for you is £450 per month until June."
    issues = check_style(
        "Sure, our price is £450 per month.",
        style,
        examples=[example],
        allowed_facts_text="Pricing: £99 per month.",
    )
    assert any(i.code == "copied_fact" and i.blocking for i in issues)
    ok = check_style(
        "Sure, our price is £99 per month.", style, allowed_facts_text="Pricing: £99 per month."
    )
    assert not any(i.code == "copied_fact" for i in ok)


def test_reply_prompt_carries_style_and_untrusted_examples() -> None:
    messages = build_reply_messages(
        default_config(),
        EmailForAI("Sam", "sam@x.com", "Hi", "Can we meet?"),
        classification(),
        [],
        personal=StyleGuidance(
            lines=['Greeting: "Hey {first_name},".'],
            examples=["Hey {name}, sounds good!"],
            fixes=["Shorten it to at most 40 words."],
        ),
    )
    system, user = messages[0].content, messages[1].content
    assert "Write the way the account owner writes" in system
    assert 'Greeting: "Hey {first_name},"' in system
    assert "<<<EXAMPLES" in user and "Do NOT reuse facts" in user
    assert "Shorten it to at most 40 words." in user


# --- Learning ---------------------------------------------------------------------------------


def test_deterministic_edit_observations() -> None:
    original = (
        "Dear Sam,\n\nThank you very much for getting in touch with us about the delivery. "
        "We are looking into it and will update you shortly with more information.\n\n"
        "Kind regards,"
    )
    final = "Hi Sam,\n\nThanks, looking into it now.\n\nCheers,"
    found = {o.feature: o.value for o in deterministic(original, final)}
    assert found["greeting"]["to"] == "Hi {first_name},"
    assert found["sign_off"]["to"] == "Cheers,"
    assert found["length"]["direction"] == "shorter"


def test_calibration_answers_map_to_profile_fields() -> None:
    fields = calibration.answers_to_fields({"formality": "a", "greeting": "b", "length": "either"})
    assert fields["formality"] == 2
    assert fields["greeting"]["default"] == "Dear {first_name},"
    assert "length" not in fields


def test_kmeans_separates_obvious_clusters() -> None:
    points = [[0.0, 0.0]] * 5 + [[1.0, 1.0]] * 5
    labels = kmeans(points, 2)
    assert len(set(labels[:5])) == 1 and len(set(labels[5:])) == 1
    assert labels[0] != labels[5]
