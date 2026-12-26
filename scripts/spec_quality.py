"""Advisory coverage and consistency checks, independent of test execution."""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal


LIMIT = re.compile(
    r'\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\s*(?:=|:|<=|≤)\s*'
    r'(\d+(?:\.\d+)?)\s*(MB|GB|KB|MiB|KiB|bytes?|ms|s|seconds?|characters?|items?)?'
    r'(?=\s*(?:[.;,)](?!\d)|$|and\b))'
)
ONCE = re.compile(r'\b(?:exactly once|only once|once only)\b', re.I)
PERSISTENT = re.compile(r'\b(?:remains? visible|stays? visible|on every (?:render|refresh|visit))\b', re.I)
REJECT = re.compile(r'\breject(?:s|ed|ion)?\b', re.I)


def values(value):
    return value if isinstance(value, list) else ([] if value is None else [value])


def components(nodes, edges):
    """Weak components preserve branches and cycles without inferring an entry point."""
    graph = {str(node): set() for node in nodes}
    for start, end in edges:
        if start in graph and end in graph:
            graph[start].add(end)
            graph[end].add(start)
    groups, seen = [], set()
    for start in graph:
        if start in seen:
            continue
        group, pending = set(), [start]
        while pending:
            node = pending.pop()
            if node not in group:
                group.add(node)
                pending.extend(graph[node] - group)
        seen.update(group)
        groups.append(sorted(group))
    return groups


def coverage(owners):
    uncovered = sorted(key for key, links in owners.items() if not links)
    return {'covered': len(owners) - len(uncovered), 'total': len(owners), 'uncovered': uncovered}


def review_quality(data, report, states, transitions, attached, flow, flow_attached):
    rows = {str(b['id']): b for b in values(data.get('behaviours')) if isinstance(b, dict) and b.get('id')}
    links = {bid: values(b.get('tests')) for bid, b in rows.items()}
    stats = {'behaviours': coverage(links), 'transitions': coverage(attached), 'steps': coverage(flow_attached)}
    if states:
        edges = [(str(src), str(t.get('to'))) for t in transitions.values() for src in values(t.get('from'))]
        stats['terminal_states'] = sorted(set(states) - {src for src, _ in edges})
        stats['machine_components'] = components(states, edges)
    if flow_attached:
        edges = [(str(s['id']), str(dst)) for s in values(flow.get('steps')) if isinstance(s, dict) and s.get('id')
                 for dst in values(s.get('next'))]
        stats['flow_exits'] = sorted(set(flow_attached) - {src for src, _ in edges})
        stats['flow_components'] = components(flow_attached, edges)
    if len(rows) > 15:
        edges = [(bid, str(dep)) for bid, b in rows.items() for dep in values(b.get('after'))]
        for owners in [*attached.values(), *flow_attached.values()]:
            edges.extend((owners[0], other) for other in owners[1:])
        groups = components(rows, edges)
        if len(groups) > 1:
            stats['split_candidates'] = groups

    limits = defaultdict(lambda: defaultdict(set))
    owners = defaultdict(set)

    def record_limits(owner, text):
        for name, number, unit in LIMIT.findall(text):
            limits[name, unit][Decimal(number)].add(owner)

    for item in values(data.get('conventions')):
        if isinstance(item, dict):
            record_limits(str(item.get('id')), str(item.get('rule', '')))
    for bid, row in rows.items():
        rule = str(row.get('rule', ''))
        record_limits(bid, rule)
        outcomes = []
        for scenario in values(row.get('scenarios')):
            if not isinstance(scenario, dict):
                continue
            sid = str(scenario.get('id'))
            for outcome in values(scenario.get('then')):
                text = str(outcome)
                outcomes.append(text)
                record_limits(sid, text)
                if (PERSISTENT.search(rule) and ONCE.search(text)) or (ONCE.search(rule) and PERSISTENT.search(text)):
                    report.add_warning(f'{bid} / {sid}: check timing — persistent vs once-only output', f'behaviours.{bid}')
        if re.search(r'\b(?:accepted or rejected|accept or reject)\b', rule, re.I) and not any(REJECT.search(t) for t in outcomes):
            report.add_warning(f'{bid}: rule mentions rejection but no outcome explicitly covers it', f'behaviours.{bid}')
        for ref in values(row.get('refs')):
            if isinstance(ref, dict) and 'line' in ref and not ref.get('symbol'):
                report.add_warning(f"{bid}: prefer a stable symbol to a line in {ref.get('path')}", f'behaviours.{bid}.refs')
        for link in links[bid]:
            owners[str(link)].add(bid)
    for link, bids in owners.items():
        if len(bids) >= 3:
            report.add_warning(f"{link} is shared by {', '.join(sorted(bids))}; check each assertion", 'behaviours')
    for (name, unit), numbers in limits.items():
        if len(numbers) > 1:
            detail = ', '.join(f"{n} {unit} ({', '.join(sorted(ids))})" for n, ids in numbers.items())
            report.add_warning(f'{name}: check conflicting limits: {detail}', 'behaviours')
    return stats
