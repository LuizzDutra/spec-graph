import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import specg
import spec_model


class CliPerformanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def spec(self, name):
        path = self.root / '.specs' / name / 'spec.yaml'
        path.parent.mkdir(parents=True)
        path.write_text('spec: example\ntitle: Example\nversion: 1\n', encoding='utf-8')
        return path

    def cli(self, *args):
        out = io.StringIO()
        with patch.object(Path, 'cwd', return_value=self.root), patch.object(sys, 'argv', ['specg', *args]), \
                patch.object(subprocess, 'run', wraps=subprocess.run) as run, contextlib.redirect_stdout(out):
            self.assertEqual(specg.main(), 1)
        self.assertLessEqual(run.call_count, 3)
        return out.getvalue()

    @unittest.skipUnless(shutil.which('git'), 'Git required')
    def test_git_batch(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        first = self.spec('a [1]')
        self.spec('b')
        self.spec('c')
        (self.root / '.gitignore').write_text('**/b/spec.yaml\n')
        graph = first.with_name('graph.html')
        graph.touch()
        first.with_name('results.json').write_text('{}')
        subprocess.run(['git', 'add', '-f', '--', first, graph], cwd=self.root, check=True)
        self.assertIn('generated file(s) tracked in git: graph.html', self.cli('lint', str(first)))
        a, b, c = json.loads(self.cli('status', '--all', '--json'))
        self.assertTrue(a['git']['tracked'])
        self.assertTrue(b['git']['ignored'])
        self.assertEqual(b['git']['reason'], '.gitignore:1:**/b/spec.yaml')
        self.assertEqual(c['git'], dict(repo=True, tracked=False, ignored=False, reason=''))

    def test_discovery(self):
        first = self.spec('a')
        second = self.spec('nested/b')
        delta = second.with_name('delta-test.yaml')
        delta.touch()
        second.with_name('plan.yaml').touch()
        self.spec('a/history/old')
        visited = []
        walk = os.walk

        def observe(root):
            for row in walk(root):
                visited.append(Path(row[0]))
                yield row

        with patch.object(Path, 'cwd', return_value=self.root), patch.object(os, 'walk', observe):
            self.assertEqual(specg.spec_paths(), [first, delta, second])
        self.assertEqual(visited.count(self.root / '.specs'), 1)
        self.assertNotIn(first.parent / 'history', visited)

    def test_lazy_imports(self):
        path = self.spec('a')
        for args in (['--help'], ['lint', str(path)]):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, '-X', 'importtime', SCRIPTS / 'specg.py', *args],
                                        capture_output=True)
                self.assertEqual(result.returncode, 0 if args == ['--help'] else 1)
                for module in (b'spec_render', b'spec_verify', b'spec_archive', b'spec_link', b'spec_checks'):
                    self.assertNotIn(module, result.stderr)

    @unittest.skipUnless(shutil.which('git'), 'Git required')
    def test_git_batch_separate_roots(self):
        self.spec('outside')
        nested = self.spec('nested')
        nested.write_text(nested.read_text() + 'repo:\n  root: .\n')
        subprocess.run(['git', 'init', '-q'], cwd=nested.parent, check=True)
        (nested.parent / '.gitignore').write_text('spec.yaml\n')
        with patch.object(Path, 'cwd', return_value=self.root), \
                patch.object(sys, 'argv', ['specg', 'status', '--all', '--json']), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(specg.main(), 1)
        inside, outside = json.loads(out.getvalue())
        self.assertTrue(inside['git']['ignored'])
        self.assertFalse(outside['git']['repo'])

    def test_git_batch_missing_git(self):
        with patch.object(subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(spec_model.git_state(self.spec('a'), self.root),
                             dict(repo=False, tracked=False, ignored=False, reason=''))
