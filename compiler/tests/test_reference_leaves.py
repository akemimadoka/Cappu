"""The A4c-R4c per-leaf reference result observer must stay tied to its frozen Stage 0 priors."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from compiler import verify_reference_leaves as v


class ReferenceLeaves(unittest.TestCase):
    def doc(self):
        return json.loads(v.FIXTURES.read_text(encoding='utf-8'))

    def test_outcomes_cover_runs_and_each_diagnostic(self):
        cases = v.fixtures()
        codes = [c['expected']['stage0']['code'] for c in cases if c['expected']['status'] == 'rejected']
        self.assertGreaterEqual(sum(c['expected']['status'] == 'ok' for c in cases), 15)
        for code in ('E3006', 'E3010', 'E2010', 'E3001', 'E0002'):
            self.assertIn(code, codes)

    def test_checker_refusal_must_match_stage0_position(self):
        doc = self.doc()
        case = next(c for c in doc['cases'] if c['expected']['status'] == 'rejected'
                    and c['expected']['stage0']['code'] == 'E3010')
        case['expected']['f0']['column'] += 1
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_signature_refusal_must_keep_its_code(self):
        doc = self.doc()
        case = next(c for c in doc['cases'] if c['expected']['status'] == 'rejected'
                    and c['expected']['stage0']['code'] == 'E2010')
        case['expected']['f0']['code'] = 10
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_nested_borrow_is_a_scope_refusal_not_a_loan_conflict(self):
        doc = self.doc()
        case = next(c for c in doc['cases'] if c['expected'].get('stage0', {}).get('code') == 'E0002')
        case['expected']['f0']['code'] = 11
        with self.assertRaises(v.native.protocol.ReferenceFailure):
            v.validate(doc)

    def test_unexecuted_check_stays_incomplete(self):
        def stop(*args, **kwargs):
            raise RuntimeError('stopped')
        with tempfile.TemporaryDirectory() as folder:
            result = {}
            with self.assertRaises(RuntimeError):
                v.accept(SimpleNamespace(directory=Path(folder), run=stop), Path('missing'), 'missing', result)
            self.assertEqual(result['status'], 'incomplete')
            self.assertIs(result['reference_leaves_verified'], False)


if __name__ == '__main__':
    unittest.main()
