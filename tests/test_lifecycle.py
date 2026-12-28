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
from spec_text import View


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = self.root / 'spec.yaml'
        self.report = self.root / 'report.xml'
        self.write_spec()
        self.cli('plan')
        self.verify()

    def write_spec(self, version=1, order=(1, 2), after=True, change='', link='test_1', cap='cart', statuses=None):
        text = f'''spec: {cap}
title: Cart
version: {version}
status: approved
objective: Keep the cart total accurate.
behaviours:
'''
        for n in order:
            text += f'''  - id: BEH-{n:03}
    title: Item {n}
    rule: WHEN item {n} changes the cart SHALL update its total{change if n == 1 else ''}.
    status: {(statuses or {}).get(n, 'implemented')}
    tests: [tests/test_cart.py::{link if n == 1 else 'test_' + str(n)}]
    scenarios:
      - id: SC-{n:03}
        when: Item {n} changes
        then: The total changes
'''
            if n == 2 and after:
                text += '    after: [BEH-001]\n'
        self.spec.write_text(text + f'approval: {approval_key(parse_yaml(text))}\n', encoding='utf-8')

    def cli(self, command, *args, code=0):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['specg', command, str(self.spec), *args]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = specg.main()
        self.assertEqual(result, code, output.getvalue())
        return output.getvalue()

    def verify(self, failure=False):
        content = '<failure/>' if failure else ''
        self.report.write_text(f'<testsuite><testcase classname="tests.test_cart" name="test_1">{content}</testcase>'
                               '<testcase classname="tests.test_cart" name="test_2"/></testsuite>', encoding='utf-8')
        self.cli('verify', '--no-run', '--junit', str(self.report), code=int(failure))

    def steps(self):
        return json.loads((self.root / 'plan.json').read_text(encoding='utf-8'))['steps']

    def close(self, sid='S-1'):
        self.cli('start', sid)
        self.cli('done', sid)

    def test_pending_is_behaviour_only(self):
        self.write_spec(statuses={1: 'pending', 2: 'approved'})
        text = self.spec.read_text()
        self.cli('lint')
        self.assertEqual(self.spec.read_text(), text)
        self.spec.write_text(text.replace('status: approved', 'status: pending', 1))
        self.cli('lint', code=1)

    def test_review_identifies_only_proposals_for_promotion(self):
        self.write_spec(order=(1, 2, 3), statuses={1: 'proposed', 2: 'pending'})
        text = self.spec.read_text().replace('status: approved', 'status: proposed')
        self.spec.write_text(text)
        report = json.loads(self.cli('review', '--json'))
        self.assertEqual(report['pending_on_approval'], ['BEH-001'])
        self.assertEqual(self.spec.read_text(), text)
        text = text.replace('status: proposed', 'status: approved', 1)
        self.spec.write_text(text.replace('status: proposed', 'status: pending'))
        approved = json.loads(self.cli('review', '--json'))
        self.assertEqual(approved['approval'], 'current')
        self.assertEqual(approved['fingerprint'], report['fingerprint'])
        self.assertEqual(approved['pending_on_approval'], [])

    def test_reopened_spec_preserves_unchanged_work(self):
        self.write_spec(order=(1, 2, 3, 4), change=' immediately',
                        statuses={1: 'proposed', 2: 'pending', 4: 'proposed'})
        self.spec.write_text(self.spec.read_text().replace('status: approved', 'status: proposed'))
        report = json.loads(self.cli('review', '--json'))
        self.assertEqual(report['pending_on_approval'], ['BEH-001', 'BEH-004'])
        self.cli('plan', code=1)
        rows = parse_yaml(self.spec.read_text())['behaviours']
        self.assertEqual([b['status'] for b in rows], ['proposed', 'pending', 'implemented', 'proposed'])

    def test_rewritten_implementation_loses_passing_bucket(self):
        text = self.spec.read_text().replace('status: approved', 'status: proposed')
        text = text.replace('status: implemented', 'status: proposed', 1)
        self.spec.write_text(text.replace('update its total.', 'update its total immediately.', 1))
        rows = json.loads(self.cli('view', '--json'))['behaviours']
        self.assertEqual([b['bucket'] for b in rows], ['proposed', 'implemented'])
        self.cli('start', 'S-1', code=1)

    def test_pending_buckets_and_terminal(self):
        self.write_spec(statuses={1: 'pending', 2: 'approved'})
        for failure in (False, True):
            self.verify(failure=failure)
            payload = json.loads(self.cli('view', '--json'))
            rows = payload['behaviours']
            self.assertEqual([b['bucket'] for b in rows], ['fail' if failure else 'pending', 'pending'])
            self.assertEqual(rows[0]['status'], 'pending')
            self.assertEqual(payload['counts']['buckets']['pending'], 1 if failure else 2)
            output = '\n'.join(View(payload, 100, True).render('behaviours'))
            self.assertIn('38;5;208', output)
        self.write_spec(statuses={1: 'pending', 2: 'proposed'})
        self.spec.write_text(self.spec.read_text().replace('[tests/test_cart.py::test_1]', '[]'))
        rows = json.loads(self.cli('view', '--json'))['behaviours']
        self.assertEqual([b['bucket'] for b in rows], ['pending', 'proposed'])
        self.assertIn('pending', self.cli('view', '--tab', 'behaviours').lower())

    def test_pending_survives_plan_and_start_until_implemented(self):
        self.write_spec(statuses={1: 'pending'})
        pending = self.spec.read_bytes()
        self.cli('plan')
        self.cli('start', 'S-1')
        self.verify()
        self.assertIn('pending', self.cli('done', 'S-1', code=1))
        self.assertEqual(self.spec.read_bytes(), pending)
        self.write_spec()
        self.verify()
        self.cli('done', 'S-1')

    def test_forced_preview_is_not_approval(self):
        text = self.spec.read_text(encoding='utf-8').replace('status: approved', 'status: proposed')
        self.spec.write_text(text, encoding='utf-8')
        self.cli('plan', '--force')
        self.assertIn('S-1', self.cli('next'))
        self.cli('start', 'S-1', code=1)

    def test_dependencies_and_transitions(self):
        self.cli('done', 'S-2', '--force', '--why', 'override', code=1)
        self.cli('done', 'S-1', code=1)
        self.cli('start', 'S-1')
        self.cli('start', 'S-1', code=1)
        self.cli('block', 'S-1', '--note', 'waiting')
        self.cli('done', 'S-1', code=1)
        self.close()
        self.cli('start', 'S-1', code=1)
        self.cli('block', 'S-1', '--note', 'late', code=1)
        self.close('S-2')

    def test_failed_attempt_invalidates_success(self):
        self.cli('start', 'S-1')
        self.report.unlink()
        self.cli('verify', '--no-run', '--junit', str(self.report), code=2)
        self.cli('done', 'S-1', code=1)
        self.assertNotIn('2 pass', self.cli('status'))
        self.verify()
        self.cli('done', 'S-1')

    def test_relink_during_work_requires_new_evidence_not_new_plan(self):
        self.cli('start', 'S-1')
        self.write_spec(link='test_other')
        self.cli('done', 'S-1', code=1)
        self.assertIn('stale', self.cli('status'))
        self.write_spec(link='test_2')
        self.verify()
        self.cli('done', 'S-1')

    def test_content_change_without_version_bump(self):
        self.close()
        self.write_spec(change=' immediately')
        self.cli('next', code=1)
        self.assertIn('stale', self.cli('status'))
        self.cli('plan')
        self.assertEqual(self.steps()[0]['status'], 'todo')
        self.cli('start', 'S-1')
        self.cli('done', 'S-1', code=1)

    def test_reconcile_by_identity_and_remove_dependencies(self):
        self.close()
        self.write_spec(version=2, order=(3, 2, 1), after=False)
        self.cli('plan')
        steps = self.steps()
        self.assertEqual([s['id'] for s in steps], ['S-3', 'S-2', 'S-1'])
        self.assertEqual(steps[2]['status'], 'done')
        self.assertEqual(steps[1]['depends_on'], [])

    def test_regression_blocks_dependents(self):
        self.close()
        self.verify(failure=True)
        self.assertIn('regression', self.cli('status'))
        self.cli('start', 'S-2', code=1)
        self.assertIn('S-1', self.cli('next'))
        self.cli('start', 'S-1')
        self.verify()
        self.cli('done', 'S-1')
        self.close('S-2')

    def test_foreign_capability(self):
        self.close()
        self.write_spec(cap='orders')
        self.cli('next', code=1)
        self.cli('plan')
        self.assertEqual(self.steps()[0]['status'], 'todo')
        self.cli('start', 'S-1')
        self.cli('done', 'S-1', code=1)

    def test_dependency_rechecked_when_closing(self):
        self.close()
        self.cli('start', 'S-2')
        self.verify(failure=True)
        self.cli('done', 'S-2', code=1)
        self.cli('done', 'S-2', '--force', '--why', 'override', code=1)

    def test_projections_reject_changed_evidence(self):
        self.close()
        self.close('S-2')
        self.write_spec(link='test_other')
        self.cli('render')
        html = (self.root / 'graph.html').read_text(encoding='utf-8')
        payload = json.loads(html.split('id="payload"', 1)[1].split('>', 1)[1].split('</script>', 1)[0])
        self.assertTrue(payload['evidenceStale'])
        self.assertEqual(payload['plan']['done'], 0)
        self.assertEqual([b['bucket'] for b in payload['behaviours']], ['missing', 'implemented'])
        self.assertIn('stale evidence', self.cli('view'))

    def test_legacy_evidence_cannot_close_step(self):
        self.cli('start', 'S-1')
        path = self.root / 'results.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        del data['behaviours']['BEH-001']['fingerprint']
        path.write_text(json.dumps(data), encoding='utf-8')
        self.cli('done', 'S-1', code=1)

    def test_unrelated_completed_step_survives_amendment(self):
        self.write_spec(after=False)
        self.cli('plan')
        self.verify()
        self.close()
        self.close('S-2')
        self.write_spec(version=2, after=False, change=' immediately')
        self.cli('plan')
        self.assertEqual([s['status'] for s in self.steps()], ['todo', 'done'])

    def test_force_reason_survives_note(self):
        self.verify(failure=True)
        self.cli('start', 'S-1')
        self.cli('done', 'S-1', '--force', '--why', 'exception', '--note', 'details')
        self.assertEqual(self.steps()[0]['force_reason'], 'exception')
        self.assertEqual(self.steps()[0]['note'], 'details')
        self.assertIn('S-2', self.cli('next'))
        self.verify(failure=True)
        self.assertIn('S-1', self.cli('next'))
