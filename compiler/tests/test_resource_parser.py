"""Resource AST protocol corruption must fail before it can hide modifiers."""

import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from compiler import verify_resource_parser as verifier


def sample():
    source = b'fn f(t:Ticket +Live){}'
    def token(word, kind=1):
        at = source.index(word)
        return [kind, at, at + len(word)]
    raw = [3, [
        [[[1, 3, 4], [0, 1], None, 0]],
        [[[1, 5, 6], token(b'Ticket')]],
        [[0, 0]], [], [], []], [], [], [], [], [],
        [[token(b'Ticket'), [0, 1]]], [[token(b'+', 3), token(b'Live')]]]
    expected = dict(base=dict(aggregates=[], functions=[dict(name='f', params=[dict(name='t', type='Ticket')], result=None, body=[])]),
                    concepts=[], externals=[], type_uses=[dict(type='Ticket', byte_offset=7,
                    capabilities=[dict(operator='+', name='Live', byte_offset=14, name_byte_offset=15)])])
    return raw, source, expected


class ResourceParserTests(unittest.TestCase):
    def test_type_occurrence_and_modifier_are_observed(self):
        raw, source, expected = sample()
        verifier.check_tree(raw, source, expected)

    def test_identical_name_from_another_type_occurrence_is_rejected(self):
        raw, _, expected = sample()
        source = b'fn f(t:Ticket +Live)->Ticket +Live{}'
        start = source.index(b'Ticket', source.index(b'->'))
        operator = source.index(b'+', start)
        name = source.index(b'Live', operator)
        ty = [1, start, start + 6]
        raw[1][0][0][2] = ty
        raw[7].append([ty, [1, 1]])
        raw[8].append([[3, operator, operator + 1], [1, name, name + 4]])
        expected['base']['functions'][0]['result'] = 'Ticket'
        expected['type_uses'].append(dict(type='Ticket', byte_offset=start,
            capabilities=[dict(operator='+', name='Live', byte_offset=operator, name_byte_offset=name)]))
        verifier.check_tree(raw, source, expected)
        raw[8][0][1] = copy.deepcopy(raw[8][1][1])
        with self.assertRaisesRegex(ValueError, 'frozen'):
            verifier.check_tree(raw, source, expected)

    def test_capabilities_cannot_be_left_unreferenced(self):
        raw, source, _ = sample()
        raw[8].append(copy.deepcopy(raw[8][0]))
        with self.assertRaisesRegex(ValueError, 'unreferenced'):
            verifier.read_tree(raw, source)

    def test_a_type_occurrence_cannot_be_attached_twice(self):
        raw, source, _ = sample()
        raw[7].append(copy.deepcopy(raw[7][0]))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            verifier.read_tree(raw, source)

    def test_capabilities_must_attach_to_an_actual_type_site(self):
        raw, source, _ = sample()
        raw[7][0][0] = [1, 3, 4]
        with self.assertRaisesRegex(ValueError, 'type occurrence'):
            verifier.read_tree(raw, source)

    def test_range_counts_and_operator_tokens_are_strict(self):
        for mutate in (lambda r: r[7][0][1].__setitem__(1, True),
                       lambda r: r[8][0][0].__setitem__(0, True),
                       lambda r: r[7][0][1].__setitem__(1, 2)):
            raw, source, _ = sample()
            mutate(raw)
            with self.assertRaises(ValueError):
                verifier.read_tree(raw, source)

    def test_a_missing_resource_arena_cannot_be_an_old_tree(self):
        raw, source, _ = sample()
        with self.assertRaises(ValueError):
            verifier.read_tree(raw[:5], source)

    def test_frozen_tree_comparison_catches_erasure(self):
        raw, source, expected = sample()
        expected['type_uses'] = []
        with self.assertRaisesRegex(ValueError, 'frozen'):
            verifier.check_tree(raw, source, expected)

    def test_duplicate_fixture_name_cannot_hide_coverage(self):
        data = json.loads(verifier.FIXTURES.read_text(encoding='utf-8'))
        data['cases'][1]['name'] = data['cases'][0]['name']
        with patch.object(verifier, 'FIXTURES', SimpleNamespace(read_text=lambda **_: json.dumps(data))):
            with self.assertRaises(verifier.LexerFailure):
                verifier.fixtures()


if __name__ == '__main__':
    unittest.main()
