"""G5 instance ownership controls."""
import unittest
from compiler import verify_instance_flow as v


class InstanceFlowTests(unittest.TestCase):
    def test_all_cases_have_a_single_verdict(self):
        self.assertEqual(len(v.CASES), 38)
        self.assertFalse(v.ERRORS.keys() & v.VIEWS.keys())
        self.assertEqual(v.ERRORS.keys() | v.VIEWS.keys(), set(range(1, 39)))
        for index, source in enumerate(v.CASES, 1):
            observed = v.expected(index, source.encode())['value']
            self.assertTrue(observed['closed'])
            self.assertEqual('Some' in observed['error'], index in v.ERRORS)
            self.assertEqual('Some' in observed['view'], index in v.VIEWS)

    def test_same_ticket_source_requires_separate_grant(self):
        granted = v.packet(13, v.CASES[12])
        denied = v.packet(34, v.CASES[33])
        self.assertEqual(granted[1:], denied[1:])
        self.assertEqual((granted[0], denied[0]), (1, 0))
        self.assertEqual(v.ERRORS[34][:4], (None, None, 9, 5))

    def test_swapped_routes_require_the_original_identities(self):
        self.assertEqual(v.VIEWS[17]['crossed'], 2)
        self.assertEqual(v.ERRORS[18][0], 'E3004')
        self.assertEqual(v.ERRORS[19][0], 'E2009')
        self.assertEqual(v.VIEWS[28]['fresh'], 2)
        self.assertEqual(v.VIEWS[33], v.view())
