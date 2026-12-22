"""Regression tests for compound archive filters. No network or provider credentials."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import ai_analysis
import ai_filters
import ai_planner
import cloudflare_ai as ai
import mcp_analytics as analytics
from test_remote_mcp import sample


QUESTION='dammi i prossimi incontri nei principali 6 campionati in cui i tiri in porta fatti dalla squadra di casa sono sopra la media e i tiri in porta subiti dalla squadra trasferta sono sopra la media'
RULES=[['home','shots-on-target','gt','avg'],['away','shots-on-target-conceded','gt','avg']]


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(analytics,'_current',None))
        self.now=datetime(2026,12,22,10,tzinfo=timezone.utc)
        self.enterContext(patch.object(ai_filters,'datetime')).now.return_value=self.now
        self.snapshot=sample()
        archive=analytics.archive_for(self.snapshot)
        self.archive=archive
        scope=('Serie A','2026/2027')
        self.rows=archive.teams[scope]=[]
        for n in range(6):
            for team,venue,value in [('Roma','home',6),('Lazio','away',6),('Milan','home',2),
                                     ('Inter','away',2),('Roma','away',0),('Lazio','home',0)]:
                self.rows.append(dict(team=team,venue=venue,date=f'2026-12-0{n+1}',
                    stats={'shots-on-target':value,'shots-on-target-conceded':value,'goals':0}))
        self.matches=archive.calendar=[dict(league=scope[0],season=scope[1],date='2026-12-23',
            home=h,away=a) for h,a in [('Roma','Lazio'),('Roma','Inter'),('Milan','Lazio')]]
        archive.teams['Superliga',scope[1]]=[dict(r) for r in self.rows]
        self.matches.append(dict(self.matches[0],league='Superliga'))

    def report(self,**changes):
        data=dict(question='Analisi',topic='matchups',league='top6',conditions=RULES)
        return ai_analysis.analyze({**data,**changes},self.snapshot)

    def test_exact_question_and_local_result(self):
        result=ai_analysis.analyze(dict(question=QUESTION,league='all'),self.snapshot)
        self.assertEqual(result['rows'],[['2026-12-23','Serie A','Roma','Lazio',6,2.6667,6,6,2.6667,6]])
        self.assertEqual(result['rows'],self.report()['rows'])
        self.assertEqual(result['detail']['rows'][0][3:],[3,3,1,0,0])
        self.assertEqual(len(self.report(logic='any')['rows']),3)
        self.assertEqual(len(self.report(league='all')['rows']),2)
        self.assertEqual(len(self.report(team='Inter')['rows']),0)

    def test_missing_coverage_zeros_equalities_numeric_and_dates(self):
        explicit=ai_analysis.fixture_conditions('Prossime partite con almeno 4,5 tiri in porta in casa e xGA fuori casa < 1.2')
        self.assertEqual(explicit['conditions'],[['home','shots-on-target','gte',4.5],['away','xga','lt',1.2]])
        self.assertIsNone(ai_analysis.fixture_conditions('Prossime partite con un attacco forte'))
        self.assertFalse(self.report(conditions=[['home','goals','gt','avg']])['rows'])
        self.assertEqual(len(self.report(conditions=[['home','goals','gte',0]])['rows']),3)
        self.assertEqual(len(self.report(conditions=[['home','shots-on-target','lt',2.1]])['rows']),1)
        self.rows[-5]['stats']['shots-on-target-conceded']=None
        self.assertEqual(self.report()['rows'][0][-1],5)
        self.assertEqual(self.report(last_n=5)['rows'],[])
        self.assertEqual(self.report(last_n=5,min_matches=4)['rows'][0][-1],4)
        self.matches.extend([dict(self.matches[0],date='2026-12-22',kickoff=kick)
                             for kick in [None,'2026-12-22T09:00:00+00:00']])
        self.matches.append(dict(self.matches[0],date='2026-12-29'))
        self.assertEqual(self.report()['detail']['rows'][0][3:],[4,3,1,0,1])
        self.assertEqual(len(self.report(days=8)['rows']),2)

    def test_filter_before_limit_and_no_future_result(self):
        self.matches[:0]=[dict(self.matches[1]) for _ in range(30)]
        self.rows.append(dict(self.rows[2],date='2026-12-23',stats={'shots-on-target':10000}))
        result=self.report()
        self.assertEqual(len(result['rows']),1)
        self.assertEqual(result['rows'][0][5],2.6667)

    def test_model_plan_validation_and_multi_metric_rank(self):
        def parse(**changes):
            row=dict(topic='matchups',conditions=RULES,leagues=['top6'])
            return ai_planner.parse(json.dumps({'reads':[{**row,**changes}]}))
        for bad in (dict(conditions=[]),dict(conditions=RULES*3),dict(days=32),dict(logic='xor'),
                    dict(conditions=[['home','goals','gt',True]]),dict(topic='forecast'),
                    dict(conditions=[['home','secret','gt',1]]),dict(conditions=[['away','goals','gt','sql']])):
            with self.assertRaises(ai_planner.InvalidPlan):
                parse(**bad)
        report,=ai_planner.run(parse(),{},self.snapshot)
        self.assertEqual(report['rows'],self.report()['rows'])
        read=parse(topic='ranking',metric='goals',venue='home',basis='mean',
                   conditions=[['team','shots-on-target','gt','avg'],['team','goals','lte',0]])
        rank,=ai_planner.run(read,{},self.snapshot)
        self.assertEqual([r[0] for r in rank['rows']],['Roma'])

    def test_one_call_and_no_quota_for_empty_filters(self):
        with (patch.object(ai,'credentials',return_value=('x','y')),
              patch.object(ai,'reserve',return_value={'state':'reserved','ticket':4}) as reserve,
              patch.object(ai.web_auth,'query',return_value=True) as finish,
              patch.object(ai,'complete',return_value='Test') as llm):
            data=dict(model='qwen',question=QUESTION)
            response=ai.assistance('demo',data,self.snapshot)
            self.assertEqual(response['explanation']['calls'],1)
            self.assertEqual(response['explanation']['state'],'done')
            llm.assert_called_once()
            self.assertIn('Lazio',llm.call_args.args[2][1]['content'])
            reserve.return_value={'state':'cached','answer':finish.call_args.args[1][-1]}
            self.assertEqual(ai.assistance('demo',data,self.snapshot)['explanation']['state'],'cached')
            self.matches.clear()
            self.assertEqual(ai.assistance('demo',data,self.snapshot)['explanation']['state'],'empty')
            self.assertEqual(reserve.call_count,2)
            llm.assert_called_once()
