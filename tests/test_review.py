import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import specg


BASE = '''spec: cart
title: Cart
version: 1
status: approved
objective: Show the total after each item changes.
behaviours:
  - id: BEH-001
    title: Total
    rule: WHEN an item changes the cart SHALL update the total.
    tests: [test_total]
    scenarios:
      - id: SC-001
        when: An item changes
        then: The total changes
'''
DEPENDENT = '''  - id: BEH-002
    title: Checkout
    after: [BEH-001]
    rule: WHEN checking out the cart SHALL display the total.
    tests: [test_checkout]
    scenarios:
      - id: SC-002
        when: Checking out
        then: The total appears
'''


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = self.root / 'spec.yaml'
        self.spec.write_text(BASE + DEPENDENT, encoding='utf-8')
        self.delta = self.root / 'delta-total.yaml'

    def cli(self, command, *args, path=None, code=0):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['specg', command, str(path or self.spec), *args]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = specg.main()
        self.assertEqual(result, code, output.getvalue())
        return output.getvalue()

    def review(self, **kwargs):
        return json.loads(self.cli('review', '--json', **kwargs))

    def test_human_pin_and_semantic_edit(self):
        before = self.spec.read_bytes()
        key = self.review()['fingerprint']
        self.assertEqual(self.spec.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.spec])
        self.cli('plan', code=1)
        text = BASE + DEPENDENT + f'approval: {key}\n'
        self.spec.write_text(text, encoding='utf-8')
        self.cli('plan')
        self.cli('start', 'S-1')
        text = text.replace('test_total', 'test_new').replace('title: Total', 'title: Total\n    status: implemented')
        self.spec.write_text(text, encoding='utf-8')
        self.assertEqual(self.review()['approval'], 'current')
        self.spec.write_text(text.replace('The total changes', 'The total doubles'), encoding='utf-8')
        self.assertEqual(self.review(code=1)['approval'], 'stale')
        self.cli('plan', code=1)
        self.cli('plan', '--force')
        self.cli('start', 'S-1', code=1)

    def test_same_id_scenario_and_transitive_impact(self):
        self.cli('archive')
        self.spec.write_text(BASE.replace('The total changes', 'The total doubles') + DEPENDENT, encoding='utf-8')
        report = self.review()['impact']
        self.assertIn('scenario', report['changes']['BEH-001'])
        self.assertEqual(report['dependents'], ['BEH-002'])
        self.assertEqual(report['tests'], ['test_checkout', 'test_total'])
        self.assertIn('scenario', self.cli('diff', code=1))

    def test_metadata_and_structural_changes(self):
        self.cli('archive')
        (self.root / 'cart.py').touch()
        text = BASE.replace('title: Total', 'title: Sum\n    refs:\n      - path: cart.py')
        self.spec.write_text(text + DEPENDENT.replace('    after: [BEH-001]\n', ''), encoding='utf-8')
        impact = self.review()['impact']
        self.assertEqual(set(impact['changes']['BEH-001']), {'editorial', 'reference'})
        self.assertIn('structural', impact['changes']['BEH-002'])
        self.assertIn('cart.py', impact['refs'])

    def write_delta(self, extra=''):
        text = BASE.replace('version: 1', 'version: 2').replace('The total changes', 'The total doubles')
        self.delta.write_text(text + 'delta_of: cart\n' + extra, encoding='utf-8')

    def test_delta_pin_and_base_drift(self):
        self.write_delta()
        base = self.review(path=self.delta, code=1)['base_fingerprint']
        self.write_delta(f'base_fingerprint: {base}\n')
        before = [p.read_bytes() for p in (self.spec, self.delta)]
        report = self.review(path=self.delta)
        self.assertEqual(report['impact']['dependents'], ['BEH-002'])
        self.assertEqual(report['fold']['behaviours'], 2)
        self.assertEqual([p.read_bytes() for p in (self.spec, self.delta)], before)
        self.write_delta(f"base_fingerprint: {base}\napproval: {report['fingerprint']}\n")
        self.cli('plan', path=self.delta)
        self.spec.write_text(BASE + DEPENDENT.replace('The total appears', 'The sum appears'), encoding='utf-8')
        self.assertIn('base', self.cli('review', path=self.delta, code=1))
        self.cli('start', 'S-1', path=self.delta, code=1)

    def test_delta_keeps_main_artifacts_and_history_separate(self):
        self.write_delta()
        key = self.review(path=self.delta, code=1)['base_fingerprint']
        self.write_delta(f'base_fingerprint: {key}\n')
        self.cli('archive', path=self.delta)
        self.assertEqual(json.loads(self.cli('list', '--json')), [])
        self.cli('plan', '--force', path=self.delta)
        report = self.root / 'report.xml'
        report.write_text('<testsuite><testcase name="test_total"/></testsuite>')
        self.cli('verify', '--no-run', '--junit', str(report), path=self.delta)
        for name in ('graph.html', 'plan.json', 'results.json'):
            self.assertFalse((self.root / name).exists())
        for name in ('delta-total.html', 'delta-total.plan.json', 'delta-total.results.json'):
            self.assertTrue((self.root / name).is_file())

    def test_machine_fold_preserves_initial_and_detects_protected_edge(self):
        machine = '''machine:
  initial: cart
  states:
    - id: cart
    - id: checkout
  transitions:
    - id: T-1
      event: pay
      from: cart
      to: checkout
'''
        text = BASE + DEPENDENT.replace('title: Checkout', 'title: Checkout\n    transition: T-1') + machine
        self.spec.write_text(text, encoding='utf-8')
        patch = machine.replace('initial: cart', 'initial: checkout').replace('event: pay', 'event: reserve')
        self.write_delta(patch)
        key = self.review(path=self.delta, code=1)['base_fingerprint']
        self.write_delta(patch + f'base_fingerprint: {key}\n')
        report = self.review(path=self.delta)
        self.assertEqual(report['fold']['candidate']['machine']['initial'], 'cart')
        self.assertIn('machine', report['impact']['shared'])
        self.write_delta(patch + f'base_fingerprint: {key}\nmust_not_change: [BEH-002]\n')
        self.assertIn('uses T-1', self.cli('review', path=self.delta, code=1))

    def test_fold_conflicts(self):
        self.write_delta('must_not_change: [BEH-001]\n')
        self.assertIn('BEH-001', self.cli('review', path=self.delta, code=1))
        self.write_delta()
        self.delta.write_text(self.delta.read_text().replace('SC-001', 'SC-002'), encoding='utf-8')
        self.assertIn('duplicate scenario', self.cli('review', path=self.delta, code=1))
