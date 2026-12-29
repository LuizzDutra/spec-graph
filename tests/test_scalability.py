import sys
import tempfile
import tracemalloc
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import spec_link
import spec_verify


class CountedCases(list):
    def __iter__(self):
        self.passes += 1
        return super().__iter__()

    passes = 0


class ScalabilityTests(unittest.TestCase):
    def test_suggestions_match_exhaustive_search(self):
        ids = ['a.py::test_refund_item', 'b.py::test_refund_item', 'a.py::test_cart_item',
               'c.py::test_refund_item[x]', 'a.py::test_cart_item']
        ids.extend(f'z.py::test_unrelated_{i}' for i in range(500))
        spec = SimpleNamespace(data={'behaviours': [
            {'id': 'BEH-001', 'title': 'refund item', 'tests': ['test_refund_item']},
            {'id': 'BEH-002', 'title': 'cart refund', 'tests': ['test_cart_item'],
             'refs': [{'path': 'b.py', 'symbol': 'test_refund_item'}]},
            {'id': 'BEH-003', 'title': 'unrelated'},
        ]})
        visits = []

        def exhaustive(index, words):
            return [tid for tid, tokens in index.words.items() if tokens & words]

        def counted(index, words):
            matches = candidates(index, words)
            visits.append(len(matches))
            return matches

        candidates = spec_link.SuggestionIndex.candidates
        for threshold in (0, 0.6, 1):
            with patch.object(spec_link.SuggestionIndex, 'candidates', exhaustive):
                expected = spec_link.suggestions_for(spec, ids, threshold, True, 1)
            with patch.object(spec_link.SuggestionIndex, 'candidates', counted):
                actual = spec_link.suggestions_for(spec, ids[::-1], threshold, True, 1)
            self.assertEqual(actual, expected)
            self.assertEqual(visits[-3:], [4, 4, 500])
            self.assertTrue(actual['BEH-001']['ambiguous'])
            self.assertEqual(len(actual['BEH-003']['suggestions']), 500)

    def test_suggestions_skip_fully_linked(self):
        spec = SimpleNamespace(data={'behaviours': [{'id': 'BEH-001', 'tests': ['test_cart']}]})
        with patch.object(spec_link, 'test_tokens', side_effect=AssertionError):
            self.assertEqual(spec_link.suggestions_for(spec, ['a.py::test_cart'], 0.6, False, 1), {})

    def test_junit_fields_and_malformed_tail(self):
        xml = '''<testsuites><testsuite><testsuite>
        <testcase classname="Cart" name="add" time="0.25">
          <skipped/><error message="error"/><failure message="first"/><failure message="last"/>
        </testcase><testcase name="add"><error/></testcase>
        </testsuite><testcase><skipped/></testcase>
        <testcase><properties><failure/></properties></testcase>
        </testsuite></testsuites>'''
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'junit.xml'
            path.write_text(xml)
            self.assertEqual(spec_verify.junit_tests(path), [
                dict(classname='Cart', name='add', time=0.25, ok=False, skipped=False, message='first'),
                dict(classname='', name='add', time=0, ok=False, skipped=False, message=''),
                dict(classname='', name='', time=0, ok=False, skipped=True, message=''),
                dict(classname='', name='', time=0, ok=True, skipped=False, message=''),
            ])
            path.write_text(xml + '<broken>')
            with self.assertRaises(ET.ParseError):
                spec_verify.junit_tests(path)
            path.write_text('<testcase time="bad"/>')
            with self.assertRaises(ValueError):
                spec_verify.junit_tests(path)

    def test_junit_discards_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'junit.xml'
            case = '<testcase><system-out>' + 'x' * 32768 + '</system-out></testcase>'
            path.write_text('<testsuite>' + case * 128 + '</testsuite>')
            if tracemalloc.is_tracing():
                self.skipTest('requires an isolated allocation peak')
            tracemalloc.start()
            try:
                cases = spec_verify.junit_tests(path)
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
            self.assertEqual(len(cases), 128)
            self.assertLess(peak, path.stat().st_size // 2)

    def test_evidence_matches_scan_in_one_pass(self):
        token = 'test_BEH_001[param::x]'
        node = f'tests/cart.py::Cart::{token}'
        behaviours = [
            {'id': 'BEH-001', 'tests': [node, token, 'test_shared', 'test_missing']},
            {'id': 'BEH-002', 'tests': [node, 'tests/other.py::test_shared']},
            {'id': 'BEH-003', 'tests': ['test_shared']},
        ] + [{'id': f'BEH-{i:03}'} for i in range(4, 16)]
        inputs = [('tests.cart.Cart', token), ('tests.other', 'test_shared'),
                  ('tests.cart.Cart', token), ('tests.cart', 'test_shared'),
                  ('tests.cart', 'test_BEH015'), ('tests.cart', 'test_unlinked')]
        cases = [dict(classname=cls, name=name, ok=i > 1, skipped=i == 1, time=i)
                 for i, (cls, name) in enumerate(inputs)]
        for allow_tokens in (False, True):
            expected_cases = [c.copy() for c in cases]
            expected = [spec_verify.evidence(b, expected_cases, allow_tokens) for b in behaviours]
            actual_cases = CountedCases(c.copy() for c in cases)
            actual = list(spec_verify.evidence_rows(behaviours, actual_cases, allow_tokens))
            self.assertEqual(actual, expected)
            self.assertEqual(actual_cases, expected_cases)
            self.assertEqual(actual_cases.passes, 1)
