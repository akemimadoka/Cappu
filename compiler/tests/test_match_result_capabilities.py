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

    def test_plan_outcome_is_part_of_every_accepted_result(self):
        # Accepted results plan in whole, operand and condition positions
        # (B31-B36); a fixture whose plan fails keeps that outcome. Flipping
        # either outcome must not pass.
        planned=0
        for case in v.fixtures():
            if case['expected']['phase']==0:
                bad=copy.deepcopy(case['expected'])
                if bad['plan_code']==0:planned+=1;bad.update(plan_phase=10,plan_code=10,plan_at=1)
                else:bad.update(plan_phase=0,plan_code=0,plan_at=0)
                with self.assertRaises(ValueError):v.check(case,json.dumps(v.protocol.returned(bad)))
        self.assertTrue(planned)


if __name__=='__main__':unittest.main()
