"""Assistant regression tests. No external service credentials are used."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

from starlette.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import ai_analysis
import cloudflare_ai as ai
import mcp_analytics
import webapp
from test_remote_mcp import sample
from dashboard_test_client import dashboard_client

ORIGIN='https://testserver'
ASK='/api/ai/ask'
QUERY={'question':'Confronta Roma e Lazio sui tiri in porta','league':'Serie A','model':'qwen'}
TOKEN='a'*32
CREDS=('b'*32,TOKEN)


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(mcp_analytics,'_current',None))
        self.snapshot=sample()

    def test_all_topics_use_local_queries(self):
        used=set()
        for topic in ai_analysis.TOPICS:
            data={**QUERY,'topic':topic,'player':'Rossi' if topic=='player' else ''}
            if topic in ('ranking','scorers'):
                data.update(question='Classifica gol')
            with self.subTest(topic=topic):
                result=ai_analysis.analyze(data,self.snapshot)
                self.assertEqual(result['revision'],123)
                self.assertTrue(all(len(r)==len(result['columns']) for r in result['rows']))
                used.add(result['tool'])
        self.assertEqual(len(used),16)

    def test_compound_player_name_and_rankings(self):
        self.snapshot['players'][0]['name']='Kylian Mbappé-Lottin'
        for q in ['Quanti gol ha fatto Mbappe?', 'Quanti gol ha fatto Mbappé?']:
            res=ai_analysis.analyze({**QUERY,'question':q},self.snapshot)
            self.assertEqual(res['tool'],'get_player_stats')
            self.assertEqual(res['rows'][0][1],1)
        team=ai_analysis.analyze({**QUERY,'question':'Quali squadre hanno fatto più tiri in porta?'},self.snapshot)
        self.assertEqual(team['rows'],[['Roma',0,0,1,1]])
        player=ai_analysis.analyze({**QUERY,'question':'Classifica dei giocatori per gol'},self.snapshot)
        self.assertIn('Mbappé-Lottin',player['rows'][0][0])

    def test_question_and_missing_values(self):
        report=ai_analysis.analyze(QUERY,self.snapshot)
        self.assertEqual(report['tool'],'compare_teams')
        self.assertEqual(report['columns'][1::2],['Roma','Lazio'])
        self.assertIn(['Tiri in porta',0,1,None,0],report['rows'])
        for question,expected in [('Quanti gol ha fatto Rossi?','get_player_stats'),
                                  ('Come cambia la Roma tra casa e trasferta?', 'get_home_away_stats'),
                                  ('Come va la forma della Roma nelle ultime 5?', 'get_recent_form')]:
            r=ai_analysis.analyze({**QUERY,'question':question},self.snapshot)
            self.assertEqual(r['tool'],expected)
        for override in ({'question':'Fuori catalogo'},{'question':'Roma nelle ultime 7'},{'last_n':-5},
                         {'topic':'unavailable'},{'sql':'select'},{'question':'x'*361}):
            with self.assertRaises(mcp_analytics.SelectionError):
                ai_analysis.analyze({**QUERY,**override},self.snapshot)

    def test_authenticated_ai_api_works_without_credentials(self):
        with (dashboard_client(webapp.app) as client,patch.object(webapp.cloud_store.SNAPSHOTS,'get',return_value=self.snapshot),
              patch.object(ai,'credentials',return_value=None),patch.object(ai,'complete') as llm):
            self.assertEqual(client.get('/api/ai/options').json()['usage']['state'],'offline')
            res=client.post(ASK,json=QUERY)
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json()['explanation']['state'],'offline')
            self.assertIn('no-store',res.headers['cache-control'])
            self.assertEqual(client.post(ASK,json={**QUERY,'model':'other'}).status_code,400)
            self.assertEqual(client.post(ASK,json={**QUERY,'question':'x'*4100}).status_code,413)
            self.assertEqual(client.post(ASK+'?x=1',json=QUERY).status_code,400)
            with patch.dict(os.environ,FOOTBALL_PREMIUM_MODE='closed'):
                self.assertEqual(client.post(ASK,json=QUERY).status_code,403)
            llm.assert_not_called()

    def test_across_leagues_player_rankings_and_identical_surnames(self):
        s=self.snapshot
        s['teams'].append(dict(s['teams'][0],league='La Liga',id=10,team='Real Madrid',fixture='b'))
        s['players'].append(dict(s['players'][0],name='Kylian Mbappé-Lottin',id=10,team='Real Madrid',
                                 fixture='b',league='La Liga',stats={'goals':3,'xg':2.1},minutes=90))
        s['players'].append(dict(s['players'][0],name='Ethan Mbappé',team='Lazio',id=15,stats={'goals':0}))
        groups=ai_analysis.catalog(s)
        self.assertEqual(len(groups),2)
        with self.assertRaisesRegex(mcp_analytics.SelectionError,'suggerimenti'):
            ai_analysis.analyze(dict(question='Quanto ha segnato Mbappe?'),s)
        comparison=ai_analysis.analyze(dict(question='Confronta Kylian Mbappe e Rossi per 90 minuti'),s)
        self.assertEqual(comparison['tool'],'compare_players')
        self.assertEqual(comparison['rows'][0],['Gol',3,1,2,1])
        res=ai_analysis.analyze(dict(question='Quali calciatori segnano di più ogni 90 minuti?',league='all'),s)
        self.assertEqual([row[5] for row in res['rows']],[3,2,0])
        by_lg=ai_analysis.analyze(dict(question='Classifica dei giocatori per xG',league='all'),s)
        self.assertEqual(len(by_lg['rows']),1)
        self.assertEqual([r[3] for r in by_lg['detail']['rows']],[1,0])
        for g in groups:
            for name,team,key in g['players']:
                report=ai_analysis.analyze(dict(question='Profilo',player=key),s)
                self.assertEqual(report['title'],name+' · '+team)

    def test_selected_reads_with_paired_metrics_and_league_filter(self):
        self.snapshot['players'][0]['stats']['xg']=0.4
        read=dict(topic='scorers',metric='xg',secondary='goals',leagues=['Serie A'],basis='per90')
        plan=ai.ai_planner.parse('```json\n'+json.dumps({'reads':[read]})+'\n```')
        report,=ai.ai_planner.run(plan,{},self.snapshot)
        self.assertEqual(report['rows'][0][5:],[0.8,45,2,1,-1.2,1])

    def test_no_inference_without_permission(self):
        with (TestClient(webapp.app,base_url=ORIGIN) as client,patch.object(webapp.web_auth,'site',return_value=(None,ORIGIN,'test')),
              patch.object(webapp.web_auth,'query',return_value=403) as db,patch.object(webapp.web_ai,'build') as build):
            client.cookies.set('test','a'*43)
            self.assertEqual(client.post(ASK,json=QUERY).status_code,403)
            db.assert_not_called()
            self.assertEqual(client.post(ASK,json=QUERY,headers={'origin':ORIGIN}).status_code,403)
            self.assertEqual(db.call_args.args[1][-1],'premium')
            build.assert_not_called()


class WorkersTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(mcp_analytics,'_current',None))
        self.snapshot=sample()
        self.enterContext(patch.object(ai,'credentials',return_value=CREDS))
        self.db=self.enterContext(patch.object(ai.web_auth,'query'))
        self.llm=self.enterContext(patch.object(ai,'complete'))
        self.plan={'reads':[dict(topic='player',player='Rossi')]}
        self.llm.side_effect=self.generate

    def generate(self,config,model,chat,**kwargs):
        if kwargs.get('planning'):
            kwargs['usage'].update(prompt_tokens=480,completion_tokens=65)
            return json.dumps(self.plan)
        return 'Commento'

    def ask(self,question='Come incide nel gioco?',model='glm',**filters):
        return ai.assistance('session',dict(model=model,question=question,**filters),self.snapshot)

    def reserve(self):
        self.db.side_effect=[dict(state='reserved',ticket=2,remaining=4),True]

    def test_limits_and_fail_closed(self):
        for state in ('limit','busy','denied','unknown'):
            self.db.return_value=dict(state=state)
            self.assertEqual(self.ask()['explanation']['state'],'unavailable' if state=='unknown' else state)
        self.db.side_effect=RuntimeError('sensitive')
        self.assertEqual(self.ask()['explanation']['state'],'unavailable')
        self.llm.assert_not_called()

    def test_no_external_private_content(self):
        for model,q in [('local','Roma'),('glm','Email test@example.org'),('qwen','secret'),
                        ('glm','Infortuni della Roma'),('glm','Quote storiche della Roma')]:
            self.ask(q,model)
        self.llm.assert_not_called()
        self.db.assert_not_called()

    def test_model_selects_reads_before_any_keyword_routing_and_cache_replays(self):
        self.reserve()
        self.snapshot['extra']='MUST NOT LEAVE'
        self.plan['reads'].append(dict(topic='form',team='Roma',last_n=7))
        with patch.object(ai_analysis,'infer_topic',side_effect=AssertionError('keyword routing')):
            data=self.ask()
        self.assertEqual(data['report']['tool'],'get_player_stats')
        self.assertEqual(data['additional'][0]['tool'],'get_recent_form')
        self.assertEqual(data['explanation']['answer'],'Commento')
        self.assertNotIn('ticket',data['explanation'])
        self.assertEqual(self.llm.call_count,2)
        first,last=self.llm.call_args_list
        self.assertTrue(first.kwargs['planning'])
        self.assertNotIn('Rossi',str(first.args[2]))
        self.assertIn('Rossi',str(last.args[2]))
        self.assertNotIn('MUST NOT LEAVE',str(self.llm.call_args_list))
        self.assertNotIn('session',str(self.llm.call_args_list))
        self.assertEqual(len(json.loads(last.args[2][1]['content'])['tables']),2)
        stored=self.db.call_args.args[1][-1]
        self.assertNotIn('Come incide',stored)
        self.db.side_effect=[dict(state='cached',answer=stored)]
        again=self.ask()
        self.assertEqual(again['explanation']['state'],'cached')
        self.assertEqual(again['report'],data['report'])
        self.assertEqual(again['explanation']['calls'],0)
        self.assertEqual(self.llm.call_count,2)

    def test_invalid_plan_no_execution(self):
        for read in [{'topic':'sql'},{'topic':'player','url':'other'},{'topic':'team','sql':'select'},
                     {'topic':'team','last_n':2000},{'topic':'team','ascending':'yes'},
                     {'topic':'odds'},{'topic':'availability'},{'topic':'auto'}]:
            self.reserve()
            self.plan={'reads':[read]}
            self.assertEqual(self.ask()['explanation']['reason'],'plan')
            self.assertEqual(self.db.call_args.args[1],['session',2,None])
        self.assertEqual(self.llm.call_count,8)

    def test_empty_missing_and_ambiguity(self):
        self.reserve()
        self.plan=dict(reads=[dict(topic='scorers',metric='xa')])
        self.assertEqual(self.ask()['explanation']['state'],'empty')
        self.reserve()
        self.plan=dict(clarify='Quale stagione?')
        self.assertEqual(self.ask()['explanation']['state'],'clarify')
        self.assertEqual(self.llm.call_count,2)

    def test_failure_no_retries(self):
        self.reserve()
        self.llm.side_effect=TimeoutError('sensitive')
        explanation=self.ask()['explanation']
        self.assertEqual(explanation['state'],'failed')
        self.assertEqual(explanation['reason'],'timeout')
        self.llm.assert_called_once()
        self.assertEqual(self.db.call_args.args[1],['session',2,None])

    def test_usage_bounded_for_both_calls(self):
        for model,(inp,out,reserved) in ai.PRICES.items():
            self.reserve()
            self.ask('Parlami di Rossi.',model)
            first,last=self.llm.call_args_list[-2:]
            self.assertLessEqual(ai.byte_count(first.args[2]),ai.PLAN_BYTES)
            self.assertLessEqual(ai.byte_count(last.args[2]),ai.INPUT_BYTES[model])
            self.assertLessEqual((480+ai.byte_count(last.args[2])+96)*inp+(65+last.kwargs['maximum'])*out,
                                 reserved*1e6)
        self.assertEqual(ai.evidence_row(['Gol',0,1,None,0],['Metrica','A','Gare','B','Gare']),
                         ['Gol',0,1,'ND','ND'])

    def test_web_route_free_question_and_no_implicit_retry(self):
        with (dashboard_client(webapp.app) as client,
              patch.object(ai.web_auth,'query',side_effect=[200,dict(state='reserved',ticket=2),True]),
              patch.object(webapp.cloud_store.SNAPSHOTS,'get',return_value=self.snapshot)):
            res=client.post(ASK,json={'question':'Quale contributo ha dato Rossi?', 'model':'glm'})
            self.assertEqual(res.status_code,200)
            self.assertEqual(res.json()['explanation']['calls'],2)
            self.assertEqual(res.json()['report']['tool'],'get_player_stats')
            self.assertEqual(self.llm.call_count,2)


class CloudTransportTests(unittest.TestCase):
    @patch.object(ai,'HTTPSConnection')
    def test_exact_endpoint_model_and_plain_response(self,https):
        conn=https.return_value
        res=conn.getresponse.return_value
        res.getheader.return_value='application/json; charset=utf-8'
        for name,(model,_,cap) in ai.MODELS.items():
            res.status=200
            res.read.return_value=json.dumps({'choices':[dict(message=dict(content='<think>private</think> Test'))]}).encode()
            self.assertEqual(ai.complete(CREDS,name,[]),'Test')
            self.assertEqual(https.call_args.args[0],'api.cloudflare.com')
            request=conn.request.call_args
            self.assertEqual(request.args[1],'/client/v4/accounts/'+CREDS[0]+'/ai/v1/chat/completions')
            body=json.loads(request.kwargs['body'])
            self.assertEqual(body['model'],model)
            self.assertEqual(body['max_completion_tokens'],cap)
            self.assertNotIn(TOKEN,str(body))
        for code,reason in [(302,'provider'),(401,'credentials'),(403,'credentials'),
                            (429,'throttled'),(503,'provider')]:
            res.status=code
            with self.assertRaisesRegex(ai.ModelError,reason):
                ai.complete(CREDS,'glm',[])
        res.status=200
        res.read.return_value=b'{"choices":[{"finish_reason":"length"}]}'
        with self.assertRaisesRegex(ai.ModelError,'length'):
            ai.complete(CREDS,'glm',[])
        res.read.return_value=b'{"choices":[{"finish_reason":"length","message":{"content":"Prima frase. Seconda incom"}}]}'
        partial=ai.complete(CREDS,'glm',[])
        self.assertIn('Prima frase.',partial)
        self.assertIn('parziale',partial)
        self.assertNotIn('Seconda',partial)
