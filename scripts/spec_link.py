#!/usr/bin/env python3
"""Link collected tests to behaviours — without renaming a single test.

The repo keeps its own test names. The mapping lives in `spec.yaml` under each
behaviour's `tests:` list, and this command keeps it honest:

    python spec_link.py spec.yaml                # suggestions + unlinked tests
    python spec_link.py spec.yaml --check        # exit 1 if a declared id vanished
    python spec_link.py spec.yaml --apply        # show the links it would write
    python spec_link.py spec.yaml --apply --yes  # write them (leaves a .bak)

Collection uses `repo.commands.collect` when present, otherwise the test
command's own executable — `pytest --collect-only -q` when that is already the
pytest binary, `python -m pytest --collect-only -q` when it is an interpreter.
Override with `--collect "<command>"`.

Rank by weighted name overlap, then reference and linked-module context.
Ambiguous cutoffs and unresolved links require manual review.
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import sys
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from spec_model import SpecError, _as_list, load_spec, parse_yaml, run_command  # noqa: E402

BEH_ID = re.compile(r"^  - id: (BEH-\d{3})\s*$")
STOP = {
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with", "when", "then",
    "shall", "system", "if", "while", "where", "is", "are", "be", "it", "its", "this",
    "that", "as", "by", "not", "no", "from", "into", "after", "before", "at", "up", "out",
    "can", "cannot", "must", "may", "only", "same", "than", "each", "any", "all", "still",
    "one", "two", "more", "has", "have", "does", "do", "so", "also", "would", "should",
}
DEFAULT_THRESHOLD = 0.6


def stem(word: str) -> str:
    """Crude suffix stripping: cancellation→cancel, payment→pay, submitted→submit."""
    if word.endswith("ssion") and len(word) > 6:
        word = word[:-5] + "t"
    elif word.endswith("ation") and len(word) > 6:
        word = word[:-5]
    elif word.endswith("tion") and len(word) > 5:
        word = word[:-3]
    elif word.endswith("ment") and len(word) > 5:
        word = word[:-4]
    elif word.endswith("ing") and len(word) > 5:
        word = word[:-3]
    elif word.endswith("ed") and len(word) > 4:
        word = word[:-2]
    elif word.endswith("s") and len(word) > 3 and not word.endswith("ss"):
        word = word[:-1]
    if len(word) > 4 and word.endswith("y"):
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiou":
        word = word[:-1]
    return word


def tokens(text: str) -> set[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9]*", str(text).lower())
    return {stem(w) for w in words if w not in STOP and len(w) > 2}


def test_tokens(node_id: str) -> set[str]:
    tail = node_id.partition('[')[0].split('::')[-1]
    return tokens(tail.removeprefix('test_'))


class SuggestionIndex:
    def __init__(self, ids):
        self.words = {tid: test_tokens(tid) for tid in ids}
        self.by_token = {}
        for tid, words in self.words.items():
            for word in words:
                self.by_token.setdefault(word, []).append(tid)
        count = len(self.words)
        self.idf = {word: math.log(1 + count / (1 + len(nodes))) for word, nodes in self.by_token.items()}
        self.unseen = math.log(1 + count)

    def candidates(self, words):
        matches = set()
        for word in words:
            matches.update(self.by_token.get(word, ()))
        return matches


def _weight(toks: set[str], idf: dict[str, float], unseen: float) -> float:
    return math.fsum(idf.get(token, unseen) for token in toks)


def overlap(a: set[str], b: set[str], idf: dict[str, float], unseen: float) -> float:
    """How much of the smaller token set the two share, weighted by rarity."""
    common = a & b
    if not common or not a or not b:
        return 0.0
    denominator = min(_weight(a, idf, unseen), _weight(b, idf, unseen))
    return _weight(common, idf, unseen) / denominator if denominator else 0.0


def collect(args, spec) -> tuple[str, list[str]]:
    commands = (spec.data.get("repo") or {}).get("commands") or {}
    cmd = args.collect or commands.get("collect")
    if not cmd:
        test_cmd = str(commands.get("test") or "")
        exe = test_cmd.strip().split()[0] if test_cmd.strip() else "python"
        if "pytest" in test_cmd or not test_cmd:
            # `.venv/bin/pytest` is already pytest; `python -m pytest` is the
            # interpreter form. Appending `-m pytest` to the binary itself
            # collects nothing.
            flag = "--collect-only -q" if Path(exe).name.startswith("pytest") else "-m pytest --collect-only -q"
            cmd = f"{exe} {flag}"
        else:
            raise SpecError(
                "cannot infer how to collect tests: set repo.commands.collect or pass --collect",
                path=str(spec.path),
            )
    code, out = run_command(cmd, spec.root, timeout=600)
    if code:
        raise SpecError(f'collection failed (exit {code}): {cmd}\n{out[-1000:]}')
    ids = [
        line.strip()
        for line in out.splitlines()
        if "::" in line and not line.strip().startswith(("=", "E ", "ERROR", "warning"))
    ]
    return cmd, list(dict.fromkeys(ids))


def declared_links(spec) -> dict[str, list[str]]:
    out = {}
    for beh in spec.data.get("behaviours") or []:
        if isinstance(beh, dict) and beh.get("id"):
            out[str(beh["id"])] = [str(t) for t in _as_list(beh.get("tests"))]
    return out


def identity(node: str) -> str:
    base, bracket, params = node.partition('[')
    return base.split('::')[-1] + bracket + params


class Collection:
    def __init__(self, ids):
        self.known = dict.fromkeys(ids)

    @cached_property
    def by_name(self):
        by_name = {}
        for node in sorted(self.known):
            by_name.setdefault(identity(node), []).append(node)
        return by_name

    @cached_property
    def suggestions(self):
        return SuggestionIndex(self.known)

    def resolve(self, link):
        if link in self.known:
            return link
        if '::' not in link.partition('[')[0]:
            candidates = self.by_name.get(link, [])
            if len(candidates) == 1:
                return candidates[0]
        return None


def suggestions_for(spec, ids: list[str] | Collection, threshold: float, include_linked: bool, top: int):
    collection = ids if isinstance(ids, Collection) else Collection(ids)
    rows = {}
    for beh in spec.data.get("behaviours") or []:
        if not isinstance(beh, dict) or not beh.get("id"):
            continue
        bid = str(beh["id"])
        declared = [str(t) for t in _as_list(beh.get("tests"))]
        resolved = {t: collection.resolve(t) for t in declared}
        valid = [t for t in declared if resolved[t]]
        stale = [t for t in declared if not resolved[t]]
        if valid and not include_linked and not stale:
            continue
        linked = {resolved[t] for t in valid}
        modules = {node.partition('::')[0] for node in linked}
        refs = [r for r in _as_list(beh.get('refs')) if isinstance(r, dict)]
        ref_paths = {str(r['path']) for r in refs if r.get('path')}
        ref_modules = {Path(path).stem.removeprefix('test_') for path in ref_paths}
        ref_symbols = {str(r['symbol']).split('.')[-1] for r in refs if r.get('symbol')}
        beh_tokens = tokens(str(beh.get("title") or "")) | tokens(str(beh.get("rule") or ""))
        scored, reasons = [], {}
        index = collection.suggestions
        for tid in index.candidates(beh_tokens):
            if tid in linked:
                continue
            words = index.words[tid]
            score = overlap(beh_tokens, words, index.idf, index.unseen)
            if score < threshold:
                continue
            path = tid.partition('::')[0]
            hints = []
            if path in ref_paths:
                hints.append('ref path')
            if ref_modules and Path(path).stem.removeprefix('test_') in ref_modules:
                hints.append('ref module')
            if ref_symbols and identity(tid).partition('[')[0] in ref_symbols:
                hints.append('ref symbol')
            if path in modules:
                hints.append('linked module')
            reasons[tid] = ['tokens: ' + ', '.join(sorted(words & beh_tokens)), *hints]
            scored.append((round(score, 4), len(hints), tid))
        scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
        tied = len(scored) > top and scored[top - 1][:2] == scored[top][:2]
        limit = top
        while tied and limit < len(scored) and scored[limit][:2] == scored[top - 1][:2]:
            limit += 1
        picks = [(round(score, 2), tid) for score, _, tid in scored[:limit]]
        if picks or valid or stale:
            rows[bid] = {
                "title": beh.get("title") or "",
                "valid": valid,
                'stale': stale,
                'ambiguous': tied,
                'reasons': {tid: reasons[tid] for _, tid in picks},
                'suggestions': picks,
            }
    return rows


def check(spec, ids: list[str] | Collection) -> tuple[list[dict], list[dict]]:
    collection = ids if isinstance(ids, Collection) else Collection(ids)
    stale, moved = [], []
    for bid, links in declared_links(spec).items():
        for link in links:
            if collection.resolve(link):
                continue
            candidates = collection.by_name.get(identity(link), [])
            other = candidates[0] if len(candidates) == 1 else None
            (moved if other else stale).append({'behaviour': bid, 'declared': link, 'found': other,
                                               'candidates': candidates})
    return stale, moved


def render_block(links: list[str]) -> list[str]:
    return ["    tests:"] + [f"      - {json.dumps(t, ensure_ascii=False)}" for t in links]


def apply_links(text: str, links: dict[str, list[str]]) -> str:
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if BEH_ID.match(line)]
    for start in reversed(starts):
        bid = BEH_ID.match(lines[start]).group(1)
        if bid not in links:
            continue
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if BEH_ID.match(lines[j]) or re.match(r"^[A-Za-z_][A-Za-z0-9_-]*:", lines[j]):
                end = j
                break
        block = render_block(links[bid])
        existing = next((j for j in range(start, end) if re.match(r"^    tests:", lines[j])), None)
        if existing is not None:
            stop = existing + 1
            while stop < end and re.match(r"^      - ", lines[stop]):
                stop += 1
            lines[existing:stop] = block
        else:
            insert_at = end
            while insert_at - 1 > start and lines[insert_at - 1].strip() == "":
                insert_at -= 1
            lines[insert_at:insert_at] = block
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec")
    parser.add_argument("--repo")
    parser.add_argument("--collect", help="command that prints one test id per line")
    parser.add_argument("--apply", action="store_true", help="write suggested links into the spec")
    parser.add_argument("--yes", action="store_true", help="confirm writing (without it --apply prints a diff)")
    parser.add_argument("--check", action="store_true", help="fail if declared test ids no longer exist")
    parser.add_argument("--all", action="store_true", help="also suggest for behaviours that already have valid links")
    parser.add_argument("--top", type=int, default=1, help="suggestions written per behaviour (default 1)")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.json and args.apply:
        parser.error('--json is for inspecting links; use --apply separately to preview or write a diff')
    if args.top < 1 or not 0 <= args.threshold <= 1:
        parser.error('--top must be positive and --threshold must be between 0 and 1')

    try:
        spec = load_spec(args.spec, args.repo)
    except SpecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2

    if str(spec.data.get("kind") or "behaviour") != "behaviour":
        print("✗ refactor plans link invariants, not tests; run spec_checks.py instead", file=sys.stderr)
        return 2

    try:
        cmd, ids = collect(args, spec)
    except SpecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 2
    if not ids:
        print(f"✗ no test ids collected with: {cmd}", file=sys.stderr)
        print('  pass --collect "pytest --collect-only -q" (or the repo equivalent)', file=sys.stderr)
        return 2

    collection = Collection(ids)
    stale, moved = check(spec, collection)
    linked_all = {collection.resolve(link) for links in declared_links(spec).values() for link in links}
    unlinked = [tid for tid in ids if tid not in linked_all]
    groups = {}
    for tid in unlinked:
        groups.setdefault(tid.partition('::')[0], []).append(tid)
    rows = suggestions_for(spec, collection, args.threshold, args.all, args.top)
    link_style = str(spec.data.get("link_style") or "explicit")

    if args.json:
        print(json.dumps({
            "collected": len(ids),
            "link_style": link_style,
            "suggestions": rows,
            "stale": stale,
            "moved": moved,
            "unlinked": unlinked,
            "unlinked_by_module": groups,
        }, indent=2))
    else:
        print(f"{spec.data.get('spec', '?')} · link_style: {link_style} · {len(ids)} tests collected")
        for bid, row in rows.items():
            print(f"\n{bid}  {row['title']}")
            for link in row["valid"]:
                print(f"  keep  {link}")
            for s, tid in row["suggestions"]:
                print(f"  {s:.2f}  {tid}  ({'; '.join(row['reasons'][tid])})")
            if row['ambiguous'] or row['stale']:
                print('  manual review required — tied suggestions or unresolved links; --apply skips this behaviour')
        if moved:
            print("\nmoved (same test name, new path):")
            for item in moved:
                print(f"  {item['behaviour']}  {item['declared']} → {item['found']}")
        if stale:
            print("\ndeclared but not collected:")
            for item in stale:
                print(f"  {item['behaviour']}  {item['declared']}")
                if item['candidates']:
                    print('    ambiguous: ' + ', '.join(item['candidates']))
        if unlinked:
            print(f"\nunlinked tests ({len(unlinked)}):")
            remaining = 12
            for module, nodes in groups.items():
                if not remaining:
                    break
                print(f'  {module} ({len(nodes)})')
                for tid in nodes[:remaining]:
                    print('    ' + tid.partition('::')[2])
                remaining -= min(remaining, len(nodes))
            if len(unlinked) > 12:
                print(f"  … {len(unlinked) - 12} more")

    if args.check:
        return 1 if stale or moved else 0

    if args.apply:
        links: dict[str, list[str]] = {}
        for bid, row in rows.items():
            if row['ambiguous'] or row['stale'] or not row['suggestions']:
                continue
            merged = list(row["valid"])
            for _score, tid in row["suggestions"]:
                if tid not in merged:
                    merged.append(tid)
            if merged:
                links[bid] = merged
        if not links:
            print("\nnothing to apply")
            return 0
        text = spec.path.read_text(encoding="utf-8")
        updated = apply_links(text, links)
        expected = {**spec.data, 'behaviours': [
            {**row, 'tests': links[row['id']]} if isinstance(row, dict) and row.get('id') in links else row
            for row in spec.data['behaviours']
        ]}
        try:
            if parse_yaml(updated) != expected:
                raise SpecError('cannot safely update only the requested test links; edit them manually')
        except SpecError as exc:
            print(f'✗ {exc}', file=sys.stderr)
            return 2
        diff = list(
            difflib.unified_diff(
                text.splitlines(), updated.splitlines(),
                fromfile=str(spec.path), tofile=str(spec.path) + " (linked)", lineterm="", n=2,
            )
        )
        if not diff:
            print("\nno change")
            return 0
        print()
        print("\n".join(diff))
        if not args.yes:
            print("\n(dry run: re-run with --yes to write)")
            return 0
        backup = spec.path.with_suffix(spec.path.suffix + ".bak")
        backup.write_text(text, encoding="utf-8")
        spec.path.write_text(updated, encoding="utf-8")
        stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        print(f"\n✓ wrote {spec.path} ({stamp}); backup at {backup.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
