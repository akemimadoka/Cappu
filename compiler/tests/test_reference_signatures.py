"""Corrupt observations must not pass the reference syntax/signature contract."""
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from compiler import verify_reference_signatures as v


class ReferenceSignatures(unittest.TestCase):
    def test_extensionless_binaries_do_not_replace_driver_directories(self):
        def build(command, **kwargs):
            binary = command[command.index('-o') + 1]
            binary.write_bytes(b'program')

        with TemporaryDirectory() as tmp:
            recorder = Mock(directory=Path(tmp))
            recorder.run.side_effect = build
            with patch.object(v, 'os', name='posix'), patch.object(v, 'fixtures', return_value=[]):
                v.accept(recorder, None, None, {})
            copies = list((Path(tmp) / 'reference-signatures' / 'standalone').iterdir())
            self.assertEqual(len(copies), 3)
            self.assertTrue(all(not f.suffix and f.read_bytes() == b'program' for f in copies))

    def test_signature_modes_positions_and_caps_are_not_erased(self):
        for case in v.fixtures():
            if 'uses' not in case['expected']:
                continue
            uses = case['expected']['uses']
            data = dict(count=len(uses), **{f'u{i}': uses[i] if i < len(uses) else v.ZERO for i in range(4)})
            output = dict(data={'Some': data}, error={'None': True})
            v.check(case, json.dumps(v.protocol.returned(output)))
            for field in ('kind', 'index', 'at', 'reference', 'borrow', 'mutable', 'caps', 'c0', 'c1'):
                bad = copy.deepcopy(output)
                bad['data']['Some']['u0'][field] += 1
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(v.protocol.returned(bad)))
            bad = copy.deepcopy(output)
            bad['data']['Some']['count'] = True
            with self.assertRaises(ValueError):
                v.check(case, json.dumps(v.protocol.returned(bad)))

    def test_diagnostic_phase_code_and_position_are_exact(self):
        for case in v.fixtures():
            e = case['expected'].get('diagnostic')
            if e is None:
                continue
            diagnostic = dict(phase=e['phase'], code=e['code'], position=v.position(case['source'].encode(), e['byte_offset']))
            output = dict(data={'None': True}, error={'Some': diagnostic})
            v.check(case, json.dumps(v.protocol.returned(output)))
            for change in [lambda d: d.update(phase=d['phase'] + 1),
                           lambda d: d.update(code=d['code'] + 1),
                           lambda d: d['position'].update(byte_offset=d['position']['byte_offset'] + 1)]:
                bad = copy.deepcopy(output)
                change(bad['error']['Some'])
                with self.assertRaises(ValueError):
                    v.check(case, json.dumps(v.protocol.returned(bad)))

    def test_ast_reference_arena_preserves_base_borrow_and_mutability(self):
        case = v.fixtures()[0]
        raw = [8] + [[] for _ in range(21)]
        raw[1] = [[], [[[1, 0, 1], r[0]] for r in case['expected']['references']], [], [], [], []]
        raw[21] = copy.deepcopy(case['expected']['references'])
        v.check_ast(case, raw)
        for change in [lambda d: d.__setitem__(0, 7),
                       lambda d: d[21][0].__setitem__(3, [3, 0, 1]),
                       lambda d: d[21][0].pop(),
                       lambda d: d[21].pop(),
                       lambda d: d[21][1].__setitem__(2, None),
                       lambda d: d[21][0][1].__setitem__(1, d[21][0][1][1] + 1),
                       lambda d: d[1][1].pop()]:
            bad = copy.deepcopy(raw)
            change(bad)
            with self.assertRaises(ValueError):
                v.check_ast(case, bad)
