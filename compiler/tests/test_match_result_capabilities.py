import copy
import json
import unittest

from compiler import verify_match_result_capabilities as v


class MatchResultCapabilityProtocolTests(unittest.TestCase):
    def test_frozen_verdict_and_identity_observations_are_exact(self):
        for case in v.fixtures():
            value=case['expected']
            self.assertEqual(v.check(case,json.dumps(v.protocol.returned(value))),value)
            self.assertEqual(len(v.controls(case,value)),len(v.KEYS)+1)
            self.assertEqual(v.encode(case)[4:],case['source'].encode())
            at=int.from_bytes(v.encode(case)[:4],'little')
            self.assertTrue(case['source'][at:].startswith(case['focus']+'('))

    def test_strict_protocol_rejects_false_evidence(self):
        case=v.fixtures()[1]
        for key,value in [('rigid',True),('fresh',0.0),('input_code',True)]:
            bad=v.protocol.returned(copy.deepcopy(case['expected']));bad['value'][key]=value
            with self.assertRaises(ValueError):v.check(case,json.dumps(bad))
        for field in ['issued','consumed','capabilities_consumed']:
            bad=v.protocol.returned(copy.deepcopy(case['expected']));bad[field].append(0)
            with self.assertRaises(ValueError):v.check(case,json.dumps(bad))
        bad=v.protocol.returned(copy.deepcopy(case['expected']));del bad['value']['plan_code']
        with self.assertRaises(ValueError):v.check(case,json.dumps(bad))
        raw=json.dumps(v.protocol.returned(case['expected'])).replace('"rigid": 2','"rigid": 2, "rigid": 2')
        with self.assertRaises(ValueError):v.check(case,raw)

    def test_boundary_witness_is_required_on_every_accepted_result(self):
        for case in v.fixtures():
            if case['expected']['phase']==0:
                bad=copy.deepcopy(case['expected']);bad.update(input_code=0,plan_phase=0,plan_code=0)
                with self.assertRaises(ValueError):v.check(case,json.dumps(v.protocol.returned(bad)))


if __name__=='__main__':unittest.main()
