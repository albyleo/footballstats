"""HTTP session boundary tests, using ephemeral signing keys and no live credentials."""
from hashlib import sha256
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch, Mock
from urllib.parse import parse_qs,urlsplit
from uuid import uuid4

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import mcp_endpoint
import web_auth
import webapp
import check_web_access

ORIGIN = 'https://testserver'
ISSUER = 'https://mycombotest.supabase.co/auth/v1'
UID, SID = uuid4(),uuid4()
COOKIE = '__Host-mycombo'
SESSION = '/auth/web/session'
ROUTES = ['/api/providers/report','/api/premium/report','/api/premium/forecasting','/api/export.xlsx']
PAGES = ['/providers','/premium','/premium/forecasting']
ENV = dict(MCP_ISSUER=ISSUER,MCP_ORIGIN=ORIGIN,MCP_PUBLISHABLE_KEY='sb_publishable_test',
           MCP_RUNTIME_DATABASE_URL='unused',FOOTBALL_STORAGE='supabase',VERCEL='1')
SIGNER = ec.generate_private_key(ec.SECP256R1())
KEY = jwt.PyJWK.from_dict(dict(jwt.algorithms.ECAlgorithm.to_jwk(SIGNER.public_key(),as_dict=True),
                              kid='test',alg='ES256'))


def signed(**changes):
    now = int(time.time())
    claims = dict(sub=str(UID),iss=ISSUER,aud='authenticated',exp=now+1800,iat=now,session_id=str(SID),
                  amr=[{'method':'password','timestamp':now}],role='authenticated',is_anonymous=False)
    return jwt.encode({**claims,**changes},SIGNER,algorithm='ES256',headers={'kid':'test'})


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,ENV,clear=True))
        self.enterContext(patch.object(mcp_endpoint,'jwks',return_value=Mock(get_signing_keys=lambda:[KEY])))
        self.db = self.enterContext(patch.object(web_auth,'query'))
        self.client = self.enterContext(TestClient(webapp.app,base_url=ORIGIN,follow_redirects=False))

    def login(self,token=None,origin=ORIGIN):
        return self.client.post(SESSION,headers={'Authorization':'Bearer '+(token or signed()),'Origin':origin})

    def fetch(self,path,**headers):
        if path.endswith('.xlsx'):
            return self.client.post(path,json=[['Gol'],[4]],headers={'origin':ORIGIN,**headers})
        return self.client.get(path,headers=headers)

    def test_anonymous_unauthorized_before_cache_body_or_db(self):
        with (patch.object(webapp,'REPORT_CACHE') as cache,patch.object(webapp,'PREMIUM_CACHE') as premium,
              patch.object(webapp.forecasting,'report') as forecast,patch('excel_export.workbook') as xlsx):
            for path in ROUTES:
                response = self.fetch(path,**{'if-none-match':'*','Authorization':'Bearer '+signed()})
                self.assertEqual(response.status_code,401,path)
                self.assertEqual(response.headers['cache-control'],'private, no-store')
                self.assertNotIn('etag',response.headers)
            for fn in (cache.get,premium.get,forecast,xlsx,self.db):
                fn.assert_not_called()
        self.assertEqual({route.path for route in webapp.app.routes if route.path.startswith('/api/')},set(ROUTES))

    def test_deployment_check_verifies_the_anonymous_http_contract(self):
        client = self.client
        class InProcess:
            def request(self,method,path,body,headers):
                self.response = client.request(method,path,content=body,headers=headers)
            def getresponse(self):
                return Mock(status=self.response.status_code,getheader=self.response.headers.get)
            def close(self):
                pass
        with patch.object(check_web_access,'HTTPSConnection',return_value=InProcess()), redirect_stdout(StringIO()):
            self.assertTrue(check_web_access.verify(ORIGIN))
            with patch.object(client,'request',return_value=Mock(status_code=200,headers={'Cache-Control':'no-store'})):
                self.assertFalse(check_web_access.verify(ORIGIN))
        self.db.assert_not_called()

    def test_no_static_dashboard_and_safe_redirect_with_filters(self):
        for path in PAGES:
            response = self.client.get(path+'?league=Serie+A&sort=total')
            self.assertEqual(response.status_code,303)
            redirect = urlsplit(response.headers['location'])
            self.assertEqual(redirect.path,'/login')
            self.assertEqual(parse_qs(redirect.query)['next'],[path+'?league=Serie+A&sort=total'])
        for page in ('providers','premium','forecast'):
            self.assertEqual(self.client.get('/static/'+page+'.html').status_code,404)
        for path in ('/','/documentation','/login','/static/web-login.js','/static/web-session.js',
                     '/auth/web/config','/auth/reset-password','/.well-known/oauth-protected-resource/mcp'):
            self.assertEqual(self.client.get(path).status_code,200,path)
        self.assertEqual(set(self.client.get('/auth/web/config').json()),{'issuer','publishable'})
        self.db.assert_not_called()

    def test_cookie_and_logout_only_for_valid_authorized_password_sessions(self):
        self.db.return_value = True
        token = signed()
        response = self.login(token)
        self.assertEqual(response.status_code,204)
        cookie = response.headers['set-cookie']
        for prop in ('HttpOnly','Secure','SameSite=lax','Path=/','Max-Age='):
            self.assertIn(prop,cookie)
        self.assertNotIn(token,cookie)
        self.assertNotIn('Domain=',cookie)
        value = self.client.cookies[COOKIE]
        digest = sha256(value.encode()).hexdigest()
        sql,params = self.db.call_args.args
        self.assertIn('web_login',sql)
        self.assertEqual(params[:3],[UID,SID,digest])
        self.db.return_value = 200
        for path in PAGES:
            self.assertEqual(self.fetch(path).status_code,200)
            self.assertEqual(self.db.call_args.args[1],[digest,'page'])
        self.assertEqual(self.fetch('/api/export.xlsx').status_code,200)
        self.assertEqual(self.db.call_args.args[1],[digest,'export'])
        with patch.object(webapp.forecasting,'report',return_value={'status':'ok'}):
            self.assertEqual(self.fetch('/api/premium/forecasting').status_code,200)
            self.assertEqual(self.db.call_args.args[1],[digest,'report'])
        self.assertEqual(self.client.delete(SESSION,headers={'origin':ORIGIN}).status_code,204)
        self.assertIn('web_logout',self.db.call_args.args[0])
        self.assertEqual(self.db.call_args.args[1],[digest])
        self.assertNotIn(COOKIE,self.client.cookies)
        self.assertEqual(self.fetch(ROUTES[0]).status_code,401)

    def test_tokens_are_not_interchangeable(self):
        for changes in (dict(aud=ORIGIN+'/mcp',client_id=str(uuid4()),mycombo_read=True),
                        dict(mycombo_read=True),dict(client_id=str(uuid4())),dict(role='service_role'),
                        dict(is_anonymous=True),dict(iss='https://invalid.test'),dict(exp=1),
                        dict(amr=[{'method':'recovery'}]),dict(amr=[]),dict(session_id='invalid')):
            self.assertEqual(self.login(signed(**changes)).status_code,401)
        self.assertEqual(self.login('invalid-token').status_code,401)
        self.db.assert_not_called()
        self.db.return_value = False
        self.assertEqual(self.login().status_code,403)
        self.assertNotIn(COOKIE,self.client.cookies)

    def test_bad_origin_limits_denials_and_outages(self):
        self.assertEqual(self.login(origin='https://other.invalid').status_code,403)
        self.client.cookies.set(COOKIE,'b'*43)
        self.assertEqual(self.client.delete(SESSION).status_code,403)
        self.assertEqual(self.fetch('/api/export.xlsx',origin='https://other.invalid').status_code,403)
        self.assertEqual(self.fetch(ROUTES[0],**{'sec-fetch-site':'cross-site'}).status_code,403)
        self.db.assert_not_called()
        for status in (401,403,429):
            self.db.return_value = status
            for path in ROUTES:
                res = self.fetch(path)
                self.assertEqual(res.status_code,status)
                if status==429:
                    self.assertIn('retry-after',res.headers)
        self.db.side_effect = RuntimeError('private database details')
        for res in (self.login(),self.fetch(ROUTES[0]),self.client.delete(SESSION,headers={'origin':ORIGIN})):
            self.assertEqual(res.status_code,503)
            self.assertNotIn('private database details',res.text)
        with patch.dict(os.environ,MCP_ORIGIN=''):
            self.assertEqual(self.fetch(ROUTES[1]).status_code,503)
            self.assertEqual(self.client.get('/login').status_code,503)
