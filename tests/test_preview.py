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
import specg
from spec_review import approval_key


DRAFT = '''spec: cart
title: Cart
version: 1
status: proposed
approval: pending
objective: Keep the total up to date.
behaviours:
  - id: BEH-001
    title: Update total
    status: proposed
    rule: WHEN an item changes the cart SHALL accept or reject the quantity.
    tests: [test_cart]
    scenarios:
      - id: SC-001
        when: The quantity changes
        then: The total changes
'''


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / '.specs' / 'cart draft' / 'spec.yaml'
        self.path.parent.mkdir(parents=True)
        self.path.write_text(DRAFT, encoding='utf-8')
        self.graph = self.path.with_name('graph.html')

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['specg', *map(str, args)]), patch.object(Path, 'cwd', return_value=self.root), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = specg.main()
        self.assertEqual(result, code, err.getvalue() + out.getvalue())
        self.stderr = err.getvalue()
        return out.getvalue()

    def payload(self):
        html = self.graph.read_text(encoding='utf-8')
        return json.loads(html.split('<script id="payload" type="application/json">')[1].split('</script>')[0])

    def test_preview_draft(self):
        before = self.path.read_bytes()
        with patch.object(spec_model, 'load_spec', wraps=spec_model.load_spec) as load, \
                patch.object(spec_model, 'validate', wraps=spec_model.validate) as validate:
            output = self.cli('preview')
        self.assertEqual((load.call_count, validate.call_count), (1, 1))
        self.assertIn('1 warning(s)', output)
        self.assertIn('approval pending', output)
        self.assertIn(approval_key(spec_model.parse_yaml(DRAFT)), output)
        self.assertIn('pending: BEH-001', output)
        self.assertEqual(output.splitlines()[-1], self.graph.as_uri())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, self.graph})

    def test_preview_delta(self):
        delta = self.path.with_name('delta-total.yaml')
        delta.write_text(DRAFT.replace('version: 1', 'version: 2') + 'delta_of: cart\n')
        self.graph.write_text('original')
        key = json.loads(self.cli('review', delta, '--json', code=1))['base_fingerprint']
        for extra, code in [('', 1), (f'base_fingerprint: {key}\n', 0)]:
            delta.write_text(DRAFT.replace('version: 1', 'version: 2') + 'delta_of: cart\n' + extra)
            before = [p.read_bytes() for p in (self.path, delta, self.graph)]
            output = self.cli('preview', delta, code=code)
            self.assertIn('missing or stale' if code else 'fold preview:', output)
            self.assertIn(key, output)
            self.assertEqual(before, [p.read_bytes() for p in (self.path, delta, self.graph)])
            self.assertTrue(delta.with_suffix('.html').exists())
            self.assertEqual(output.splitlines()[-1], delta.with_suffix('.html').as_uri())

    def test_preview_json(self):
        stale = DRAFT.replace('status: proposed', 'status: approved', 1).replace('approval: pending', 'approval: sha256-old')
        for text, code in [(DRAFT, 0), (stale, 1)]:
            self.path.write_text(text)
            output = json.loads(self.cli('preview', '--json', code=code))
            self.assertFalse(self.stderr)
            self.assertEqual(output['ok'], not code)
            self.assertEqual(output['lint'], json.loads(self.cli('lint', '--json')))
            self.assertEqual(output['review'], json.loads(self.cli('review', '--json', code=code)))
            self.assertEqual(output['render'], json.loads(self.cli('render', '--json')))
            self.assertEqual(output['render']['uri'], self.graph.as_uri())

    def test_preview_problems(self):
        invalid = DRAFT.replace('    tests:', '    refs: [{path: missing.py}]\n    tests:')
        stale = DRAFT.replace('status: proposed', 'status: approved', 1).replace('approval: pending', 'approval: sha256-old')
        for text, problem in [(invalid, 'missing.py'), (stale, 'approval stale')]:
            self.path.write_text(text)
            output = self.cli('preview', code=1)
            self.assertIn(problem, output)
            self.assertIn('RESULT: FAIL', output)
            self.assertEqual(output.splitlines()[-1], self.graph.as_uri())
            self.assertEqual(self.payload()['report']['ok'], text == stale)
            self.assertIn(approval_key(spec_model.parse_yaml(text)), output)
            self.assertEqual(self.path.read_text(), text)

    def test_preview_setup_errors(self):
        self.graph.write_text('keep')
        other = self.root / '.specs' / 'other' / 'spec.yaml'
        other.parent.mkdir()
        other.write_text(DRAFT)
        self.assertEqual(self.cli('preview', code=2), '')
        self.assertIn('other', self.stderr)
        self.assertIn('cart draft', self.stderr)
        for text, opts in [('invalid YAML', []), (DRAFT, ['--base', self.root / 'missing.yaml']),
                           (DRAFT + 'delta_of: cart\n', ['--base', other]),
                           ('kind: refactor\n' + DRAFT, ['--base', other])]:
            self.path.write_text(text)
            self.assertEqual(self.cli('preview', self.path, *opts, '--json', code=2), '')
            self.assertTrue(self.stderr)
            self.assertEqual(self.graph.read_text(), 'keep')
        self.path.write_bytes(b'\xff')
        self.assertEqual(self.cli('preview', self.path, code=2), '')
        self.assertTrue(self.stderr)
        self.assertEqual(self.graph.read_text(), 'keep')

    def test_preview_refactor(self):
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
    status: done
    check: CHK-1
''')
        checks = self.path.with_name('checks.json')
        checks.write_text(json.dumps({'checks': {'CHK-1': {'ok': False}}}))
        with patch('spec_checks.run_command', side_effect=AssertionError):
            output = self.cli('preview')
            self.assertIn('review not applicable', output)
            self.assertNotIn('fingerprint', output)
            self.assertEqual(output.splitlines()[-1], self.graph.as_uri())
            self.assertEqual(self.payload()['steps'][0]['bucket'], 'fail')
            result = json.loads(self.cli('preview', '--json'))
            self.assertIsNone(result['review'])
            self.assertTrue(result['ok'])
            self.assertEqual(result['lint']['stats']['kind'], 'refactor')
            self.assertEqual(result['render']['counts']['steps'], 1)

    def test_preview_comparison(self):
        self.cli('archive', self.path)
        updated = DRAFT.replace('The total changes', 'The total doubles')
        self.path.write_text(updated)
        base = self.root / 'earlier.yaml'
        base.write_text(updated.replace('version: 1', 'version: 0'))
        for opts, change in [((), 'yes'), (('--base', base), 'no')]:
            with patch.object(spec_model, 'validate', wraps=spec_model.validate) as validate:
                output = self.cli('preview', self.path, *opts)
            validate.assert_called_once()
            review = self.cli('review', self.path, *opts)
            self.assertIn(f'contract changed: {change}', review)
            self.assertIn(review, output)
            self.assertEqual(self.payload()['diff'], {'added': [], 'changed': [], 'removed': []})

    def test_preview_current_file_as_base(self):
        with patch('spec_review.load_spec', side_effect=AssertionError):
            output = self.cli('preview', self.path, '--base', self.path)
        self.assertIn('contract changed: no', output)

    def test_preview_saved_plan_and_evidence(self):
        other = self.root / '.specs' / 'other' / 'spec.yaml'
        other.parent.mkdir()
        other.write_text(DRAFT)
        key = approval_key(spec_model.parse_yaml(DRAFT))
        self.path.write_text(DRAFT.replace('proposed', 'implemented').replace('approval: pending', f'approval: {key}'))
        self.cli('plan', self.path)
        junit = self.root / 'junit.xml'
        junit.write_text('<testsuite><testcase name="test_cart"/></testsuite>')
        self.cli('verify', self.path, '--no-run', '--junit', junit)
        expected = self.payload()
        self.graph.unlink()
        self.cli('preview', self.path)
        actual = self.payload()
        self.assertEqual(actual['plan'], expected['plan'])
        self.assertEqual(actual['behaviours'], expected['behaviours'])
        self.assertEqual(actual['counts']['passing'], 1)
        self.assertFalse(other.with_name('graph.html').exists())
