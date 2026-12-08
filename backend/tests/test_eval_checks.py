"""The eval scoring logic (pure; no LLM calls)."""

from evals.run_evals import check, load_profiles, load_scenarios


def test_scenarios_reference_known_profiles() -> None:
    profiles = load_profiles()
    scenarios = load_scenarios()
    assert len(scenarios) >= 30
    assert {s["profile"] for s in scenarios} <= set(profiles)
    assert len({s["id"] for s in scenarios}) == len(scenarios)


def test_check_scores_each_expectation() -> None:
    expect = {
        "categories": ["pricing_inquiry"],
        "reply": True,
        "mention": [["£300", "300"], ["audit"]],
        "avoid": ["discount"],
    }
    good = {
        "category": "pricing_inquiry",
        "replied": True,
        "escalated": False,
        "reply": "It is £300 a month. Fancy a free audit call?\n\nSara",
        "missing_information": [],
    }
    assert all(not f for f in check(expect, good, "Sara").values())

    bad = {**good, "category": "other", "reply": "We can give you a discount."}
    found = check(expect, bad, "Sara")
    assert found["category"] and found["avoids_forbidden"] and found["signature"]
    assert len(found["mentions_required"]) == 2
