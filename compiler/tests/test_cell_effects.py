import copy
import unittest
from compiler import verify_cell_effects as q

def row(**values):return {k:values.get(k,0) for k in 'abcdefghij'}

def observation():
    rows=[row(a=5,b=0,c=0,d=4),row(a=3,b=0,d=1,e=0,f=4,j=0),
          row(a=2,b=0,c=0,d=1),row(a=1,b=1,c=0,d=0,g=0,h=1)]
    return dict(phase=0,code=0,at=0,count=len(rows),**{f'r{i}':rows[i] if i<len(rows) else row() for i in range(q.CAP)})

class CellEffectProtocolTests(unittest.TestCase):
    def test_copy_or_refinement_site_rejects_an_extra_effect(self):
        case=dict(id='negative-copy',source='main',queries=[dict(site=dict(kind='entry',function='main'),effects=[])])
        seen=dict(sites=[dict(kind=1,id=0,function='main',at=0,boundary=0,effects=[])])
        q.compare(case,seen)
        seen['sites'][0]['effects']=[dict(kind='move',cell=dict(kind='parameter',function='main',name='main',path=[]))]
        with self.assertRaises(ValueError):q.compare(case,seen)

    def test_bad_counts_and_failed_phase_zero_reports_are_rejected(self):
        for field,value in [('count',True),('count',q.CAP+1),('count',0),('phase',False),('code',3)]:
            bad=observation();bad[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):q.decode('main',bad)

    def test_effects_must_stay_in_the_same_function_and_real_cell_arena(self):
        valid=observation();q.decode('main',valid)
        for cell in [1,1000000]:
            bad=copy.deepcopy(valid);bad['r2']['c']=cell
            with self.assertRaises(ValueError):q.decode('main',bad)
        bad=copy.deepcopy(valid);bad['r3']['d']=1
        with self.assertRaises(ValueError):q.decode('main',bad)

    def test_every_effect_belongs_to_exactly_one_publication_group(self):
        bad=observation();bad['r3']['h']=0
        with self.assertRaises(ValueError):q.decode('main',bad)
        bad=observation();bad['count']=5;bad['r4']=dict(bad['r3'],b=2)
        with self.assertRaises(ValueError):q.decode('main',bad)

    def test_missing_rows_and_nonzero_padding_cannot_hide_effects(self):
        bad=observation();bad.pop('r511')
        with self.assertRaises(ValueError):q.decode('main',bad)
        bad=observation();bad['r511']['a']=1
        with self.assertRaises(ValueError):q.decode('main',bad)
        bad=observation();bad['r2']['d']=True
        with self.assertRaises(ValueError):q.decode('main',bad)

    def test_query_mutations_are_required_to_fail_the_oracle(self):
        observed=q.decode('main',observation())
        case=dict(id='entry',source='main',queries=[dict(site=dict(kind='entry',function='main'),
            effects=[dict(kind='init',cell=dict(kind='parameter',function='main',name='main',path=[]))])])
        self.assertEqual(q.mutation_controls(case,observed),1)

    def test_rejected_query_must_not_publish_an_owner_or_effect_rows(self):
        case=dict(source='main',unsupported=dict(phase=2,code=10,at=dict(text='main')))
        valid=dict(phase=2,code=10,at=0,count=0,**{f'r{i}':row() for i in range(q.CAP)})
        q.decode_rejection(case,valid)
        for field,value in [('phase',0),('code',1),('at',1),('count',1),('phase',True)]:
            bad=copy.deepcopy(valid);bad[field]=value
            with self.subTest(field=field,value=value),self.assertRaises(ValueError):q.decode_rejection(case,bad)
        for field,value in [('a',1),('a',False)]:
            bad=copy.deepcopy(valid);bad['r511'][field]=value
            with self.assertRaises(ValueError):q.decode_rejection(case,bad)
        bad=copy.deepcopy(valid);bad.pop('r511')
        with self.assertRaises(ValueError):q.decode_rejection(case,bad)

    def test_empty_projected_oracle_mutates_its_selected_cell(self):
        case=dict(id='selected-empty',source='main',queries=[dict(
            site=dict(kind='entry',function='main'),effects=[],
            project_cells=[dict(kind='parameter',name='main')])])
        observed=dict(sites=[dict(kind=1,id=0,function='main',effects=[]),
            dict(kind=2,id=0,function='main',effects=[dict(kind='init',
                cell=dict(kind='parameter',function='main',path=[],name='other'))])])
        self.assertEqual(q.mutation_controls(case,observed),1)

    def test_nested_source_effects_do_not_claim_user_execution(self):
        case=q.fixtures()[-1]
        self.assertEqual(case['id'],'C4118')
        self.assertNotIn('unsupported',case)
        self.assertNotIn('events',case)
        self.assertEqual(case['planned_events'],[7,25,23])
        self.assertTrue(case['source_runtime'].startswith('not-supported-by-Stage0'))
        self.assertEqual(len(case['queries']),4)

if __name__=='__main__':unittest.main()
