"""Shared freshness rules for behaviour evidence and implementation plans."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def artifact(path: Path, name: str) -> Path:
    if path.stem.startswith('delta-'):
        name = path.stem + ('.html' if name == 'graph.html' else '.' + name)
    return path.with_name(name)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def behaviour_key(data: dict, behaviour: dict, *, planning=False) -> str:
    # A version bump alone does not change what an individual test proved.
    shared = {k: v for k, v in data.items() if k not in ("behaviours", "version", "status", "title", "approval")}
    mutable = ("status", "tests") if planning else ()
    own = {k: v for k, v in behaviour.items() if k not in mutable}
    return digest([shared, own])


def plan_key(data: dict) -> str:
    keys = [behaviour_key(data, b, planning=True) for b in data.get("behaviours") or [] if isinstance(b, dict)]
    approved = data.get("status") in ("approved", "implemented")
    return digest([data.get("spec"), data.get("version"), approved, keys])


def stale_plan(data: dict, plan: dict) -> bool:
    return (plan.get("spec") != data.get("spec") or plan.get("version") != data.get("version")
            or plan.get("fingerprint") != plan_key(data))


def read_results(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        results = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(results, dict):
            return results
    except (OSError, ValueError):
        pass
    return {"stale": True}


def current_results(data: dict, results: dict | None) -> dict:
    if not results:
        return {}
    if not isinstance(results, dict) or results.get("spec") != data.get("spec"):
        return {"stale": True}
    if not results.get("generated"):
        return {"stale": True, "run_id": results.get("run_id")}
    table = results.get("behaviours")
    if not isinstance(table, dict):
        return {"stale": True}
    current = {}
    stale = results.get("version") != data.get("version")
    for beh in data.get("behaviours") or []:
        if not isinstance(beh, dict):
            continue
        bid = str(beh.get("id"))
        row = table.get(bid)
        if isinstance(row, dict) and row.get("fingerprint") == behaviour_key(data, beh):
            current[bid] = row
        else:
            stale = True
    return {**results, "behaviours": current, "stale": stale or len(current) != len(table),
            "generated": results["generated"] if current else None}


def evidence_summary(results: dict) -> dict:
    rows = results.get('behaviours', {}).values()
    counts = {key: sum(row.get('status') == key for row in rows)
              for key in ('pass', 'fail', 'missing', 'untested')}
    return {**counts, 'generated': results.get('generated'), 'stale': bool(results.get('stale')),
            'suite_exit': results.get('exit_code'), 'failed_tests': (results.get('totals') or {}).get('failed')}


def reconcile(data: dict, steps: list[dict], results: dict) -> None:
    """Reopen invalid completions and their dependents in the caller's working copy."""
    by_id = {str(b.get("id")): b for b in data.get("behaviours") or [] if isinstance(b, dict)}
    for step in steps:
        if step.get("status") != "done":
            continue
        bid = step.get("behaviour")
        row = results.get("behaviours", {}).get(bid, {})
        if (step.get("force_reason") and step.get("exception_run") == results.get("run_id")
                and bid in by_id and step.get("exception_key") == behaviour_key(data, by_id[bid])):
            continue
        if row.get("status") != "pass" or by_id.get(bid, {}).get("status") != "implemented":
            step["status"] = "todo"
            step["reopened"] = "regression" if row.get("status") == "fail" else "missing or stale evidence"

    while True:
        done = {s["id"] for s in steps if s.get("status") == "done"}
        invalid = [s for s in steps if s.get("status") == "done" and not done.issuperset(s.get("depends_on", []))]
        if not invalid:
            break
        for step in invalid:
            step.update(status="todo", reopened="incomplete prerequisite")
