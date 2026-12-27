"""G5 instance ownership controls."""
import unittest
from compiler import verify_instance_flow as v


class InstanceFlowTests(unittest.TestCase):
    def test_all_cases_have_a_single_verdict(self):
        self.assertEqual(len(v.CASES), 98)
        self.assertFalse(v.ERRORS.keys() & v.VIEWS.keys())
        self.assertEqual(v.ERRORS.keys() | v.VIEWS.keys(), set(range(1, 99)))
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

    def test_reference_entry_and_projection_identity(self):
        self.assertEqual(v.REFERENCE_START, 39)
        self.assertEqual(v.CASES[23], v.CASES[38])
        self.assertEqual(v.packet(24, v.CASES[23])[0], 0)
        self.assertEqual(v.packet(39, v.CASES[38])[0], 2)
        self.assertEqual(v.ERRORS[24][:4], (None, None, 4, 10))
        self.assertEqual(v.VIEWS[39], v.ref(1, 0))
        self.assertEqual(v.VIEWS[44]['referent_depth'], 2)
        self.assertEqual(v.VIEWS[88], v.ref(0, 1, roots=3, depth=2))
        self.assertEqual(v.VIEWS[57]['shared'], 2)
        self.assertEqual(v.ERRORS[58][0], 'E2001')

    def test_borrow_conflicts_are_precise(self):
        failed = {i for i, row in v.ERRORS.items() if row[0] == 'E3006'}
        self.assertEqual(failed, {49, 50, 51, 55, 70, 94, 95})
        for index in failed:
            _, stage0, phase, code, f0 = v.ERRORS[index]
            self.assertEqual((phase, code, f0), (6, 11, stage0))
        self.assertEqual(v.VIEWS[56]['roots'], 2)
        self.assertEqual(v.VIEWS[93]['exclusive'], 1)

    def test_borrowed_owner_keeps_its_ticket(self):
        for index in (79, 82):
            self.assertEqual(v.packet(index, v.CASES[index - 1])[0], 3)
            self.assertEqual(v.VIEWS[index]['fresh'], 1)
            self.assertEqual(v.VIEWS[index]['consumed'], 1)
        self.assertEqual(v.ERRORS[80][0], 'E3002')
        self.assertEqual(v.ERRORS[81][0], 'E3001')
        self.assertEqual(v.ERRORS[83][0], 'E3002')

    def test_reference_scope_is_explicit(self):
        unsupported = {i for i, row in v.ERRORS.items()
                       if i >= v.REFERENCE_START and row[0] is None}
        self.assertEqual(unsupported, {62, 63, 64, 75, 96})
        for index in unsupported:
            self.assertEqual(v.ERRORS[index][3], 10)
