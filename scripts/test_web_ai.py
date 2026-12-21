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
        self.report=dict(title='test',league='Serie A',season='2026/2027',latest=None,columns=['Gol'],
                         rows=[[1]],note='',revision=12,extra='MUST NOT LEAVE')
        self.enterContext(patch.object(ai,'credentials',return_value=CREDS))
        self.db=self.enterContext(patch.object(ai.web_auth,'query'))
        self.llm=self.enterContext(patch.object(ai,'complete'))

    def test_cache_limits_and_fail_closed(self):
        for state in ('limit','busy','denied','cached','unknown'):
            self.db.return_value=dict(state=state,answer='In cache')
            result=ai.explain('session','glm','Domanda',self.report)
            self.assertEqual(result['state'],'unavailable' if state=='unknown' else state)
        self.db.side_effect=RuntimeError('sensitive')
        self.assertEqual(ai.explain('session','glm','Domanda',self.report)['state'],'unavailable')
        self.llm.assert_not_called()

    def test_data_minimization(self):
        for model,q in [('local','Roma'),('glm','Email test@example.org'),('qwen','secret')]:
            ai.explain('session',model,q,self.report)
        self.llm.assert_not_called()
        self.db.assert_not_called()
        self.db.side_effect=[dict(state='reserved',ticket=2,remaining=4),True]
        self.llm.return_value='Commento'
        self.report['rows']=[['x'*240]]*13
        result=ai.explain('session','glm','Domanda',self.report)
        self.assertEqual(result['answer'],'Commento')
        chat=self.llm.call_args.args[2]
        self.assertLessEqual(sum(len(m['content'].encode()) for m in chat),ai.MAX_INPUT_BYTES)
        self.assertNotIn('MUST NOT LEAVE',str(chat))
        self.assertNotIn('session',str(chat))
        self.assertNotIn('ticket',result)

    def test_failure_no_retries(self):
        self.db.side_effect=[dict(state='reserved',ticket=4),True]
        self.llm.side_effect=TimeoutError('sensitive')
        self.assertEqual(ai.explain('session','qwen','Domanda',self.report)['state'],'failed')
        self.llm.assert_called_once()
        self.assertEqual(self.db.call_args.args[1],['session',4,None])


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
        for code in (302,401,429,503):
            res.status=code
            self.assertIsNone(ai.complete(CREDS,'glm',[]))
