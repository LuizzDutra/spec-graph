#!/usr/bin/env python3
"""One entry point for every spec-graph script.

    specg new order-lifecycle            scaffold .specs/order-lifecycle/spec.yaml
    specg status [spec | --all] [--json] lint, behaviours, plan, history, evidence
    specg review [spec] [--base file]    approval fingerprint, impact and read-only delta preview
    specg lint [spec]                    schema, ids, wiring, file refs
    specg render [spec]                  draw graph.html (prints the file URI)
    specg view [spec] [--tab …]          the same payload as a terminal view
    specg verify [spec]                  run the repo tests, map JUnit onto behaviours, redraw
    specg link [spec] [--check|--apply --yes]     keep the test links honest
    specg test [spec] --only <BEH-NNN>   failing skeleton for one behaviour
    specg checks [spec]                  refactor checks
    specg plan [spec]                    plan.json: one ordered step per behaviour
    specg next [spec] [--brief]          steps whose dependencies are done
    specg brief [spec] <S-N>             one step as a subagent instruction block
    specg start|done|block [spec] <S-N>  move a step, `done` only with evidence
    specg archive [spec] --note "..."    dated copy under .specs/<cap>/history/
    specg list|history [spec]            every snapshot, oldest first
    specg show [spec] <id> [--meta]      one snapshot
    specg restore [spec] <id> [--preview] inspect impact first or restore with a backup
    specg diff [spec] [from] [to]        what changed between versions

`[spec]` is optional when exactly one spec lives under `.specs/`: the file is
found from the working directory, so the common case is `specg verify`.

Anything after the command is forwarded to the underlying script, flags
included (`specg verify --no-run --junit reports/junit.xml`).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import spec_archive  # noqa: E402
import spec_checks  # noqa: E402
import spec_link  # noqa: E402
import spec_lint  # noqa: E402
import spec_model  # noqa: E402
import spec_plan  # noqa: E402
import spec_render  # noqa: E402
import spec_review  # noqa: E402
import spec_tests  # noqa: E402
import spec_text  # noqa: E402
import spec_verify  # noqa: E402
from spec_lifecycle import artifact, current_results, evidence_summary, read_results, reconcile, stale_plan  # noqa: E402
from spec_model import SpecError, _as_list, git_state, load_spec, validate  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent
TEMPLATE = SCRIPTS.parent / "templates" / "spec.spec.yaml"
COMMANDS = (
    "new", "status", "review", "lint", "render", "view", "verify", "link", "test", "checks",
    "plan", "next", "brief", "start", "done", "block",
    "archive", "list", "history", "show", "restore", "diff",
)
SPEC_SUFFIXES = (".yaml", ".yml")


def spec_paths() -> list[Path]:
    root = Path.cwd()
    found: list[Path] = []
    for base in (root / ".specs",):
        if not base.is_dir():
            continue
        for pattern in ("**/spec.yaml", "**/delta-*.yaml"):
            for path in sorted(base.glob(pattern)):
                if "history" not in path.parts:
                    found.append(path)
    return sorted(found)


def discover() -> Path:
    root = Path.cwd()
    found = spec_paths()
    if len(found) == 1:
        return found[0]
    if not found:
        raise SpecError("no spec found under .specs/ — scaffold one first: specg new <capability>")
    listing = "\n".join(f"  {p.relative_to(root)}" for p in found)
    raise SpecError("several specs found; name one of them:\n" + listing)


def take_spec(rest: list[str]) -> tuple[Path, list[str]]:
    if rest and (rest[0].endswith(SPEC_SUFFIXES) or rest[0].endswith("/")):
        return Path(rest[0]).resolve(), rest[1:]
    return discover(), rest


def call(module, argv: list[str]) -> int:
    previous = sys.argv
    sys.argv = [str(SCRIPTS / (module.__name__ + ".py"))] + argv
    try:
        return int(module.main() or 0)
    finally:
        sys.argv = previous


def scaffold(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="specg new", description="scaffold .specs/<capability>/spec.yaml")
    parser.add_argument("capability", help="kebab-case id, e.g. order-lifecycle")
    parser.add_argument("--title", help="human name (default: the id, capitalised)")
    parser.add_argument("--tier", default="machine", choices=["micro", "standard", "machine", "flow"],
                        help="machine/flow keep the lifecycle block; micro/standard drop it")
    parser.add_argument("--force", action="store_true", help="overwrite an existing spec")
    args = parser.parse_args(rest)

    cap = args.capability.strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]*", cap):
        print(f"✗ {cap!r} is not a kebab-case capability id", file=sys.stderr)
        return 2
    target = Path.cwd() / ".specs" / cap / "spec.yaml"
    if target.exists() and not args.force:
        print(f"✗ {target.relative_to(Path.cwd())} already exists (--force overwrites)", file=sys.stderr)
        return 1
    text = TEMPLATE.read_text(encoding="utf-8")
    title = args.title or cap.replace("-", " ").capitalize()
    text = text.replace("spec: capability-id", f"spec: {cap}", 1)
    text = text.replace("title: Capability name", f"title: {json.dumps(title, ensure_ascii=False)}", 1)
    text = re.sub(r"^tier: machine$", f"tier: {args.tier}", text, count=1, flags=re.M)
    if args.tier in ("micro", "standard"):
        text = re.sub(r"\nmachine:\n(?:[ -].*\n|\n)*?(?=behaviours:)", "\n", text)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    rel = target.relative_to(Path.cwd())
    print(f"✓ {rel}  (tier {args.tier})")
    print("  replace every value: behaviours, scenarios, refs, repo.commands.test")
    print(f"  next:  specg lint {rel}   ·   specg render {rel}")
    return 0


def status(rest: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='specg status')
    parser.add_argument('spec', nargs='?', type=Path)
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(rest)
    if args.all and args.spec:
        parser.error('choose one spec or --all')
    paths = spec_paths() if args.all else [args.spec or discover()]
    records, code = [], 0
    for path in paths:
        try:
            record = status_record(path)
            if not record['lint']['ok']:
                code = max(code, 1)
        except (SpecError, OSError, ValueError) as exc:
            record = {'path': str(path), 'error': str(exc)}
            code = 2
        records.append(record)
    if args.json:
        print(json.dumps(records if args.all else records[0], ensure_ascii=False, indent=2))
    else:
        for record in records:
            print_status(record)
        if not records:
            print('no specs found — run specg new <capability>')
    return code


def status_record(spec_path: Path) -> dict:
    spec = load_spec(spec_path)
    report = validate(spec.data, spec.root)
    git = git_state(spec.path, spec.root)
    data = spec.data
    behaviours = [b for b in _as_list(data.get("behaviours")) if isinstance(b, dict) and b.get("id")]
    buckets = {}
    for beh in behaviours:
        buckets[beh.get("status") or "draft"] = buckets.get(beh.get("status") or "draft", 0) + 1

    rows = spec_archive.snapshots(spec.path)
    record = {key: data.get(key) for key in ('spec', 'title', 'status', 'version')}
    record.update(path=str(spec.path), git=git, lint=report.as_dict(), behaviours=buckets,
                  history={'count': len(rows), 'last': rows[-1][1] if rows else None})
    if data.get('kind') == 'refactor':
        record['checks'] = read_results(spec.path.parent / 'checks.json').get('totals')
        return record
    record.update(spec_review.approval_summary(spec))
    results = current_results(data, read_results(artifact(spec.path, 'results.json')))
    record['evidence'] = evidence_summary(results)
    plan = spec_plan.load_plan(spec.path)
    if plan.get('steps'):
        stale = stale_plan(data, plan)
        reconcile(data, plan['steps'], results)
        record['plan'] = {'stale': stale, 'steps': plan['steps'],
                          'runnable': [] if stale else [s['id'] for s in spec_plan.runnable(plan)]}
    return record


def print_status(data: dict) -> None:
    if 'error' in data:
        print(f"{data['path']}: {data['error']}")
        return
    git, report, buckets = data['git'], data['lint'], data['behaviours']
    print(f"{data.get('spec')}  v{data.get('version')}  [{data.get('status')}]  {data.get('title') or ''}")
    state = "tracked" if git.get("tracked") else ("ignored" if git.get("ignored") else "untracked")
    print(f"  spec      {data['path']}  ({state}{'' if git.get('repo') else ', not a git repo'})")
    print(f"  lint      {'PASS' if report['ok'] else 'FAIL'}  {len(report['errors'])} error(s), {len(report['warnings'])} warning(s)")
    for error in report['errors'][:5]:
        print(f"            ✗ {error['message']}")
    if 'checks' in data:
        stats = report['stats']
        print(f"  steps     {stats.get('done', 0)}/{stats.get('steps', 0)} done")
        print('  checks   ', data['checks'] or 'none — run specg checks')
    else:
        print('  behaviours ' + ' · '.join(f'{n} {k}' for k, n in sorted(buckets.items())))
        print('  approval ', data['approval'], data.get('approval_problem', ''))
    plan = data.get('plan', {})
    if plan.get('stale'):
        print('  plan      stale — run specg plan')
    elif plan.get("steps"):
        for step in plan['steps']:
            if step.get('reopened'):
                print(f"  {step['id']} reopened: {step['reopened']}")
            if step.get('force_reason'):
                print(f"  {step['id']} exception: {step['force_reason']}")
        done = sum(1 for s in plan["steps"] if s.get("status") == "done")
        ready = plan['runnable']
        print(f"  plan      {done}/{len(plan['steps'])} done"
              + (f" · runnable {', '.join(ready)}" if ready else " · nothing runnable"))

    evidence = data.get('evidence')
    if evidence:
        if evidence['stale']:
            print('  evidence  stale or incomplete — run specg verify')
        if evidence['generated']:
            counts = ' · '.join(f'{evidence[k]} {k}' for k in ('pass', 'fail', 'missing', 'untested'))
            print(f"  evidence  {evidence['generated']}  {counts}")
            if evidence['suite_exit'] or evidence['failed_tests']:
                print('  suite     failed — inspect the test report')
        elif not evidence['stale']:
            print('  evidence  none — run specg verify')
    last = data['history']['last']
    if last:
        note = f" · {last['note']}" if last.get('note') else ''
        print(f"  history   {data['history']['count']} snapshot(s), last {last.get('id', '?')}{note}")
    else:
        print("  history   none — run: specg archive --note '...'")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="specg",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("rest", nargs=argparse.REMAINDER, help="spec path (optional) and flags")
    args = parser.parse_args()
    rest = list(args.rest)

    try:
        if args.command == "new":
            return scaffold(rest)
        if args.command == "status":
            return status(rest)
        if args.command in ("archive", "list", "history", "show", "restore", "diff"):
            spec_path, rest = take_spec(rest)
            return call(spec_archive, [(args.command if args.command != "history" else "list"), str(spec_path)] + rest)
        if args.command in ("plan", "next", "brief", "start", "done", "block"):
            spec_path, rest = take_spec(rest)
            return call(spec_plan, [args.command, str(spec_path)] + rest)

        spec_path, rest = take_spec(rest)
        if args.command == 'review':
            snapshots = spec_archive.snapshots(spec_path)
            latest = snapshots[-1][0] / 'spec.yaml' if snapshots else None
            return spec_review.review(spec_path, rest, latest)
        if args.command == "lint":
            return call(spec_lint, [str(spec_path)] + rest)
        if args.command == "render":
            if '--json' in rest:
                return call(spec_render, [str(spec_path)] + rest)
            lint_rc = call(spec_lint, [str(spec_path)] + [f for f in rest if f == "--no-refs"])
            rc = call(spec_render, [str(spec_path)] + rest)
            if lint_rc:
                print("! lint is red: the graph was written with the banner and is not evidence", file=sys.stderr)
            return rc or lint_rc
        if args.command == "view":
            return call(spec_text, [str(spec_path)] + rest)
        if args.command == "verify":
            argv = [str(spec_path)] + rest
            if "--render" not in rest and "--no-render" not in rest:
                argv.append("--render")
            return call(spec_verify, argv)
        if args.command == "link":
            return call(spec_link, [str(spec_path)] + rest)
        if args.command == "checks":
            return call(spec_checks, [str(spec_path)] + rest)
        if args.command == "test":
            return call(spec_tests, [str(spec_path)] + rest)
    except SpecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2

    return 2


if __name__ == "__main__":
    if sys.platform == 'win32' and not os.environ.get('PYTHONIOENCODING'):
        for stream in (sys.stdout, sys.stderr):
            if stream and stream.encoding.lower() != 'utf-8':
                stream.reconfigure(encoding='utf-8')
    sys.exit(main())
