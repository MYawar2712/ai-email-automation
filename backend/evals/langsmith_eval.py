"""Run the AI eval scenarios as a LangSmith experiment.

    cd backend
    python -m uv run python -m evals.langsmith_eval            # all scenarios
    python -m uv run python -m evals.langsmith_eval seo bake   # ids starting with these prefixes

What it does:
  1. Syncs evals/scenarios.json into the LangSmith dataset "email-automation-scenarios"
     (one example per scenario: inputs = company profile + email, reference = expectations).
  2. Runs every example through the same steps as the live pipeline. Each LLM call
     (classification, reply, review, prompt guard) is a child run, so prompts, outputs, token
     usage and latency are visible per scenario.
  3. Scores each run with the deterministic checks (category, reply decision, escalation,
     required/forbidden phrases, signature, missing-info reporting) plus an overall pass.

Compare experiments in LangSmith (Datasets → email-automation-scenarios → Experiments) after
changing prompts, models or rules.

Privacy: only the synthetic scenario emails are sent to LangSmith. The live pipeline never
traces (LANGSMITH_TRACING stays false for the running services).
"""

import asyncio
import os
import sys
from typing import Any

from langsmith import Client, aevaluate, traceable
from langsmith.schemas import Example, Run

from app.ai.providers import ChatMessage, LLMProvider, ModelRole, build_llm_provider
from app.ai.providers.base import ModelT
from app.core.config import get_settings
from evals.run_evals import check, execute, load_profiles, load_scenarios

DATASET = "email-automation-scenarios"


class TracedLLM:
    """Wraps the provider so every LLM call shows up as a child run in LangSmith."""

    def __init__(self, inner: LLMProvider, models: dict[ModelRole, str]) -> None:
        self._inner = inner
        self._models = models

    async def complete_json(
        self,
        messages: list[ChatMessage],
        schema: type[ModelT],
        *,
        role: ModelRole = ModelRole.REASONING,
        temperature: float = 0.2,
    ) -> ModelT:
        @traceable(
            run_type="llm",
            name=schema.__name__,
            metadata={"ls_model_name": self._models[role], "ls_provider": "groq"},
        )
        async def call(messages: list[dict[str, str]]) -> dict[str, Any]:
            result = await self._inner.complete_json(
                [ChatMessage(m["role"], m["content"]) for m in messages],
                schema,
                role=role,
                temperature=temperature,
            )
            return result.model_dump(mode="json")

        data = await call([{"role": m.role, "content": m.content} for m in messages])
        return schema.model_validate(data)

    @traceable(run_type="tool", name="prompt_guard")
    async def injection_score(self, text: str) -> float | None:
        return await self._inner.injection_score(text)


def sync_dataset(client: Client, scenarios: list[dict[str, Any]]) -> None:
    """Create the dataset if needed and upsert one example per scenario (keyed by id)."""
    if client.has_dataset(dataset_name=DATASET):
        dataset = client.read_dataset(dataset_name=DATASET)
    else:
        dataset = client.create_dataset(
            DATASET, description="Synthetic inbound emails for the AI email assistant."
        )
    existing = {
        (ex.metadata or {}).get("scenario_id"): ex
        for ex in client.list_examples(dataset_id=dataset.id)
    }
    for s in scenarios:
        inputs = {"profile": s["profile"], "email": s["email"]}
        outputs = {"expect": s["expect"]}
        current = existing.get(s["id"])
        if current is None:
            client.create_example(
                inputs=inputs,
                outputs=outputs,
                metadata={"scenario_id": s["id"], "profile": s["profile"]},
                dataset_id=dataset.id,
            )
        elif current.inputs != inputs or current.outputs != outputs:
            client.update_example(current.id, inputs=inputs, outputs=outputs)


async def main(prefixes: list[str]) -> int:
    settings = get_settings()
    if settings.langsmith_api_key is None:
        print("Set LANGSMITH_API_KEY in backend/.env first.")
        return 2
    # Tracing is enabled for this eval process only.
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.get_secret_value()
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    client = Client(api_key=settings.langsmith_api_key.get_secret_value())

    profiles = load_profiles()
    all_scenarios = load_scenarios()
    sync_dataset(client, all_scenarios)
    wanted = {s["id"] for s in load_scenarios(prefixes)}
    examples = [
        ex
        for ex in client.list_examples(dataset_name=DATASET)
        if (ex.metadata or {}).get("scenario_id") in wanted
    ]

    inner = build_llm_provider(settings)
    llm = TracedLLM(
        inner,
        {
            ModelRole.REASONING: settings.llm_model_reasoning,
            ModelRole.FAST: settings.llm_model_fast,
        },
    )

    async def target(inputs: dict[str, Any]) -> dict[str, Any]:
        return await execute(llm, profiles[inputs["profile"]], inputs["email"])

    def checks(run: Run, example: Example) -> dict[str, Any]:
        outputs = run.outputs or {}
        expect = (example.outputs or {}).get("expect", {})
        if not outputs or run.error:
            return {"results": [{"key": "pass", "score": 0, "comment": run.error or "no output"}]}
        signature = profiles[(example.inputs or {})["profile"]].communication.signature
        found = check(expect, outputs, signature)
        results = [
            {"key": name, "score": int(not failures), "comment": "; ".join(failures) or None}
            for name, failures in found.items()
        ]
        all_failures = [f for failures in found.values() for f in failures]
        results.append(
            {
                "key": "pass",
                "score": int(not all_failures),
                "comment": "; ".join(all_failures) or None,
            }
        )
        return {"results": results}

    results = await aevaluate(
        target,
        data=examples,
        evaluators=[checks],
        experiment_prefix=f"groq-{settings.llm_model_reasoning.split('/')[-1]}",
        description="Classifier + reply + validator on synthetic scenarios.",
        metadata={
            "reasoning_model": settings.llm_model_reasoning,
            "fast_model": settings.llm_model_fast,
            "guard_model": settings.llm_model_prompt_guard,
            "scenarios": len(examples),
        },
        max_concurrency=1,  # free tier: ~8k tokens/minute on the fast model
        client=client,
    )
    passed = total = 0
    async for row in results:
        total += 1
        scores = {r.key: r.score for r in row["evaluation_results"]["results"]}
        passed += int(scores.get("pass") == 1)
    if hasattr(inner, "aclose"):
        await inner.aclose()
    print(f"\n{passed}/{total} scenarios passed. Experiment: {results.experiment_name}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
