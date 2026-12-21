"""Delegated sign-in through Supabase Auth. Provider secrets stay in Supabase."""
import base64
from hashlib import sha256
from http.client import HTTPSConnection
import json
import re
import secrets
from threading import Lock
from time import monotonic
from urllib.parse import urlencode, urlsplit

from starlette.responses import JSONResponse, RedirectResponse

from mcp_endpoint import publishable_key

PROVIDERS = ('google','apple')
PAGES = ('/providers','/premium','/premium/forecasting','/documentation','/admin','/ai')
_lock = Lock()
_settings = {}


def _auth(issuer,body=None):
    """Only these two operations against the pinned issuer. Never follow redirects."""
    host = urlsplit(issuer).hostname
    key = publishable_key()
    if not key or not re.fullmatch(r'https://[a-z0-9]+\.supabase\.co/auth/v1',issuer):
        raise ValueError('Missing authentication configuration')
    conn = HTTPSConnection(host,timeout=5)
    try:
        headers = {'apikey':key,'Accept':'application/json'}
        if body is None:
            conn.request('GET','/auth/v1/settings',headers=headers)
        else:
            headers['Content-Type'] = 'application/json'
            conn.request('POST','/auth/v1/token?grant_type=pkce',body=json.dumps(body),headers=headers)
        res = conn.getresponse()
        if res.status!=200 or res.getheader('Content-Type','').split(';')[0]!='application/json':
            raise ValueError('Authentication unavailable')
        raw = res.read(131073)
        if len(raw)>131072:
            raise ValueError('Invalid response')
        return json.loads(raw)
    finally:
        conn.close()


def login_options(issuer):
    # A provider outage must not prevent email/password login.
    with _lock:
        cached = _settings.get(issuer)
        if cached and cached[0]>monotonic():
            return cached[1]
        try:
            settings = _auth(issuer)
            external = settings['external']
            names = tuple(name for name in PROVIDERS if external.get(name) is True)
            registration = (external.get('email') is True and settings.get('disable_signup') is False
                            and settings.get('mailer_autoconfirm') is False)
            ttl = 120
        except Exception:
            names,registration,ttl = (),False,15
        options = dict(providers=names,registration=registration)
        _settings[issuer] = (monotonic()+ttl,options)
        return options


def enabled(issuer):
    return login_options(issuer)['providers']


def destination(value):
    if (isinstance(value,str) and len(value)<=1700 and value.isascii() and value.isprintable()
            and '\\' not in value and value.split('#')[0].split('?')[0] in PAGES):
        return value
    return '/providers'


def encode(value):
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def begin(ctx,params,headers):
    cfg,origin,cookie = ctx
    provider = params.get('provider')
    if provider not in PROVIDERS or provider not in enabled(cfg.issuer):
        return JSONResponse({'error':'Accesso non disponibile.'},status_code=400,headers=headers)
    verifier = secrets.token_urlsafe(48)
    challenge = encode(sha256(verifier.encode('ascii')).digest())
    target = destination(params.get('next'))
    url = cfg.issuer+'/authorize?'+urlencode({
        'provider':provider,'redirect_to':origin+'/auth/web/callback',
        'code_challenge':challenge,'code_challenge_method':'s256'
    })
    response = JSONResponse({'url':url},headers=headers)
    flow = [verifier,provider,params.get('remember')=='1',target]
    response.set_cookie(cookie+'-pkce',encode(json.dumps(flow).encode()),max_age=600,httponly=True,
                        secure=origin.startswith('https://'),samesite='lax')
    return response


def finish(ctx,params,cookies,exchange,issue_cookie,headers):
    cfg,origin,cookie = ctx
    name = cookie+'-pkce'
    secure = origin.startswith('https://')

    def redirect(path):
        response = RedirectResponse(path,status_code=303,headers=headers)
        response.delete_cookie(name,secure=secure,httponly=True,samesite='lax')
        return response

    failed = '/login?error=social'
    if 'error' in params or len(params.getlist('code'))!=1:
        return redirect(failed)
    try:
        value = cookies.get(name,'')
        if not re.fullmatch('[a-zA-Z0-9_-]{1,3500}',value):
            return redirect(failed)
        verifier,provider,remember,target = json.loads(base64.urlsafe_b64decode(value+'==='))
        if (provider not in PROVIDERS or not re.fullmatch(r'[A-Za-z0-9_-]{64}',verifier)
                or not re.fullmatch(r'[A-Za-z0-9_-]{16,512}',params['code'])):
            return redirect(failed)
        # The challenge binds the single-use authorization code to this browser.
        token = _auth(cfg.issuer,{'auth_code':params['code'],'code_verifier':verifier})['access_token']
        result = exchange(token,cfg.issuer,provider,remember is True)
    except Exception:
        return redirect(failed)
    if result is False:
        return redirect('/login?error=invite')
    if not result:
        return redirect(failed)
    return issue_cookie(redirect(destination(target)),ctx,result)
