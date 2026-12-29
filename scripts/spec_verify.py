#!/usr/bin/env python3
"""Run the repository's tests and map pass/fail back onto spec behaviours.

Usage:
    python spec_verify.py .specs/order-lifecycle/spec.yaml
    python spec_verify.py spec.yaml --no-run --junit reports/junit.xml
    python spec_verify.py spec.yaml --render          # verify, then redraw the graph

Every declared link must run and pass. Qualified ids match the full JUnit
identity; a bare name must be unique. Name tokens require link_style: name.

Writes `<spec dir>/results.json` and, with --render, refreshes `graph.html`.
Exit codes: 0 suite and behaviours passed, 1 failure or incomplete evidence,
2 invalid spec, runner setup error or unreadable JUnit report.

results.json — written here, read by spec_render.py --results:

    {
      "spec": "order-lifecycle", "version": 3, "run_id": "...",
      "generated": "2026-11-22T22:18:43-03:00",
      "command": "pytest -q --junitxml=reports/junit.xml",
      "exit_code": 0,
      "totals": {"tests": 14, "passed": 14, "failed": 0, "skipped": 0},
      "behaviours": {
        "BEH-<nnn>": {"status": "pass", "fingerprint": "...",
                    "tests": [{"name": "tests/test_order.py::test_...", "ok": true}]}
      },
      "unmapped": ["tests/test_misc.py::test_smoke"]
    }

Each row has status pass, fail, missing (including skipped) or untested
(no links or matching tokens), plus missing and skipped test id lists.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spec_lifecycle import artifact, behaviour_key, read_results  # noqa: E402
from spec_model import SpecError, SpecSession, _as_list, run_command  # noqa: E402

BEH_IN_NAME = re.compile(r"BEH[-_]?(\d{3})(?!\d)")


class _JUnitTarget:
    def __init__(self):
        self.cases = []
        self.stack = []

    def start(self, tag, attrs):
        parent = self.stack[-1] if self.stack else None
        case = None
        if tag == 'testcase':
            case = {'classname': attrs.get('classname', ''), 'name': attrs.get('name', ''),
                    'ok': True, 'skipped': False, 'time': float(attrs.get('time') or 0), 'message': ''}
            self.cases.append(case)
        elif parent is not None:
            if tag in ('failure', 'error'):
                parent.setdefault(tag, attrs.get('message', ''))
            elif tag == 'skipped':
                parent['skipped'] = True
        self.stack.append(case)

    def end(self, tag):
        case = self.stack.pop()
        if case is not None:
            error = case.pop('error', None)
            message = case.pop('failure', error)
            if message is not None:
                case['message'] = message
                case['skipped'] = False
            case['ok'] = message is None and not case['skipped']

    def close(self):
        return self.cases


def junit_tests(path: Path) -> list[dict]:
    parser = ET.XMLParser(target=_JUnitTarget())
    with path.open('rb') as stream:
        while chunk := stream.read(65536):
            parser.feed(chunk)
    return parser.close()


def full_id(case: dict) -> str:
    """Best-effort pytest node id from a JUnit classname."""
    classname = case["classname"]
    name = case["name"]
    if not classname:
        return name
    return classname.replace('.', '/') + '.py::' + name


def junit_identity(node: str) -> tuple[str, str]:
    """JUnit folds the pytest module and class path into one dotted classname."""
    base, bracket, params = node.partition('[')
    path, *parents, name = base.split('::')
    module = path.removesuffix('.py').replace('/', '.')
    return '.'.join([module, *parents]), name + bracket + params


def evidence_rows(behaviours: list[dict], cases: list[dict], allow_name_tokens: bool):
    owners = {}
    matches = {beh['id']: [] for beh in behaviours}
    for beh in behaviours:
        for link in _as_list(beh.get('tests')):
            link = str(link)
            key = junit_identity(link) if '::' in link.partition('[')[0] else link
            owners.setdefault(key, set()).add(beh['id'])

    for case in cases:
        name = case['name']
        targets = owners.get((case['classname'], name))
        bare = owners.get(name)
        if bare:
            targets = bare.union(targets or ())
        if allow_name_tokens:
            token = BEH_IN_NAME.search(name)
            if token:
                bid = f'BEH-{token.group(1)}'
                if bid in matches and (not targets or bid not in targets):
                    matches[bid].append(case)
        for bid in targets or ():
            matches[bid].append(case)

    for beh in behaviours:
        yield evidence(beh, matches.pop(beh['id']), allow_name_tokens)


def evidence(behaviour: dict, cases: list[dict], allow_name_tokens: bool) -> dict:
    declared = {str(t) for t in _as_list(behaviour.get('tests'))}
    qualified = {junit_identity(t): t for t in declared if '::' in t.partition('[')[0]}
    bare = declared - set(qualified.values())
    owners = {name: set() for name in bare}
    for case in cases:
        if case['name'] in bare:
            owners[case['name']].add(case['classname'])

    missing = declared.copy()
    hits = []
    for case in cases:
        name = case['name']
        node = qualified.get((case['classname'], name))
        unique = name in owners and len(owners[name]) == 1
        token = BEH_IN_NAME.search(name) if allow_name_tokens else None
        if not (node or unique or (token and f'BEH-{token.group(1)}' == behaviour['id'])):
            continue
        if node:
            missing.discard(node)
        if unique:
            missing.discard(name)
        hits.append({'name': node or full_id(case), 'links': [t for t in (node, name if unique else None) if t],
                     'ok': case['ok'],
                     'skipped': case['skipped'], 'time': case['time']})
        case['mapped'] = True

    skipped = sorted({h['name'] for h in hits if h['skipped']})
    if any(not h['ok'] and not h['skipped'] for h in hits):
        status = 'fail'
    elif missing or skipped:
        status = 'missing'
    else:
        status = 'pass' if hits else 'untested'
    return {'status': status, 'tests': hits, 'missing': sorted(missing), 'skipped': skipped}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec")
    parser.add_argument("--repo")
    parser.add_argument("--junit", help="JUnit XML path (default: repo.commands.junit or reports/junit.xml)")
    parser.add_argument("--no-run", action="store_true", help="do not execute tests; only parse existing JUnit XML")
    parser.add_argument("--out", help="results.json path (default: <spec dir>/results.json)")
    rendering = parser.add_mutually_exclusive_group()
    rendering.add_argument('--render', action='store_true', help='re-render graph.html with the results')
    rendering.add_argument('--no-render', action='store_true', help='write evidence without redrawing the graph')
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    out = Path(args.out) if args.out else artifact(Path(args.spec).resolve(), 'results.json')
    previous = read_results(out)
    if previous.get("generated") and "behaviours" in previous:
        marker = {"stale": True, "spec": previous.get("spec"), "run_id": uuid4().hex}
        out.write_text(json.dumps(marker), encoding="utf-8")
    session = SpecSession() if args.no_run and args.render else None
    code = verify(args, out, session)
    if args.render and (code != 2 or previous.get("generated")):
        from spec_render import main as render_main

        sys.argv = ["spec_render.py", args.spec, "--results", str(out), "--quiet"]
        if args.repo:
            sys.argv.extend(["--repo", args.repo])
        if render_main(session=session) == 0 and not args.json:
            print(f"  graph   → {artifact(Path(args.spec).resolve(), 'graph.html')}")
    return code


def verify(args, out: Path, session: SpecSession | None = None) -> int:
    session = session or SpecSession()
    try:
        spec = session.load(args.spec, args.repo)
    except SpecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2

    if str(spec.data.get("kind") or "behaviour") != "behaviour":
        print("✗ this is a refactor plan; run spec_checks.py, not spec_verify.py", file=sys.stderr)
        return 2

    report = session.validate()
    if report.errors:
        print(f"✗ {len(report.errors)} lint error(s) in the spec; run specg lint", file=sys.stderr)
        return 2
    commands = ((spec.data.get("repo") or {}).get("commands") or {})
    test_cmd = commands.get("test")
    junit_rel = args.junit or commands.get("junit") or "reports/junit.xml"
    junit_path = (spec.root / junit_rel).resolve()

    exit_code, output = 0, ""
    if not args.no_run:
        if not test_cmd:
            print("✗ repo.commands.test is missing in the spec; add it or pass --no-run", file=sys.stderr)
            return 2
        if junit_path.exists():
            junit_path.unlink()
        print(f"$ {test_cmd}", file=sys.stderr if args.json else sys.stdout)
        exit_code, output = run_command(str(test_cmd), spec.root)
        if exit_code not in (0, 1):
            print(output[-3000:], file=sys.stderr)
            print(f"✗ the test command failed with exit code {exit_code}", file=sys.stderr)
            return 2

    if not junit_path.exists():
        print(f"✗ no JUnit report at {junit_path}", file=sys.stderr)
        print("  Add `--junitxml=<path>` (pytest) or an equivalent reporter, and set repo.commands.junit.", file=sys.stderr)
        return 2

    try:
        cases = junit_tests(junit_path)
    except (ET.ParseError, OSError, ValueError, LookupError) as exc:
        print(f"✗ invalid JUnit report at {junit_path}: {exc}", file=sys.stderr)
        return 2
    link_style = str(spec.data.get("link_style") or "explicit")
    behaviours = [b for b in (spec.data.get("behaviours") or []) if isinstance(b, dict) and b.get("id")]
    table: dict[str, dict] = {}
    rows = []
    evidence_by_behaviour = evidence_rows(behaviours, cases, allow_name_tokens=(link_style == 'name'))
    for beh, row in zip(behaviours, evidence_by_behaviour):
        row["fingerprint"] = behaviour_key(spec.data, beh)
        table[str(beh["id"])] = row
        rows.append((str(beh["id"]), beh.get("title") or "", row["status"], len(row["tests"])))

    unmapped = [full_id(c) for c in cases if not c.get('mapped')]
    totals = {
        "tests": len(cases),
        "passed": sum(1 for c in cases if c["ok"]),
        "failed": sum(1 for c in cases if not c["ok"] and not c["skipped"]),
        "skipped": sum(1 for c in cases if c["skipped"]),
    }
    results = {
        "spec": spec.data["spec"],
        "version": spec.data["version"],
        "run_id": uuid4().hex,
        "generated": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "command": test_cmd if not args.no_run else None,
        "exit_code": exit_code,
        "junit": str(junit_path),
        "totals": totals,
        "behaviours": table,
        "unmapped": unmapped,
    }

    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print()
        for bid, title, status, n in rows:
            mark = {"pass": "✓", "fail": "✗", "missing": "?", "untested": "·"}[status]
            print(f"  {mark} {bid}  {status:<8} {n} test(s)  {title}")
            for reason in ('missing', 'skipped'):
                for node in table[bid][reason]:
                    print(f"      {reason}: {node}")
        print()
        print(f"  {totals['tests']} tests · {totals['passed']} passed · {totals['failed']} failed · {totals['skipped']} skipped")
        if unmapped:
            print(f"  ! {len(unmapped)} test(s) not linked to any behaviour, e.g. {unmapped[0]}")
            print("    link them with: python spec_link.py <spec.yaml>")
        failed_behaviours = [bid for bid, _, s, _ in rows if s == "fail"]
        print(f"\n  results → {out}")
        if failed_behaviours:
            print(f"  failing behaviours: {', '.join(failed_behaviours)}")

    incomplete = any(row['status'] != 'pass' for row in table.values())
    return 1 if exit_code or totals['failed'] or incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
