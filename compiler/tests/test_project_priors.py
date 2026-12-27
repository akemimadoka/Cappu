"""Frozen two-module and single-source A6 controls."""
import unittest

from compiler import verify_project_priors as priors


class ProjectPriors(unittest.TestCase):
    def test_single_sources_match_module_bodies(self):
        data = priors.fixtures()
        for case in data['cases']:
            with self.subTest(case=case['id']):
                # Only these fixed inputs are flattened. Never use this as a source translator.
                main = case['main'].removeprefix('import root::api as api;\n\n')
                self.assertNotEqual(main, case['main'])
                text = data['providers'][case['provider']] + '\n' + main.replace('api::', '')
                self.assertEqual(case['single'], text.replace('pub ', ''))

    def test_only_private_field_access_changes_with_module_boundary(self):
        cases = priors.fixtures()['cases']
        project = [c['project_outcome'] for c in cases]
        single = [c['single_outcome'] for c in cases]
        self.assertEqual(project[:4], [42, 43, 7, 19])
        self.assertEqual(single[:5], [42, 43, 7, 19, 19])
        self.assertEqual(project[4], 'main.cappu:5:12:E1012')
        for outcomes in (project, single):
            self.assertEqual([d.split(':')[-1] for d in outcomes[5:]], ['E3010', 'E3006', 'E3002', 'E3001'])

    def test_ledger_preserves_identity_and_module_qualification(self):
        project = priors.expected_result(7, True, True)
        single = priors.expected_result(7, True, False)
        self.assertEqual(project['consumed'], [1, 0])
        self.assertEqual(project['issued'][1], dict(id=1, type='api::Ticket', capabilities=['api::Live']))
        self.assertEqual(single['issued'][1], dict(id=1, type='Ticket', capabilities=['Live']))
        self.assertEqual(project['capabilities_consumed'],
                         [dict(resource=i, capability='api::Live') for i in (1, 0)])

    def test_contract_cannot_borrow_another_field(self):
        item = dict(name='first', borrows=[dict(kind='shared', param=0, source_path=[dict(i=1, k='field')])])
        with self.assertRaisesRegex(priors.protocol.ReferenceFailure, 'x field'):
            priors.check_api('borrow', [item])

    def test_contract_cannot_drop_the_ticket(self):
        rows = [dict(name='Ticket'), dict(name='Live', linear=True), dict(name='issue'),
                dict(name='relay', ownership=[]), dict(name='release', ownership=[])]
        with self.assertRaisesRegex(priors.protocol.ReferenceFailure, 'same ticket'):
            priors.check_api('ticket', rows)

    def test_layout_cannot_grant_private_field_access(self):
        with self.assertRaisesRegex(priors.protocol.ReferenceFailure, 'private field'):
            priors.check_api('privacy', [dict(name='Box', fields=[dict(visibility='pub')])])
