"""Read-only review of a behaviour contract and the impact of changing it."""

from __future__ import annotations

import argparse
import json
from copy import deepcopy
from pathlib import Path

from spec_lifecycle import digest
from spec_model import SpecError, _as_list, load_spec, validate


def approval_key(data: dict) -> str:
    # Test links and progress change during TDD, not during requirements review.
    contract = {k: v for k, v in data.items() if k not in ('approval', 'status', 'version', 'title', 'refs')}
    contract['behaviours'] = [
        {k: v for k, v in b.items() if k not in ('status', 'tests', 'refs', 'title')}
        for b in _as_list(data.get('behaviours')) if isinstance(b, dict)
    ]
    return 'sha256-' + digest(contract)


def approval_state(data: dict) -> str:
    if data.get('status') not in ('approved', 'implemented'):
        return 'pending'
    if not data.get('approval') or data['approval'] == 'pending':
        return 'unrecorded'
    return 'current' if data['approval'] == approval_key(data) else 'stale'


def index(rows) -> dict:
    return {str(row['id']): row for row in _as_list(rows) if isinstance(row, dict) and row.get('id')}


def fields(old, new):
    return {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}


def impact(old: dict, new: dict) -> dict:
    before, after = (index(data.get('behaviours')) for data in (old, new))
    changes = {}
    kinds = {'title': 'editorial', 'refs': 'reference', 'tests': 'reference', 'scenarios': 'scenario',
             'after': 'structural', 'transition': 'structural', 'status': 'progress'}
    for bid in sorted(before.keys() | after.keys()):
        if bid not in before or bid not in after:
            changes[bid] = ['added' if bid in after else 'removed']
        else:
            changed = fields(before[bid], after[bid])
            if changed:
                changes[bid] = sorted({kinds.get(key, 'behaviour') for key in changed})

    shared = fields(old, new) - {'behaviours', 'status', 'version', 'approval'}
    if before.keys() == after.keys() and list(before) != list(after):
        shared.add('behaviour order')
    affected = set(changes)
    if shared - {'title', 'refs', 'behaviour order'}:
        affected.update(before.keys() | after.keys())
    rows = list(before.items()) + list(after.items())
    while True:
        following = {bid for bid, row in rows if affected.intersection(_as_list(row.get('after')))} - affected
        if not following:
            break
        affected.update(following)
    tests, refs = set(), set()
    for bid, row in rows:
        if bid in affected:
            tests.update(str(t) for t in _as_list(row.get('tests')))
            for ref in _as_list(row.get('refs')):
                if isinstance(ref, dict) and ref.get('path'):
                    refs.add(str(ref['path']) + (f"::{ref['symbol']}" if ref.get('symbol') else ''))
    return {'changes': changes, 'shared': sorted(shared), 'dependents': sorted(affected - changes.keys()),
            'tests': sorted(tests), 'refs': sorted(refs), 'requires_review': approval_key(old) != approval_key(new)}


def merge_rows(original, incoming, errors):
    merged = index(original)
    seen = set()
    for row in _as_list(incoming):
        if not isinstance(row, dict) or not row.get('id'):
            errors.append('each delta entry needs an id')
            continue
        key = str(row['id'])
        if key in seen:
            errors.append(f'duplicate delta id: {key}')
        seen.add(key)
        merged[key] = row
    return list(merged.values())


def fold_preview(base, delta, errors):
    old, patch = base.data, delta.data
    if old.get('delta_of') or old.get('spec') != patch.get('delta_of') or old.get('spec') != patch.get('spec'):
        errors.append('delta capability does not match the main spec')
    if patch.get('base_fingerprint') != 'sha256-' + digest(old):
        errors.append('missing or stale base_fingerprint — compare the current base before proceeding')
    if not isinstance(patch.get('version'), int) or patch['version'] <= old['version']:
        errors.append('delta version must be newer than the base')
    protected = {str(bid) for bid in _as_list(patch.get('must_not_change'))}
    existing = index(old.get('behaviours'))
    touched = index(patch.get('behaviours'))
    for bid in sorted(protected):
        if bid not in existing or bid in touched:
            errors.append(f'must_not_change conflict: {bid}')

    candidate = deepcopy(old)
    candidate.update(version=patch.get('version'), status='proposed', approval='pending')
    candidate['behaviours'] = merge_rows(old.get('behaviours'), patch.get('behaviours'), errors)
    if len(candidate['behaviours']) > 15:
        errors.append('fold exceeds 15 behaviours — split the capability')
    for section, groups in [('machine', ('states', 'transitions')), ('flow', ('steps',))]:
        if section not in patch:
            continue
        graph = candidate.setdefault(section, deepcopy(patch[section]))
        original = old.get(section, {})
        for group in groups:
            graph[group] = merge_rows(original.get(group), patch[section].get(group), errors)
        edges = index(original.get(groups[-1]))
        updated = index(graph[groups[-1]])
        for bid in protected & existing.keys():
            edge = existing[bid].get('transition')
            if edges.get(edge) != updated.get(edge):
                errors.append(f'must_not_change conflict: {bid} uses {edge}')
    for key in ('context', 'conventions', 'invariants'):
        if key in patch and patch[key] != old.get(key):
            errors.append(f'{key} differs — reconcile shared requirements explicitly before folding')
    errors.extend(e['message'] for e in validate(candidate, base.root).errors)
    return candidate


def delta_preview(spec, errors):
    path = spec.path.with_name('spec.yaml')
    if not spec.path.stem.startswith('delta-') or not path.is_file():
        errors.append('use delta-<change>.yaml next to the spec.yaml base')
        return None, None
    base = load_spec(path)
    problems = validate(base.data, base.root).errors
    if base.data.get('kind', 'behaviour') != 'behaviour':
        errors.append('delta requires a behaviour spec as base')
        return base, None
    if problems:
        errors.extend('base: ' + e['message'] for e in problems)
        return base, None
    return base, fold_preview(base, spec, errors)


def approval_problem(spec) -> str:
    state = approval_state(spec.data)
    if state != 'current':
        return f'approval {state} — run specg review and obtain explicit approval'
    if spec.data.get('delta_of'):
        errors = [e['message'] for e in validate(spec.data, spec.root).errors]
        if not errors:
            delta_preview(spec, errors)
        if errors:
            return '; '.join(errors)
    return ''


def approval_summary(spec) -> dict:
    state = approval_state(spec.data)
    if state == 'current' and spec.data.get('delta_of'):
        problem = approval_problem(spec)
        if problem:
            return {'approval': 'blocked', 'approval_problem': problem}
    return {'approval': state}


def review(path: Path, argv: list[str], latest: Path | None) -> int:
    parser = argparse.ArgumentParser(prog='specg review')
    parser.add_argument('--base', type=Path, help='compare to this spec instead of the latest snapshot')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    spec = load_spec(path)
    data = spec.data
    if data.get('kind', 'behaviour') != 'behaviour':
        raise SpecError('review requires a behaviour spec')
    report = review_report(spec, validate(data, spec.root), args.base, latest)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_review(report)
    return 0 if review_ok(report) else 1


def review_report(spec, validation, comparison=None, latest=None) -> dict:
    data = spec.data
    errors = [e['message'] for e in validation.errors]
    report = {'approval': approval_state(data), 'fingerprint': approval_key(data), 'errors': errors}
    if not errors:
        report['pending_on_approval'] = [b['id'] for b in data['behaviours'] if b.get('status') == 'proposed']
    if data.get('delta_of'):
        if comparison:
            raise SpecError('delta review uses the sibling spec.yaml, not --base')
        if not errors:
            base, candidate = delta_preview(spec, errors)
            if errors and report['approval'] == 'current':
                report['approval'] = 'blocked'
            if base:
                report['base_fingerprint'] = 'sha256-' + digest(base.data)
            if candidate:
                report['fold'] = {'behaviours': len(candidate['behaviours']), 'candidate': candidate}
                report['impact'] = impact(base.data, candidate)
    elif not errors and (comparison or latest):
        path = comparison or latest
        base = spec if path.resolve() == spec.path else load_spec(path)
        if base.data.get('spec') != data.get('spec'):
            errors.append('comparison base belongs to another capability')
        else:
            report['impact'] = impact(base.data, data)
    return report


def review_ok(report):
    return not report['errors'] and report['approval'] != 'stale'


def print_review(report, *, preview=False, show_errors=True):
    print(f"approval {report['approval']} · review fingerprint: {report['fingerprint']}")
    if report.get('pending_on_approval'):
        print('  on human approval, set status to pending:', ', '.join(report['pending_on_approval']))
    if 'base_fingerprint' in report:
        print('base_fingerprint:', report['base_fingerprint'])
    if 'fold' in report:
        note = 'no YAML changed' if preview else 'no files changed'
        print(f"fold preview: {report['fold']['behaviours']} behaviours ({note})")
    if 'impact' in report:
        details = report['impact']
        for bid, kinds in details['changes'].items():
            print(f"  {bid}: {', '.join(kinds)}")
        for key in ('shared', 'dependents', 'tests', 'refs'):
            if details[key]:
                print(f"  {key}: {', '.join(details[key])}")
        print('  contract changed:', 'yes' if details['requires_review'] else 'no')
    if show_errors:
        for error in report['errors']:
            print('! ' + error)
