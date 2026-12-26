import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import spec_link
import specg
from spec_model import validate


def behaviour(n=1, **fields):
    return {'id': f'BEH-{n:03}', 'title': 'Cancel order',
            'rule': 'WHEN cancelled the order SHALL become inactive.',
            'scenarios': [{'id': f'SC-{n:03}', 'when': 'Cancel', 'then': 'Order becomes inactive'}],
            **fields}


class QualityTests(unittest.TestCase):
    def report(self, rows, **fields):
        report = validate({'spec': 'orders', 'title': 'Orders', 'version': 1, 'status': 'proposed',
                           'objective': 'Allow customers to cancel orders.', 'behaviours': rows, **fields})
        self.assertTrue(report.ok, report.errors)
        self.messages = ' '.join(w['message'] for w in report.warnings)
        return report.stats['coverage']

    def test_attachment_coverage_is_not_test_execution(self):
        machine = {'initial': 'open', 'states': [{'id': x} for x in ('open', 'paid', 'closed')],
                   'transitions': [{'id': 'T-1', 'from': 'open', 'to': 'paid', 'event': 'pay'},
                                   {'id': 'T-2', 'from': 'paid', 'to': 'closed', 'event': 'close'}]}
        stats = self.report([behaviour(transition='T-1'), behaviour(2, transition='T-1', tests=['pay'])], machine=machine)
        self.assertEqual(stats['transitions'], {'covered': 1, 'total': 2, 'uncovered': ['T-2']})
        self.assertEqual(stats['behaviours']['uncovered'], ['BEH-001'])
        self.assertEqual(stats['terminal_states'], ['closed'])
        self.assertNotIn('dead end', self.messages)

    def test_flow_cycles_and_disconnected_components(self):
        flow = {'steps': [{'id': 'S-1', 'next': ['S-2']}, {'id': 'S-2', 'next': 'S-1'}, {'id': 'S-3'}]}
        stats = self.report([behaviour(transition='S-2')], flow=flow)
        self.assertEqual(stats['steps']['uncovered'], ['S-1', 'S-3'])
        self.assertEqual(stats['flow_components'], [['S-1', 'S-2'], ['S-3']])
        self.assertEqual(stats['flow_exits'], ['S-3'])

    def test_explicit_timing_and_failure_gaps_are_advisory(self):
        row = behaviour(rule='WHILE offline the banner SHALL remain visible.')
        row['scenarios'][0]['then'] = 'Banner appears exactly once'
        self.report([row, behaviour(2, rule='WHEN submitted the order SHALL be accepted or rejected.')])
        self.assertIn('SC-001', self.messages)
        self.assertIn('timing', self.messages)
        self.assertIn('BEH-002', self.messages)
        self.assertIn('rejection', self.messages)
        row['scenarios'][0]['then'] = 'The banner remains visible'
        self.report([row, behaviour(2, rule='WHEN submitted the order SHALL be accepted or rejected.',
                                    scenarios=[{'id': 'SC-002', 'when': 'Submit', 'then': 'Rejected'}])])
        self.assertEqual(self.messages, '')

    def test_limits_require_same_explicit_name_and_unit(self):
        rules = [{'id': 'INV-1', 'rule': 'MAX_UPLOAD = 20 MB'}]
        self.report([behaviour(rule='WHEN uploading the system SHALL enforce MAX_UPLOAD = 30 MB.')], conventions=rules)
        self.assertIn('MAX_UPLOAD', self.messages)
        self.assertIn('INV-1', self.messages)
        self.report([behaviour(rule='WHEN uploading the system SHALL enforce MAX_UPLOAD = 20 MB and MAX_ITEMS = 30.')], conventions=rules)
        self.assertEqual(self.messages, '')

    def test_shared_links_and_fragile_refs(self):
        self.report([behaviour(n, tests=['test_everything'], refs=[{'path': 'orders.py', 'line': 31}]) for n in range(1, 4)])
        self.assertIn('test_everything', self.messages)
        self.assertIn('symbol', self.messages)

    def test_duplicate_or_malformed_flow_steps_report_errors(self):
        data = {'spec': 'orders', 'title': 'Orders', 'version': 1, 'status': 'proposed',
                'objective': 'Allow customers to cancel orders.', 'behaviours': [behaviour()],
                'flow': {'steps': [{'id': 'S-1'}, {'id': 'S-1'}, 'bad']}}
        messages = [error['message'] for error in validate(data).errors]
        self.assertIn('duplicate flow step id: S-1', messages)
        self.assertIn('every flow step needs an id', messages)

    def test_split_candidates_preserve_dependency_groups(self):
        rows = [behaviour(n, after=[] if n in (1, 9) else [f'BEH-{n-1:03}']) for n in range(1, 17)]
        stats = self.report(rows)
        self.assertEqual([len(group) for group in stats['split_candidates']], [8, 8])


class LinkQualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'spec.yaml'
        self.path.write_text('''spec: orders
behaviours:
  - id: BEH-001
    title: Cancel order
    tests: [old.py::test_cancel_order]
''', encoding='utf-8')

    def cli(self, ids, *args, code=0, runner=0):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['specg', 'link', str(self.path), *args]), \
                patch.object(spec_link, 'run_command', return_value=(runner, '\n'.join(ids))), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(specg.main(), code, output.getvalue())
        return output.getvalue()

    def test_moved_requires_confirmation_and_ambiguous_is_not_a_move(self):
        ids = ['a.py::test_cancel_order']
        data = json.loads(self.cli(ids, '--check', '--json', code=1))
        self.assertEqual(data['moved'][0]['found'], ids[0])
        ids.append('b.py::test_cancel_order')
        data = json.loads(self.cli(ids, '--check', '--json', code=1))
        self.assertFalse(data['moved'])
        self.assertEqual(data['stale'][0]['candidates'], ids)
        before = self.path.read_bytes()
        self.cli(ids, '--apply', '--yes')
        self.assertEqual(before, self.path.read_bytes())

    def test_tie_never_writes_and_unique_choice_requires_confirmation(self):
        self.path.write_text(self.path.read_text().replace('old.py::test_cancel_order', ''))
        before = self.path.read_bytes()
        ids = ['a.py::test_cancel_order', 'b.py::test_cancel_order']
        self.assertIn('manual review', self.cli(ids, '--apply', '--yes'))
        self.assertEqual(before, self.path.read_bytes())
        self.assertIn('dry run', self.cli(ids[:1], '--apply'))
        self.assertEqual(before, self.path.read_bytes())
        self.cli(ids[:1], '--apply', '--yes')
        self.assertIn(ids[0], self.path.read_text())
        self.assertEqual(self.path.with_suffix('.yaml.bak').read_bytes(), before)

    def test_lint_summary_matches_json(self):
        self.path.write_text('''spec: orders
title: Orders
version: 1
status: proposed
objective: Allow customers to cancel orders.
behaviours:
  - id: BEH-001
    title: Cancel order
    rule: WHEN cancelled the order SHALL become inactive.
    scenarios:
      - id: SC-001
        when: Cancel
        then: Order becomes inactive
''', encoding='utf-8')
        def lint(*args):
            output = io.StringIO()
            with patch.object(sys, 'argv', ['specg', 'lint', str(self.path), *args]), contextlib.redirect_stdout(output):
                self.assertEqual(specg.main(), 0)
            return output.getvalue()
        self.assertIn('0/1 behaviours linked to tests', lint())
        self.assertEqual(json.loads(lint('--json'))['stats']['coverage']['behaviours']['uncovered'], ['BEH-001'])

    def test_parameter_punctuation_round_trips(self):
        self.path.write_text(self.path.read_text().replace('old.py::test_cancel_order', ''))
        ids = ['a.py::test_cancel_order[reason: user #1]']
        self.cli(ids, '--apply', '--yes')
        self.cli(ids, '--check')

    def test_partial_collection_never_writes(self):
        before = self.path.read_bytes()
        self.cli(['tests.py::test_cancel_order'], '--apply', '--yes', code=2, runner=1)
        self.assertEqual(before, self.path.read_bytes())

    def test_bare_links_and_parameter_identity(self):
        self.path.write_text(self.path.read_text().replace('old.py::test_cancel_order', 'test_cancel_order'))
        self.cli(['a.py::test_cancel_order'], '--check')
        self.cli(['a.py::test_cancel_order', 'b.py::test_cancel_order'], '--check', code=1)
        self.cli(['a.py::test_cancel_order[one::two]'], '--check', code=1)

    def test_rank_explains_reference_and_valid_link(self):
        ids = ['a/test_orders.py::test_cancel_order', 'z/test_misc.py::test_cancel_order', 'a/test_orders.py::test_create']
        row = behaviour(refs=[{'path': 'src/orders.py'}], tests=[ids[2]])
        spec = SimpleNamespace(data={'behaviours': [row]})
        result = spec_link.suggestions_for(spec, ids, 0.6, True, 1)['BEH-001']
        self.assertEqual(result['suggestions'][0][1], ids[0])
        self.assertIn('ref module', result['reasons'][ids[0]])
        self.assertIn('linked module', result['reasons'][ids[0]])
        self.assertEqual(result['suggestions'], spec_link.suggestions_for(spec, ids[::-1], 0.6, True, 1)['BEH-001']['suggestions'])

    def test_no_name_overlap_no_guess(self):
        spec = SimpleNamespace(data={'behaviours': [behaviour(refs=[{'path': 'src/orders.py'}])]})
        self.assertFalse(spec_link.suggestions_for(spec, ['test_orders.py::test_unrelated'], 0.6, False, 1))

    def test_unlinked_grouping(self):
        ids = ['a.py::test_cancel_order', 'a.py::test_create', 'b.py::test_update']
        data = json.loads(self.cli(ids, '--json'))
        self.assertEqual(data['unlinked_by_module']['a.py'], ids[:2])
