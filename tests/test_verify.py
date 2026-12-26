import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import spec_model
import spec_verify
import specg
from spec_review import approval_key


LINK = 'tests/test_cart.py::test_add'
PASS = '<testcase classname="tests.test_cart" name="test_add"/>'
SKIP = '<testcase classname="tests.test_cart" name="test_add"><skipped/></testcase>'
FAIL = '<testcase classname="tests.test_cart" name="test_add"><failure/></testcase>'


class VerifyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = self.root / 'spec.yaml'
        self.junit = self.root / 'report.xml'

    def verify(self, cases, links=(LINK,), style='explicit', title='Cart', runner=None):
        self.spec.write_text(f'''spec: cart
title: {title}
version: 1
status: approved
objective: Keep the cart total accurate.
link_style: {style}
repo:
  commands:
    test: run-tests
behaviours:
  - id: BEH-001
    title: Add item
    status: implemented
    rule: WHEN an item is added the cart SHALL update its total.
    tests: {json.dumps(list(links))}
    scenarios:
      - id: SC-001
        when: An item is added
        then: The total increases
''', encoding='utf-8')
        argv = ['verify', str(self.spec), '--repo', str(self.root), '--junit', str(self.junit)]
        if runner is None:
            argv.append('--no-run')
            self.junit.write_text(f'<testsuite>{cases}</testsuite>', encoding='utf-8')
        with patch.object(sys, 'argv', argv), patch.object(spec_verify, 'run_command', side_effect=runner), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.code = spec_verify.main()
        out = self.root / 'results.json'
        if out.exists():
            self.results = json.loads(out.read_text(encoding='utf-8'))
            self.row = self.results['behaviours']['BEH-001']

    def check(self, status, code):
        self.assertEqual((self.row['status'], self.code), (status, code))

    def test_exact_match(self):
        self.verify(PASS)
        self.check('pass', 0)

    def test_missing(self):
        self.verify('')
        self.check('missing', 1)

    def test_partial(self):
        other = 'tests/test_cart.py::test_remove'
        self.verify(PASS, [LINK, other])
        self.check('missing', 1)
        self.assertEqual(self.row['missing'], [other])

    def test_skips_block_pass(self):
        for cases in (SKIP, PASS + SKIP):
            with self.subTest(cases=cases):
                self.verify(cases)
                self.check('missing', 1)
                self.assertEqual(self.row['skipped'], [LINK])

    def test_failure_wins_over_incomplete_evidence(self):
        self.verify(FAIL + SKIP, [LINK, 'absent'])
        self.check('fail', 1)

    def test_other_module_cannot_supply_evidence(self):
        self.verify(PASS, ['tests/test_other.py::test_add'])
        self.check('missing', 1)

    def test_unrelated_failure_still_fails_suite(self):
        self.verify(PASS + FAIL.replace('test_cart', 'test_other'))
        self.check('pass', 1)
        self.assertEqual(self.results['unmapped'], ['tests/test_other.py::test_add'])

    def test_bare_name_requires_unique_identity(self):
        self.verify(PASS, ['test_add'])
        self.check('pass', 0)
        self.verify(PASS + PASS.replace('test_cart', 'test_other'), ['test_add'])
        self.check('missing', 1)

    def test_class_and_parameter_identity(self):
        node = 'tests/test_cart.py::TestCart::test_add[a::b]'
        case = '<testcase classname="tests.test_cart.TestCart" name="test_add[a::b]"/>'
        self.verify(case, [node])
        self.check('pass', 0)
        self.assertEqual(self.row['tests'][0]['name'], node)
        self.verify(case, [node.replace('TestCart', 'TestOther')])
        self.check('missing', 1)

    def test_name_style_cannot_hide_missing_explicit_link(self):
        token = PASS.replace('test_add', 'test_BEH_001_add')
        self.verify(token, [], 'name')
        self.check('pass', 0)
        self.verify(token, [LINK], 'name')
        self.check('missing', 1)

    def test_unlinked_is_not_green(self):
        self.verify(PASS, [])
        self.check('untested', 1)
        self.assertEqual(spec_model.effective_bucket('implemented', 'untested', True), 'missing')

    def test_invalid_spec(self):
        self.verify(PASS, title='')
        self.assertEqual(self.code, 2)

    def test_runner_failure_with_clean_xml(self):
        def run(command, root):
            self.junit.write_text(f'<testsuite>{PASS}</testsuite>', encoding='utf-8')
            return 1, ''
        self.verify('', runner=run)
        self.assertEqual(self.code, 1)

    def test_partial_skip(self):
        second = LINK.replace('test_add', 'test_remove')
        self.verify(PASS + SKIP.replace('test_add', 'test_remove'), [LINK, second])
        self.check('missing', 1)
        self.assertEqual(self.row['skipped'], [second])
        self.assertEqual(self.row['missing'], [])

    def test_cli_graph_and_step_follow_latest_verdict(self):
        def cli(command, *args):
            argv = ['specg', command, str(self.spec), *args]
            with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                return specg.main()

        self.verify(SKIP)
        key = approval_key(spec_model.load_spec(self.spec).data)
        with self.spec.open('a', encoding='utf-8') as stream:
            stream.write(f'approval: {key}\n')
        self.assertEqual(cli('plan'), 0)
        self.assertEqual(cli('start', 'S-1'), 0)
        for case, expected, bucket in [(SKIP, 1, 'missing'), (PASS, 0, 'implemented')]:
            self.junit.write_text(f'<testsuite>{case}</testsuite>', encoding='utf-8')
            self.assertEqual(cli('verify', '--no-run', '--junit', str(self.junit)), expected)
            html = (self.root / 'graph.html').read_text(encoding='utf-8')
            payload = json.loads(html.split('id="payload"', 1)[1].split('>', 1)[1].split('</script>', 1)[0])
            self.assertEqual(payload['behaviours'][0]['bucket'], bucket)
            self.assertEqual(cli('done', 'S-1'), expected)

    def test_missing_report(self):
        self.verify('', runner=lambda command, root: (0, ''))
        self.assertEqual(self.code, 2)

    def test_malformed_report(self):
        self.verify('<broken>')
        self.assertEqual(self.code, 2)
