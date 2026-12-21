"""Protocol and permission checks with disposable test identity and no live secrets."""
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch, Mock, MagicMock
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import mcp_endpoint as endpoint
import mcp_tools
import mcp_analytics
import cloud_store
import webapp
import setup_mcp

CLIENT, USER = str(uuid4()), str(uuid4())
ORIGIN = 'https://testserver'
ISSUER = 'https://testproject.supabase.co/auth/v1'
ENV = dict(MCP_ISSUER=ISSUER,MCP_ORIGIN=ORIGIN,MCP_PUBLISHABLE_KEY='sb_publishable_test',
           MCP_OAUTH_CLIENTS=json.dumps({CLIENT:'https://example.test/return'}),
           MCP_RUNTIME_DATABASE_URL='test', FOOTBALL_DATABASE_URL='test',
           FOOTBALL_STORAGE='supabase',FOOTBALL_PREMIUM_MODE='open')
SIGNER = ec.generate_private_key(ec.SECP256R1())
KEY = jwt.PyJWK.from_dict(dict(jwt.algorithms.ECAlgorithm.to_jwk(SIGNER.public_key(),as_dict=True),
                              kid='test',alg='ES256'))
ARGS = {
    'get_data_coverage':{},'get_team_stats':{'team':'Roma'},'get_player_stats':{'player':'Rossi'},
    'get_next_matches':{},'compare_teams':{'team':'Roma','opponent':'Lazio'},
    'get_recent_form':{'team':'Roma'},'get_home_away_stats':{'team':'Roma'},
    'get_expected_goals':{'team':'Roma'},'get_elo_rating':{},'get_match_forecast':{'team':'Roma'},
    'detect_patterns':{},'get_player_availability':{'team':'Roma'},'get_historical_odds':{},
    'rank_shots_on_target_matchups':{}
}


def signed(**changes):
    now = int(time.time())
    claims = dict(sub=USER,client_id=CLIENT,iss=ISSUER,aud=ORIGIN+'/mcp',exp=now+120,iat=now,
                  mycombo_read=True,role='authenticated',is_anonymous=False)
    return jwt.encode({**claims,**changes},SIGNER,algorithm='ES256',headers={'kid':'test'})


def sample():
    base = dict(league='Serie A',season='2026/2027')
    fixture = dict(**base,id='new',date='2099-12-30',home='Roma',away='Lazio')
    game = dict(**fixture,dc=[1.5,1.1,-.05],ml=[1.4,1.2],patterns=[],features=[])
    archive = dict(**base,history=[dict(home='Roma',away='Lazio',odds={'pre':{'1x2':[2,3,4]}})],
                   fixtures=[game],clubs={'Roma':dict(played=1,elo=1510)})
    forecast = dict(revision=123,cutoff='2026-10-11',trained='2026-10-11',leagues=[archive])
    row = dict(**base,provider='mock',fixture='old',fetched_at='2026-10-10',date='2026-10-10')
    team = dict(**row,team='Roma',opponent='Lazio',id=1,venue='away',stats={'goals':1,'shots-on-target':0},outcome='V')
    other = dict(**row,team='Lazio',opponent='Roma',id=2,venue='home',stats={'goals':0},outcome='S')
    player = dict(team,id=42,name='Rossi',starter=True,minutes=45,stats={'goals':1})
    return dict(revision=123,teams=[team,other],players=[player],warnings=[],upcoming=[fixture],
                forecast=forecast,pitch_reports=[])


class MCPTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,ENV))
        self.enterContext(patch.object(endpoint,'jwks',return_value=Mock(get_signing_keys=lambda:[KEY])))
        self.client = self.enterContext(TestClient(webapp.app,base_url=ORIGIN))
        self.headers = {'accept':'application/json, text/event-stream','Authorization':'Bearer '+signed()}

    def call(self,name,args):
        return self.client.post('/mcp',headers=self.headers,json={'jsonrpc':'2.0','id':1,'method':'tools/call',
                                 'params':{'name':name,'arguments':args}})

    def test_metadata_and_disabled_by_default(self):
        a = self.client.post('/mcp')
        self.assertEqual(a.status_code,401)
        self.assertIn('oauth-protected-resource/mcp',a.headers['www-authenticate'])
        self.assertEqual(self.client.get('/.well-known/oauth-protected-resource/mcp').json()['resource'],ORIGIN+'/mcp')
        consent = self.client.get('/oauth/consent')
        self.assertIn("frame-ancestors 'none'",consent.headers['content-security-policy'])
        self.assertEqual(set(self.client.get('/oauth/consent/config').json()),{'issuer','publishable','clients'})
        for name,value in [('MCP_ORIGIN',''),('FOOTBALL_PREMIUM_MODE','disabled'),
                           ('MCP_ISSUER','https://invalid.test'),('FOOTBALL_STORAGE','local')]:
            with patch.dict(os.environ,{name:value}):
                self.assertEqual(self.client.get('/.well-known/oauth-protected-resource').status_code,404)
                self.assertEqual(self.client.post('/mcp').status_code,404)
                self.assertEqual(self.client.get('/oauth/consent/config').status_code,404)

    def test_public_discovery_is_independent_of_private_configuration(self):
        with patch.object(cloud_store,'connect',side_effect=AssertionError('unexpected DB access')) as db:
            for name,value in [('MCP_RUNTIME_DATABASE_URL',''),('FOOTBALL_DATABASE_URL',''),
                               ('MCP_PUBLISHABLE_KEY','sb_secret_hidden'),('MCP_OAUTH_CLIENTS','{}')]:
                with patch.dict(os.environ,{name:value}), self.assertLogs(endpoint.LOG,level='WARNING') as logs:
                    for suffix in ('','/mcp'):
                        response = self.client.get('/.well-known/oauth-protected-resource'+suffix)
                        self.assertEqual(response.status_code,200)
                        self.assertEqual(response.json()['authorization_servers'],[ISSUER])
                        self.assertNotIn('sb_secret_hidden',response.text)
                    challenge = self.client.post('/mcp')
                    self.assertEqual(challenge.status_code,401)
                    self.assertIn(ORIGIN+'/.well-known/oauth-protected-resource/mcp',
                                  challenge.headers['www-authenticate'])
                    self.assertEqual(self.call('get_data_coverage',{}).status_code,503)
                    self.assertEqual(self.client.get('/oauth/consent/config').status_code,404)
                    self.assertIn(name,str(logs.output))
                    self.assertNotIn('sb_secret_hidden',str(logs.output))
            db.assert_not_called()

    def test_password_recovery_is_separate_from_oauth_and_private_data(self):
        path = '/auth/reset-password'
        home = self.client.get('/').text
        self.assertLess(home.index('recovery-link.js'),home.index('gsap.min.js'))
        self.assertIn('href="/auth/reset-password"',self.client.get('/oauth/consent').text)
        with (patch.dict(os.environ,MCP_RUNTIME_DATABASE_URL='',MCP_OAUTH_CLIENTS='{}'),
              patch.object(cloud_store,'connect',side_effect=AssertionError('unexpected DB access')) as db):
            page = self.client.get(path)
            self.assertEqual(page.status_code,200)
            self.assertIn("frame-ancestors 'none'",page.headers['content-security-policy'])
            self.assertIn("form-action 'none'",page.headers['content-security-policy'])
            self.assertIn('no-store',page.headers['cache-control'])
            self.assertEqual(page.headers['referrer-policy'],'no-referrer')
            self.assertEqual(page.text.count('autocomplete="new-password"'),2)
            self.assertEqual(self.client.post(path).status_code,405)
            config = self.client.get(path+'/config')
            self.assertEqual(config.json(),{'issuer':ISSUER,'publishable':ENV['MCP_PUBLISHABLE_KEY']})
            self.assertIn('no-store',config.headers['cache-control'])
            for name in ('recovery-link','reset-password'):
                self.assertEqual(self.client.get('/static/'+name+'.js').status_code,200)
            with self.assertLogs(endpoint.LOG,level='WARNING'):
                self.assertEqual(self.client.get(path,headers={'host':'other.test'}).status_code,404)
                with patch.dict(os.environ,MCP_PUBLISHABLE_KEY='sb_secret_hidden'):
                    self.assertEqual(self.client.get(path+'/config').status_code,503)
            db.assert_not_called()

    def test_copied_env_values_and_strict_host(self):
        with patch.dict(os.environ,MCP_ORIGIN='  "'+ORIGIN+'/mcp/"\n',
                        MCP_ISSUER=' '+ISSUER.removesuffix('/auth/v1')+'/\r\n',
                        MCP_PUBLISHABLE_KEY=' "sb_publishable_test"\n', MCP_OAUTH_CLIENTS="'chatgpt'"):
            self.assertEqual(endpoint.settings(),endpoint.Settings(ORIGIN,ISSUER,None,'sb_publishable_test'))
            path = '/.well-known/oauth-protected-resource/mcp'
            response = self.client.get(path,headers={'host':'testserver:443'})
            self.assertEqual(response.json()['resource'],ORIGIN+'/mcp')
            self.assertEqual(self.client.get('/oauth/consent').status_code,200)
            for host in ('testserver.invalid','testserver:8080'):
                with self.assertLogs(endpoint.LOG,level='WARNING'):
                    self.assertEqual(self.client.get(path,headers={'host':host,'x-forwarded-host':'testserver'}).status_code,404)

    def test_invalid_claims_and_origins_never_reach_db(self):
        with patch.object(cloud_store,'connect',side_effect=AssertionError('unexpected access')):
            for change in (dict(aud='authenticated'),dict(iss='https://invalid.test'),dict(exp=1),
                           dict(mycombo_read=False),dict(client_id=str(uuid4())),dict(is_anonymous=True),
                           dict(role='service_role'),dict(sub='bad')):
                response = self.client.post('/mcp',headers={'authorization':'Bearer '+signed(**change)})
                self.assertEqual(response.status_code,401)
            self.assertEqual(self.client.post('/mcp',headers={**self.headers,'origin':'https://invalid.test'}).status_code,403)
            self.assertEqual(self.client.post('/mcp?access_token=invalid').status_code,403)
            self.assertEqual(self.client.get('/mcp').status_code,405)

    def test_chatgpt_bootstrap_and_revocation(self):
        callback = 'https://chatgpt.com/connector/oauth/xyz-123'
        with (patch.dict(os.environ, MCP_OAUTH_CLIENTS='chatgpt'),
              patch.object(cloud_store,'connect') as db):
            self.assertEqual(self.client.get('/.well-known/oauth-protected-resource/mcp').status_code,200)
            self.assertEqual(self.client.post('/mcp').status_code,401)
            self.assertEqual(self.client.get('/oauth/consent').status_code,200)
            db.assert_not_called()
            conn = db.return_value.__enter__.return_value
            conn.execute.return_value.fetchall.side_effect = [[],[(CLIENT,callback)]]
            config = '/oauth/consent/config'
            self.assertEqual(self.client.get(config).json()['clients'],{})
            self.assertEqual(self.client.get(config).json()['clients'],{CLIENT:callback})
            conn.execute.return_value.fetchone.side_effect = [None,(123,),(-1,)]
            with patch.object(mcp_tools,'cached',return_value={'revision':123}) as cache:
                self.assertEqual(self.call('get_data_coverage',{}).status_code,403)
                response = self.call('get_data_coverage',{})
                self.assertFalse(response.json()['result']['isError'])
                self.assertEqual(self.call('get_data_coverage',{}).status_code,403)
                cache.assert_called_once()
            sql,params = conn.execute.call_args.args
            self.assertIn('mcp_api.chatgpt_clients',sql)
            self.assertEqual(list(map(str,params)),[USER,CLIENT,ORIGIN+'/mcp',ORIGIN+'/mcp',CLIENT])
            db.side_effect = RuntimeError('private')
            self.assertEqual(self.client.get(config).status_code,503)
            self.assertEqual(self.call('get_data_coverage',{}).status_code,503)

    def test_dual_registry_handshake_tools_and_independent_revocation(self):
        claude_id = str(uuid4())
        callbacks = {CLIENT:'https://chatgpt.com/connector/oauth/xyz-123',
                     claude_id:'https://claude.ai/api/mcp/auth_callback'}
        with (patch.dict(os.environ,MCP_OAUTH_CLIENTS='chatgpt,claude'),
              patch.object(cloud_store,'connect') as db,
              patch.object(mcp_tools,'cached',return_value={'revision':123}) as cache):
            conn = db.return_value.__enter__.return_value
            def execute(sql,params):
                self.assertIn('mcp_api.assistant_clients',sql)
                if 'mcp_api.admit' not in sql:
                    self.assertEqual(params,[ORIGIN+'/mcp'])
                    return Mock(fetchall=lambda:list(callbacks.items()))
                cid = str(params[1])
                self.assertEqual(list(map(str,params)),[USER,cid,ORIGIN+'/mcp',ORIGIN+'/mcp',cid])
                return Mock(fetchone=lambda:(123,) if cid in callbacks else None)
            conn.execute.side_effect = execute
            self.assertEqual(self.client.get('/oauth/consent/config').json()['clients'],callbacks)
            self.assertEqual(self.client.post('/mcp').status_code,401)
            original = self.headers
            self.headers = {**original,'Authorization':'Bearer '+signed(client_id=claude_id)}
            def request(method,params):
                return self.client.post('/mcp',headers=self.headers,json={
                    'jsonrpc':'2.0','id':1,'method':method,'params':params}).json()['result']
            result = request('initialize',dict(protocolVersion='2025-06-18',capabilities={},
                              clientInfo=dict(name='Claude',version='test')))
            self.assertIn('tools',result['capabilities'])
            self.assertEqual({tool['name'] for tool in request('tools/list',{})['tools']},set(ARGS))
            self.assertFalse(self.call('get_data_coverage',{}).json()['result']['isError'])
            del callbacks[claude_id]
            self.assertEqual(self.call('get_data_coverage',{}).status_code,403)
            self.headers = original
            self.assertFalse(self.call('get_data_coverage',{}).json()['result']['isError'])
            self.assertEqual(cache.call_count,2)

    def test_malformed_client_settings_fail_closed(self):
        for value in ('null','', '{}', '[]','chatgpt.com','chatgpt,unknown','chatgpt,claude,',
                      '{"invalid":"https://example.test/return"}'):
            with patch.dict(os.environ,MCP_OAUTH_CLIENTS=value):
                self.assertEqual(self.call('get_data_coverage',{}).status_code,503)
                self.assertEqual(self.client.get('/oauth/consent/config').status_code,404)

    def test_grant_requires_unique_user_registered_callback_and_hook(self):
        with patch.dict(os.environ,MCP_OAUTH_CLIENTS='chatgpt'):
            for users,client,callback,claims in (
                    ([],True,True,{}), ([(USER,),('other',)],True,True,{}),
                    ([(USER,)],False,True,{}), ([(USER,)],True,False,{}), ([(USER,)],True,True,{})):
                conn = MagicMock()
                conn.execute.return_value.fetchall.return_value = users
                conn.execute.return_value.fetchone.side_effect = [client,callback,(claims,)]
                with self.assertRaises(ValueError):
                    setup_mcp.grant_assistant(conn,CLIENT,assistant='chatgpt')
                self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0],ValueError)
            conn = MagicMock()
            conn.execute.return_value.fetchall.return_value = [(USER,)]
            conn.execute.return_value.fetchone.side_effect = [True,True,({'mycombo_read':True,'aud':ORIGIN+'/mcp'},)]
            with patch('builtins.print'):
                setup_mcp.grant_assistant(conn,CLIENT,assistant='chatgpt')
            self.assertIsNone(conn.transaction.return_value.__exit__.call_args.args[0])

    def test_claude_registration_checks_callback_and_rolls_back_on_invalid_grant(self):
        valid = {'mycombo_read':True,'aud':ORIGIN+'/mcp'}
        for installed,callback,claims in [(False,False,{}),(False,True,{}),(False,True,valid),(True,True,valid)]:
            with (self.subTest(installed=installed,callback=callback,claims=claims),
                  patch.dict(os.environ,MCP_OAUTH_CLIENTS='chatgpt,claude' if installed else 'chatgpt'),
                  patch('builtins.print')):
                conn = MagicMock()
                conn.execute.return_value.fetchall.return_value = [(USER,)]
                conn.execute.return_value.fetchone.side_effect = [True,(installed,),callback,(claims,)]
                if claims:
                    setup_mcp.grant_assistant(conn,CLIENT,assistant='claude')
                    self.assertIsNone(conn.transaction.return_value.__exit__.call_args.args[0])
                else:
                    with self.assertRaises(ValueError):
                        setup_mcp.grant_assistant(conn,CLIENT,assistant='claude')
                    self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0],ValueError)
                commands = [call.args for call in conn.execute.call_args_list]
                self.assertEqual(any('create or replace function mcp_api.assistant_clients' in c[0]
                                     for c in commands),not installed)
                check, = [c for c in commands if 'FROM mcp_api.assistant_clients' in c[0]]
                self.assertIn('callback=%s',check[0])
                self.assertEqual(check[1],[ORIGIN+'/mcp',CLIENT,'https://claude.ai/api/mcp/auth_callback'])

    def test_denial_limit_and_storage_failure_are_closed(self):
        with patch.object(endpoint,'admit',side_effect=[-1,-2,Exception('private')]):
            self.assertEqual(self.call('get_data_coverage',{}).status_code,403)
            self.assertEqual(self.call('get_data_coverage',{}).status_code,429)
            failed = self.call('get_data_coverage',{})
            self.assertEqual(failed.status_code,503)
            self.assertNotIn('private',failed.text)

    def test_all_tools_and_rejected_inputs(self):
        archive = mcp_analytics.Archive(sample())
        from datetime import datetime, timezone
        def fake(name,args,rev):
            self.assertEqual(rev,123)
            return archive.query(name,args,datetime.now(timezone.utc))
        with (patch.object(endpoint,'admit',return_value=123),
              patch.object(mcp_tools,'cached',side_effect=fake) as cache,
              patch('urllib.request.urlopen',side_effect=AssertionError('network'))):
            response = self.client.post('/mcp',headers=self.headers,json={'id':1,'jsonrpc':'2.0','method':'tools/list'})
            tools = response.json()['result']['tools']
            self.assertEqual(set(ARGS),{tool['name'] for tool in tools})
            self.assertTrue(all(tool['annotations']['readOnlyHint'] for tool in tools))
            self.assertTrue(all(tool['_meta']['securitySchemes']==[{'type':'oauth2','scopes':['openid']}]
                                for tool in tools))
            for tool,params in ARGS.items():
                with self.subTest(tool=tool):
                    response = self.call(tool,dict(league='Serie A',**params))
                    self.assertEqual(response.headers['cache-control'],'no-store')
                    result = response.json()['result']
                    self.assertFalse(result['isError'],result)
                    self.assertIn('structuredContent',result)
            cache.reset_mock()
            for tool,args in [('query',{}),('get_next_matches',{'league':'A','limit':21}),
                              ('rank_shots_on_target_matchups',{'days_ahead':32}),
                              ('rank_shots_on_target_matchups',{'min_matches':0}),
                              ('get_data_coverage',{'sql':'example'}),('get_recent_form',{'league':'L','team':'X','last_n':1})]:
                result = self.call(tool,args).json()
                self.assertTrue('error' in result or result['result']['isError'])
            cache.assert_not_called()

    def test_rank_shots_by_venue_in_both_directions(self):
        from datetime import datetime,timezone
        data = sample()
        data['teams'] = []
        data['players'] = []
        now = datetime(2026,10,20,12,tzinfo=timezone.utc)
        game = dict(data['upcoming'][0],date='2026-10-21')
        data['upcoming'] = [game,game,dict(game,league='B'),dict(game,date='2026-10-20'),
                            dict(game,date='2026-10-27'),dict(game,kickoff='2026-10-20T08:00:00+00:00',date='2026-10-20')]
        for i in range(6):
            for team,venue,made,allowed in [('Roma','home',2,5),('Lazio','away',7,0),
                                            ('Roma','away',80,80),('Lazio','home',80,80)]:
                row = dict(sample()['teams'][0],date='2026-10-0'+str(i+1),fixture=f'{team}-{i}-{venue}',
                           id=1 if team=='Roma' else 2,team=team,opponent='Altro',venue=venue,
                           stats={'shots-on-target':made})
                other = dict(row,id=3,team='Altro',opponent=team,venue='away' if venue=='home' else 'home',
                             stats={'shots-on-target':allowed})
                data['teams'].extend([row,other])
        archive = mcp_analytics.Archive(data)
        result = archive.query('rank_shots_on_target_matchups',{'last_n':5},now)
        self.assertEqual(result['available'],1)
        match, = result['matches']
        self.assertEqual(match['indices'],{'home':1,'away':6})
        self.assertEqual(match['leading_sides'],['away'])
        self.assertEqual(match['away']['allowed']['covered'],5)
        coverage = {item['league']:item for item in result['coverage']}
        self.assertEqual(coverage['B']['insufficient_data'],1)
        self.assertEqual(coverage['Serie A']['unknown_time_today'],1)
        self.assertEqual(coverage['Serie A']['scheduled'],2)
        self.assertEqual(archive.shot_matchups(now,league='B')['available'],0)
        self.assertEqual(archive.shot_matchups(now,date_from='2026-10-27',days_ahead=1)['available'],1)
        for invalid in ({'date_from':'2026-02-31'},{'date_from':'2026-10-19'},{'last_n':5,'min_matches':6}):
            with self.assertRaises(mcp_analytics.SelectionError):
                archive.shot_matchups(now,**invalid)
        # A missing observation excludes that direction only. Zero is observed.
        next(row for row in data['teams'] if row['fixture']=='Lazio-5-away' and
             row['team']=='Lazio')['stats']['shots-on-target'] = None
        updated = mcp_analytics.Archive(data).shot_matchups(now,last_n=5)
        self.assertEqual(updated['matches'][0]['indices'],{'home':1,'away':None})
        self.assertEqual(updated['matches'][0]['leading_sides'],['home'])

    def test_expired_oauth_diagnostics(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = ('expired',None,False,0,0,None)
        with patch('builtins.print') as output:
            setup_mcp.connection_status(conn,ORIGIN+'/mcp')
        self.assertIn('Connetti',str(output.call_args_list))

    def test_oauth_diagnostics_identify_pending_step_and_existing_consent(self):
        from datetime import datetime, timezone
        expires = datetime(2026,12,21,15,16,tzinfo=timezone.utc)
        for state,signed_in,consents,sessions,message in [
                ('pending',False,0,0,'accesso MyCombo'),
                ('pending',True,0,0,'POST /consent'),
                ('expired',True,1,1,'ancora presenti'),
                ('approved',True,1,0,'scambio del codice')]:
            conn = MagicMock()
            conn.execute.return_value.fetchone.return_value = (state,expires,signed_in,consents,sessions,None)
            with patch('builtins.print') as output:
                setup_mcp.connection_status(conn,ORIGIN+'/mcp',claude=True)
            text = str(output.call_args_list)
            self.assertIn(message,text)
            self.assertNotIn('Connetti',text)
            if state=='pending':
                self.assertIn(expires.isoformat(),text)

    def test_claude_status_warns_only_for_basic_and_has_no_writes(self):
        resource = ORIGIN+'/mcp'
        for method in ('client_secret_basic','client_secret_post','none',None):
            conn = MagicMock()
            conn.execute.return_value.fetchone.return_value = (True,)
            conn.execute.return_value.fetchall.return_value = [(method,)] if method else []
            with patch('builtins.print') as output, patch.object(setup_mcp,'connection_status') as status:
                setup_mcp.claude_status(conn,resource)
            text = str(output.call_args_list)
            self.assertEqual('verifica client_secret_post' in text,method=='client_secret_basic')
            self.assertEqual(status.called, bool(method))
            if method:
                status.assert_called_once_with(conn,resource,claude=True)
                self.assertIn(method,text)
            self.assertEqual(conn.execute.call_args.args[1],[resource,setup_mcp.CLAUDE_CALLBACK])
            for call in conn.execute.call_args_list:
                self.assertTrue(call.args[0].startswith('SELECT'))
                self.assertNotIn('secret_hash',call.args[0])

    def test_sample_and_cache_invalidation(self):
        from datetime import datetime,timezone
        archive = mcp_analytics.Archive(sample())
        now = datetime.now(timezone.utc)
        common = dict(league='Serie A',season='',team='Roma')
        result = archive.query('get_team_stats',dict(**common,last_n=5,venue='all'),now)
        self.assertEqual(result['stats']['shots-on-target']['total'],0)
        self.assertIsNone(result['stats']['xg']['mean'])
        player = archive.query('get_player_stats',dict(**common,last_n=5,venue='all',player='Rossi'),now)
        self.assertEqual(player['stats']['goals']['per90'],2)
        self.assertEqual(archive.query('get_player_availability',common,now)['status'],'missing')
        self.assertIn('lightgbm',archive.query('get_match_forecast',common,now))
        archive.raw['forecast']['revision'] -= 1
        self.assertEqual(archive.query('get_match_forecast',common,now)['status'],'stale')
        self.assertNotEqual(mcp_tools.cache_key('test',{},1),mcp_tools.cache_key('test',{},2))
        cache = cloud_store.SnapshotCache(reader=Mock(side_effect=[{'revision':1},{'revision':2}]))
        self.assertEqual(cache.get()['revision'],1)
        self.assertEqual(cache.get(required_revision=2)['revision'],2)
