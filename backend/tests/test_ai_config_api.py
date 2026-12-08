"""AI configuration API against real Postgres, with a fake LLM."""

from typing import Any

from httpx import AsyncClient

from app.ai.interpreter import Interpretation
from app.ai.schemas import Classification, GeneratedReply
from tests.fakes import FakeLLM

BASE = "/api/v1/ai-config"


async def get_config(c: AsyncClient) -> dict[str, Any]:
    resp = await c.get(BASE)
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


async def test_new_org_gets_defaults_at_version_zero(owner: AsyncClient) -> None:
    body = await get_config(owner)
    assert body["version"] == 0
    assert len(body["config"]["categories"]) == 11


async def test_manual_save_creates_versions_and_diff(owner: AsyncClient) -> None:
    body = await get_config(owner)
    cfg = body["config"]
    cfg["company"]["company_name"] = "Acme"
    cfg["communication"]["tone"] = "formal"
    resp = await owner.put(BASE, json={"base_version": 0, "config": cfg})
    assert resp.status_code == 200, resp.text
    assert resp.json()["version"] == 1

    # Saving identical content does not create a new version.
    same = await owner.put(BASE, json={"base_version": 1, "config": cfg})
    assert same.json()["version"] == 1 and same.json()["changes"] == []

    # Stale base version is rejected.
    stale = await owner.put(BASE, json={"base_version": 0, "config": cfg})
    assert stale.status_code == 409

    reloaded = await get_config(owner)
    assert reloaded["version"] == 1
    assert reloaded["config"]["company"]["company_name"] == "Acme"
    assert reloaded["config"]["communication"]["tone"] == "formal"

    versions = (await owner.get(f"{BASE}/versions")).json()
    assert [v["version"] for v in versions] == [1]
    paths = {c["path"] for c in versions[0]["changes"]}
    assert {"company.company_name", "communication.tone"} <= paths


async def test_invalid_config_rejected(owner: AsyncClient) -> None:
    cfg = (await get_config(owner))["config"]
    cfg["rules"] = [{"kind": "never", "text": "x", "category_key": "missing_cat"}]
    resp = await owner.put(BASE, json={"base_version": 0, "config": cfg})
    assert resp.status_code == 422


async def test_restore_creates_new_version(owner: AsyncClient) -> None:
    cfg = (await get_config(owner))["config"]
    cfg["company"]["company_name"] = "First"
    await owner.put(BASE, json={"base_version": 0, "config": cfg})
    cfg["company"]["company_name"] = "Second"
    await owner.put(BASE, json={"base_version": 1, "config": cfg})

    resp = await owner.post(f"{BASE}/versions/1/restore", json={"base_version": 2})
    assert resp.status_code == 200
    assert resp.json()["version"] == 3
    body = await get_config(owner)
    assert body["config"]["company"]["company_name"] == "First"
    versions = (await owner.get(f"{BASE}/versions")).json()
    assert [v["source"] for v in versions] == ["rollback", "manual", "manual"]


def interpretation(**overrides: Any) -> Interpretation:
    data: dict[str, Any] = {
        "summary": "Set tone and add a discount rule",
        "operations": [
            {
                "op": "set_communication_field",
                "field": "tone",
                "value": "friendly_professional",
                "summary": "Use a friendly professional tone",
            },
            {
                "op": "add_rule",
                "rule_kind": "never",
                "value": "Promise discounts without approval",
                "summary": "Never promise discounts",
            },
            {
                "op": "set_company_field",
                "field": "secret_field",
                "value": "x",
                "summary": "Invalid change from the model",
            },
        ],
        "questions": ["Which currency do you use?"],
        "conflicts": [],
    }
    data.update(overrides)
    return Interpretation.model_validate(data)


async def test_interpret_then_apply_selected_changes(owner: AsyncClient, fake_llm: FakeLLM) -> None:
    fake_llm.set(Interpretation, interpretation())
    resp = await owner.post(f"{BASE}/interpret", json={"text": "Be friendly. No discounts."})
    assert resp.status_code == 201, resp.text
    proposal = resp.json()
    assert proposal["status"] == "pending"
    assert proposal["questions"] == ["Which currency do you use?"]
    errors = [o["error"] for o in proposal["operations"]]
    assert errors[0] is None and errors[1] is None
    assert "unknown company field" in errors[2]
    assert {c["path"] for c in proposal["preview_changes"]} >= {"communication.tone", "rules"}

    # The user's text is passed to the model as delimited data alongside the current config.
    prompt = fake_llm.prompts_for(Interpretation)[0]
    assert "<<<INSTRUCTIONS" in prompt and "Be friendly. No discounts." in prompt

    # Nothing changes until applied.
    assert (await get_config(owner))["version"] == 0

    # Apply only the rule (index 1), not the tone change.
    applied = await owner.post(f"{BASE}/proposals/{proposal['id']}/apply", json={"selected": [1]})
    assert applied.status_code == 200, applied.text
    body = await get_config(owner)
    assert body["version"] == 1
    assert body["config"]["communication"]["tone"] == "professional"
    assert [r["text"] for r in body["config"]["rules"]] == ["Promise discounts without approval"]
    versions = (await owner.get(f"{BASE}/versions")).json()
    assert versions[0]["source"] == "interpreter"

    again = await owner.post(f"{BASE}/proposals/{proposal['id']}/apply", json={"selected": [0]})
    assert again.status_code == 409


async def test_applying_invalid_change_fails_cleanly(owner: AsyncClient, fake_llm: FakeLLM) -> None:
    fake_llm.set(Interpretation, interpretation())
    proposal = (await owner.post(f"{BASE}/interpret", json={"text": "do stuff"})).json()
    resp = await owner.post(f"{BASE}/proposals/{proposal['id']}/apply", json={"selected": [2]})
    assert resp.status_code == 400
    assert (await get_config(owner))["version"] == 0


async def test_discard_proposal(owner: AsyncClient, fake_llm: FakeLLM) -> None:
    fake_llm.set(Interpretation, interpretation())
    proposal = (await owner.post(f"{BASE}/interpret", json={"text": "x y z"})).json()
    assert (await owner.post(f"{BASE}/proposals/{proposal['id']}/discard")).status_code == 204
    got = (await owner.get(f"{BASE}/proposals/{proposal['id']}")).json()
    assert got["status"] == "discarded"


async def test_preview_uses_profile_and_reports_blocked_phrases(
    owner: AsyncClient, fake_llm: FakeLLM
) -> None:
    cfg = (await get_config(owner))["config"]
    cfg["company"]["company_name"] = "BrightLeaf"
    cfg["communication"]["signature"] = "Olive\nBrightLeaf"
    cfg["blocked_phrases"] = ["guaranteed"]
    await owner.put(BASE, json={"base_version": 0, "config": cfg})

    fake_llm.set(
        Classification,
        {
            "primary_intent": "pricing question",
            "category_key": "pricing_inquiry",
            "priority": "normal",
            "sentiment": "neutral",
            "customer_intent": "buy",
            "requires_reply": True,
            "is_spam": False,
            "is_automated": False,
            "needs_human": False,
            "needs_human_reason": None,
            "language": "English",
            "confidence": 0.92,
        },
    )
    fake_llm.set(
        GeneratedReply,
        {
            "subject": "ignored",
            "body": "Hi Sam,\n\nResults are guaranteed.\n\nBest,",
            "language": "English",
            "missing_information": ["exact price"],
            "claims": [],
            "confidence": 0.8,
        },
    )
    resp = await owner.post(
        f"{BASE}/preview",
        json={"sender_name": "Sam", "subject": "Pricing", "body": "How much is SEO?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["classification"]["category_key"] == "pricing_inquiry"
    assert body["subject"] == "Re: Pricing"
    assert body["body"].endswith("Olive\nBrightLeaf")
    assert body["blocked_phrases_found"] == ["guaranteed"]
    assert "BrightLeaf" in fake_llm.prompts_for(GeneratedReply)[0]


async def test_ai_endpoints_require_auth(api: AsyncClient) -> None:
    assert (await api.get(BASE)).status_code == 401
    assert (await api.post(f"{BASE}/interpret", json={"text": "hello"})).status_code == 401
