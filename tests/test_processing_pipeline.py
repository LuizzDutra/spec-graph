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


SPEC = '''spec: cart
title: Cart
version: 1
status: approved
objective: Keep the cart total accurate.
repo:
  commands:
    test: run-tests
behaviours:
  - id: BEH-001
    title: Add item
    status: implemented
    rule: WHEN an item is added the cart SHALL update its total.
    tests: [test_add]
    scenarios:
      - id: SC-001
        when: An item is added
        then: The total increases
    refs:
      - path: cart.py
        symbol: Cart.add
      - path: cart.py
        symbol: Cart.add
        note: second
      - path: cart.py
        symbol: total
'''


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.spec = self.root / 'spec.yaml'
        self.spec.write_text(SPEC)
        self.source = self.root / 'cart.py'
        self.source.write_text('add total private_source_text')

    def cli(self, command, *args, code=0):
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', ['specg', command, str(self.spec), *args]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            self.assertEqual(specg.main(), code, errors.getvalue())
        return output.getvalue()

    def graph(self):
        html = (self.root / 'graph.html').read_text(encoding='utf-8')
        return json.loads(html.split('<script id="payload" type="application/json">')[1].split('</script>')[0])

    @contextlib.contextmanager
    def reads(self):
        paths = []
        original = Path.read_text

        def read(path, *args, **kwargs):
            paths.append(path)
            return original(path, *args, **kwargs)

        with patch.object(Path, 'read_text', read):
            yield paths

    def test_render_shares_validation_without_lint_warnings(self):
        with self.reads() as paths, patch.object(spec_model, 'validate', wraps=spec_model.validate) as validate:
            output = self.cli('render')
        self.assertEqual(paths.count(self.spec), 1)
        self.assertEqual(paths.count(self.source), 1)
        self.assertEqual(validate.call_count, 1)
        self.assertIn('approval unrecorded', output)
        graph = self.graph()
        self.assertEqual(graph['report'], json.loads(self.cli('view', '--json'))['report'])
        summary = json.loads(self.cli('render', '--json'))
        self.assertEqual(summary['lint'], graph['report'])
        self.assertEqual(summary['counts'], graph['counts'])

    def test_render_options_and_invalid_refs(self):
        self.source.unlink()
        self.cli('render', code=1)
        self.assertFalse(self.graph()['report']['ok'])
        self.cli('render', '--quiet', '--no-refs', '--diff', str(self.spec))
        graph = self.graph()
        self.assertTrue(graph['report']['ok'])
        self.assertIsNone(graph['behaviours'][0]['refs'][0]['ok'])
        self.assertEqual(graph['diff']['changed'], [])
        other = self.root / 'other'
        other.mkdir()
        (other / 'cart.py').write_text('add total')
        self.cli('render', '--repo', str(other), code=1)
        self.assertTrue(self.graph()['report']['ok'])
        self.assertEqual(self.graph()['root'], str(other))

    def test_verify_no_run_and_stale_report(self):
        junit = self.root / 'junit.xml'
        junit.write_text('<testsuite><testcase name="test_add"/></testsuite>')
        with self.reads() as paths, patch.object(spec_model, 'validate', wraps=spec_model.validate) as validate:
            self.cli('verify', '--no-run', '--junit', str(junit))
        self.assertEqual(paths.count(self.spec), 1)
        self.assertEqual(paths.count(self.source), 1)
        self.assertEqual(validate.call_count, 1)
        self.assertTrue(self.graph()['generated'])
        junit.unlink()
        self.cli('verify', '--no-run', '--junit', str(junit), code=2)
        self.assertTrue(self.graph()['evidenceStale'])
        self.assertFalse(self.graph()['generated'])

    def test_verify_refresh_after_runner(self):
        junit = self.root / 'junit.xml'

        def run(command, root):
            self.spec.write_text(SPEC.replace('title: Cart', 'title: Changed'))
            self.source.write_text('total')
            junit.write_text('<testsuite><testcase name="test_add"><failure/></testcase></testsuite>')
            return 1, ''

        with patch('spec_verify.run_command', side_effect=run):
            self.cli('verify', '--junit', str(junit), code=1)
        graph = self.graph()
        self.assertEqual(graph['title'], 'Changed')
        self.assertFalse(graph['behaviours'][0]['refs'][0]['ok'])
        self.assertFalse(graph['report']['ok'])

    def test_reference_view(self):
        with self.reads() as paths, patch.object(spec_model, '_ref_exists', wraps=spec_model._ref_exists) as check:
            output = self.cli('view', '--json')
        self.assertEqual(check.call_count, 2)
        self.assertEqual(paths.count(self.source), 1)
        self.assertNotIn('private_source_text', output)
        refs = json.loads(output)['behaviours'][0]['refs']
        self.assertEqual(refs[1]['note'], 'second')
        self.assertTrue(all(r['ok'] for r in refs))
        self.source.write_text('total')
        refs = json.loads(self.cli('view', '--json', code=1))['behaviours'][0]['refs']
        self.assertEqual([r['ok'] for r in refs], [False, False, True])
        with self.reads() as paths:
            refs = json.loads(self.cli('view', '--no-refs', '--json'))['behaviours'][0]['refs']
        self.assertNotIn(self.source, paths)
        self.assertTrue(all(r['ok'] is None for r in refs))

    def test_reference_refactor(self):
        self.spec.write_text('''kind: refactor
spec: cart
title: Cart
version: 1
status: approved
goal: Keep cart independent.
invariants:
  - id: INV-1
    rule: The cart SHALL support addition.
    refs:
      - path: cart.py
        symbol: add
checks:
  - id: CHK-1
    title: Test
    run: test
steps:
  - id: S-1
    title: Cart
    status: todo
    check: CHK-1
    touches:
      - path: cart.py
        symbol: add
''')
        with self.reads() as paths:
            payload = json.loads(self.cli('view', '--json'))
        self.assertEqual(paths.count(self.source), 1)
        self.assertTrue(payload['steps'][0]['touches'][0]['ok'])
        self.assertTrue(payload['invariants'][0]['refs'][0]['ok'])

    def test_reference_failures(self):
        for name, reason in [('missing.py', 'does not exist'), ('../outside', 'escapes'), ('.', 'cannot read')]:
            with self.subTest(name=name):
                self.spec.write_text(SPEC.replace('cart.py', name))
                payload = json.loads(self.cli('view', '--json', code=1))
                for ref in payload['behaviours'][0]['refs']:
                    self.assertIn(reason, ref['why'])
