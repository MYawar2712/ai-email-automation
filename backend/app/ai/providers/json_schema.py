"""Turn a Pydantic model into a JSON schema accepted by OpenAI-style strict structured output.

Strict mode requires: every object has additionalProperties=false and lists all properties in
`required`; refs are inlined here for maximum provider compatibility; validation keywords that
strict mode rejects are dropped (Pydantic re-validates the result anyway).
"""

from typing import Any

from pydantic import BaseModel

_DROP_KEYS = {
    "title",
    "default",
    "format",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minItems",
    "maxItems",
    "uniqueItems",
    "examples",
    "discriminator",
}


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    raw = model.model_json_schema()
    defs: dict[str, Any] = raw.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].rsplit("/", 1)[-1]
                return resolve(defs[name])
            out = {k: resolve(v) for k, v in node.items() if k not in _DROP_KEYS}
            if out.get("type") == "object" or "properties" in out:
                out["type"] = "object"
                props = out.get("properties", {})
                out["required"] = list(props.keys())
                out["additionalProperties"] = False
            if "allOf" in out and len(out["allOf"]) == 1:
                merged = out.pop("allOf")[0]
                merged.update({k: v for k, v in out.items()})
                return merged
            return out
        if isinstance(node, list):
            return [resolve(n) for n in node]
        return node

    schema: dict[str, Any] = resolve(raw)
    return schema
