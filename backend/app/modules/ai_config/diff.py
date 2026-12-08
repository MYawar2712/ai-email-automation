"""Human-readable structural diff between two AI configuration snapshots."""

from typing import Any

from pydantic import BaseModel


class Change(BaseModel):
    path: str
    kind: str  # "changed" | "added" | "removed"
    before: Any = None
    after: Any = None


def _item_key(item: Any) -> str | None:
    if isinstance(item, dict):
        for k in ("id", "key"):
            if k in item:
                return str(item[k])
    return None


def _label(item: Any) -> str:
    if isinstance(item, dict):
        for k in ("name", "text", "key"):
            if k in item:
                return str(item[k])
    return str(item)


def diff_configs(before: dict[str, Any], after: dict[str, Any], path: str = "") -> list[Change]:
    changes: list[Change] = []
    for key in sorted(set(before) | set(after)):
        p = f"{path}.{key}" if path else key
        b, a = before.get(key), after.get(key)
        if b == a:
            continue
        if isinstance(b, dict) and isinstance(a, dict):
            changes.extend(diff_configs(b, a, p))
        elif isinstance(b, list) and isinstance(a, list):
            changes.extend(_diff_lists(b, a, p))
        else:
            changes.append(Change(path=p, kind="changed", before=b, after=a))
    return changes


def _diff_lists(before: list[Any], after: list[Any], path: str) -> list[Change]:
    keyed = all(_item_key(x) for x in before + after)
    if keyed:
        bmap = {_item_key(x): x for x in before}
        amap = {_item_key(x): x for x in after}
        out: list[Change] = []
        for k, item in amap.items():
            if k not in bmap:
                out.append(Change(path=path, kind="added", after=_label(item)))
            elif bmap[k] != item:
                out.extend(diff_configs(bmap[k], item, f"{path}[{_label(item)}]"))
        for k, item in bmap.items():
            if k not in amap:
                out.append(Change(path=path, kind="removed", before=_label(item)))
        return out
    added = [x for x in after if x not in before]
    removed = [x for x in before if x not in after]
    return [Change(path=path, kind="added", after=x) for x in added] + [
        Change(path=path, kind="removed", before=x) for x in removed
    ]
