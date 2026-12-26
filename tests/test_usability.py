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
from spec_model import parse_yaml
from spec_review import approval_key


SPEC = '''spec: cart
title: Cart
version: 1
status: approved
objective: Calculate the total for each cart.
repo:
  commands:
    test: run-tests
behaviours:
  - id: BEH-001
    title: Add item
    rule: WHEN an item is added the cart SHALL update its total.
    status: implemented
    tests: [test_add, test_total]
    scenarios:
      - id: SC-001
        when: An item is added
        then: The total increases
'''


class UsabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / '.specs' / 'cart' / 'spec.yaml'
        self.path.parent.mkdir(parents=True)
        self.path.write_text(SPEC + f'approval: {approval_key(parse_yaml(SPEC))}\n', encoding='utf-8')
        self.junit = self.root / 'test.xml'
        self.junit.write_text('<testsuite><testcase name="test_add"/><testcase name="test_total"/></testsuite>')

    def cli(self, command, *args, code=0):
        target = [] if '--all' in args else [str(self.path)]
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['specg', command, *target, *args]), \
                patch.object(Path, 'cwd', return_value=self.root), contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(errors):
            result = specg.main()
        self.assertEqual(result, code, output.getvalue() + errors.getvalue())
        return json.loads(output.getvalue()) if '--json' in args else output.getvalue()

    def verify(self):
        return self.cli('verify', '--no-run', '--junit', str(self.junit), '--json')

    def test_json_with_suite_output_and_automatic_render(self):
        def run(*args, **kwargs):
            self.junit.write_text('<testsuite><testcase name="test_add"/></testsuite>')
            return 0, 'test output'
        with patch.object(specg.spec_verify, 'run_command', side_effect=run):
            data = self.cli('verify', '--json', '--junit', str(self.junit), code=1)
        self.assertEqual(data['behaviours']['BEH-001']['missing'], ['test_total'])
        self.assertTrue(self.path.with_name('graph.html').exists())

    def test_status_summary_and_archive_record(self):
        self.verify()
        self.cli('plan')
        record = self.cli('archive', '--note', 'reviewed', '--json')
        self.assertEqual(record['approval'], 'current')
        self.assertEqual(record['evidence']['pass'], 1)
        status = self.cli('status', '--json')
        self.assertEqual(status['plan']['runnable'], ['S-1'])
        self.assertEqual(status['history']['last']['id'], record['id'])
        self.assertEqual(status['evidence'], record['evidence'])
        self.assertEqual(self.cli('status', '--all', '--json'), [status])

    def test_all_keeps_good_specs_when_another_is_invalid(self):
        other = self.path.parents[1] / 'broken' / 'spec.yaml'
        other.parent.mkdir()
        other.write_text('not yaml')
        items = self.cli('status', '--all', '--json', code=2)
        self.assertEqual(len(items), 2)
        self.assertIn('error', items[0])
        self.assertEqual(items[1]['spec'], 'cart')

    def test_render_and_view_json_match(self):
        self.verify()
        graph = self.cli('render', '--json')
        self.assertEqual(graph['uri'], self.path.with_name('graph.html').as_uri())
        self.assertEqual(self.cli('view', '--json')['counts'], graph['counts'])

    def test_restore_preview_is_read_only(self):
        self.cli('archive')
        ident = self.cli('list', '--json')[0]['id']
        self.path.write_text(SPEC.replace('increases', 'decreases'), encoding='utf-8')
        self.verify()
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        preview = self.cli('restore', ident, '--preview', '--json')
        self.assertIn('scenario', preview['impact']['changes']['BEH-001'])
        self.assertEqual(preview['invalidated'], ['BEH-001'])
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.cli('restore', ident)
        self.assertIn('increases', self.path.read_text())
        self.assertEqual(len(self.cli('list', '--json')), 2)
        self.assertTrue(self.cli('status', '--json')['evidence']['stale'])

    def test_graph_payload_has_exact_evidence_and_changed_fields(self):
        self.junit.write_text('<testsuite><testcase name="test_add"/></testsuite>')
        self.cli('verify', '--no-run', '--junit', str(self.junit), code=1)
        old = self.root / 'old.yaml'
        old.write_text(SPEC.replace('increases', 'decreases'), encoding='utf-8')
        self.cli('render', '--diff', str(old))
        html = self.path.with_name('graph.html').read_text(encoding='utf-8')
        data = json.loads(html.split('id="payload"', 1)[1].split('>', 1)[1].split('</script>', 1)[0])
        self.assertEqual(data['behaviours'][0]['missing'], ['test_total'])
        self.assertIn('scenarios', data['diff']['fields']['BEH-001'])
        self.assertIn('test_total', data['behaviours'][0]['reason'])

    def test_no_render_and_empty_queue_json(self):
        self.cli('verify', '--no-run', '--junit', str(self.junit), '--no-render')
        self.assertFalse(self.path.with_name('graph.html').exists())
        self.cli('plan')
        self.cli('start', 'S-1')
        self.assertEqual(self.cli('next', '--json', code=1), [])

    def test_refactor_checks_json(self):
        self.path.write_text('''spec: cart
kind: refactor
title: Cart
version: 1
status: proposed
goal: Extract the cart total into its own module.
checks:
  - id: CHK-1
    run: check-cart
steps:
  - id: S-1
    title: Extract
    check: CHK-1
''', encoding='utf-8')
        with patch.object(specg.spec_checks, 'run_command', return_value=(0, 'ok')):
            result = self.cli('checks', '--json')
        self.assertEqual(result['totals']['passed'], 1)
