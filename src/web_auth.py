"""Private dashboard sessions. No OAuth client credentials or passwords in cookies."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
from urllib.parse import quote
from uuid import UUID

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

import cloud_store
import mcp_endpoint
import web_social

LOGIN = Path(__file__).with_name('web_login.html')
ADMIN = LOGIN.with_name('web_admin.html')
PERSISTENT_TTL = 30*24*60*60
PRIVATE = {'Cache-Control':'private, no-store', 'Vary':'Cookie',
           'Referrer-Policy':'no-referrer', 'X-Content-Type-Options':'nosniff',
           'Cross-Origin-Resource-Policy':'same-origin', 'X-Frame-Options':'DENY'}
ERRORS = {
    400:'Controlla indirizzi email, operazione e data di scadenza.',
    401:'Accedi a MyCombo per continuare.',
    403:'Accesso non autorizzato.',
    429:'Limite di richieste raggiunto. Riprova tra un minuto.',
    503:'Verifica di accesso non disponibile. Riprova tra poco.'
}


def error(status):
    headers = PRIVATE.copy()
    if status==429:
        headers['Retry-After'] = str(60-datetime.now(timezone.utc).second)
    return JSONResponse({'error':ERRORS[status]},status_code=status,headers=headers)


def site(request):
    """Pin the production hostname. Loopback development still requires a login."""
    hosts = request.headers.getlist('host')
    if len(hosts)!=1:
        return None
    host = hosts[0].lower()
    cfg = mcp_endpoint.resource_settings(dashboard=True)
    if cfg and host in (cfg.origin[8:],cfg.origin[8:]+':443'):
        return cfg, cfg.origin, '__Host-mycombo'
    if (cfg and not os.getenv('VERCEL') and request.client
            and request.client.host in ('127.0.0.1','::1')
            and re.fullmatch(r'(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?',host)):
        return cfg, 'http://'+host, 'mycombo-local'
    return None


def same_site(request,origin):
    origins = request.headers.getlist('origin')
    return (origins==[origin] and request.headers.get('sec-fetch-site','same-origin')=='same-origin')


def cookie_digest(request,name):
    cookie = request.cookies.get(name,'')
    if re.fullmatch('[a-zA-Z0-9_-]{43}',cookie):
        return sha256(cookie.encode('ascii')).hexdigest()
    return None


def query(statement,params):
    with cloud_store.connect('MCP_RUNTIME_DATABASE_URL') as conn:
        return conn.execute(statement,params).fetchone()[0]


def exchange(token,issuer,provider='password',remember=False):
    method = 'password' if provider=='password' else 'oauth'
    claims = mcp_endpoint.verified_claims(token,issuer,'authenticated',['session_id','amr'])
    if (not claims or 'client_id' in claims or 'mycombo_read' in claims
            or not isinstance(claims['amr'],list)
            or not any(isinstance(item,dict) and item.get('method')==method for item in claims['amr'])):
        return None
    try:
        uid,sid = UUID(claims['sub']),UUID(claims['session_id'])
        expiry = datetime.fromtimestamp(claims['exp'],timezone.utc)
    except (ValueError,TypeError,AttributeError,OverflowError,OSError):
        return None
    ttl = min(3600,int((expiry-datetime.now(timezone.utc)).total_seconds()))
    if ttl<=0:
        return None
    value = secrets.token_urlsafe(32)
    digest = sha256(value.encode('ascii')).hexdigest()
    if query('SELECT mcp_api.web_login_v2(%s,%s,%s,%s,%s,%s)',[uid,sid,digest,expiry,provider,remember]) is not True:
        return False
    return value,PERSISTENT_TTL if remember else ttl


def issue_cookie(response,ctx,result):
    _,origin,cookie = ctx
    value,ttl = result
    response.set_cookie(cookie,value,max_age=ttl,secure=origin.startswith('https://'),httponly=True,samesite='lax')
    return response


async def login(request):
    ctx = site(request)
    if not ctx:
        return error(503)
    return mcp_endpoint.auth_page(LOGIN,ctx[0].issuer)


async def config(request):
    ctx = site(request)
    key = mcp_endpoint.publishable_key()
    if not ctx or not key:
        return error(503)
    return JSONResponse({'issuer':ctx[0].issuer,'publishable':key},headers=PRIVATE)


async def providers(request):
    ctx = site(request)
    if not ctx:
        return error(503)
    enabled = await run_in_threadpool(web_social.enabled,ctx[0].issuer)
    return JSONResponse({'providers':enabled},headers=PRIVATE)


async def social_start(request):
    ctx = site(request)
    if not ctx or not same_site(request,ctx[1]):
        return error(403)
    return await run_in_threadpool(web_social.begin,ctx,request.query_params,PRIVATE)


async def callback(request):
    ctx = site(request)
    if not ctx:
        return error(503)
    return await run_in_threadpool(web_social.finish,ctx,request.query_params,request.cookies,
                                   exchange,issue_cookie,PRIVATE)


async def session(request):
    ctx = site(request)
    if not ctx or not same_site(request,ctx[1]):
        return error(403)
    cfg,origin,cookie = ctx
    secure = origin.startswith('https://')
    response = Response(status_code=204,headers=PRIVATE)
    if request.method=='DELETE':
        digest = cookie_digest(request,cookie)
        if digest:
            try:
                await run_in_threadpool(query,'SELECT mcp_api.web_logout(%s)',[digest])
            except Exception:
                return error(503)
        response.delete_cookie(cookie,secure=secure,httponly=True,samesite='lax')
        return response
    auth = request.headers.getlist('authorization')
    match = re.fullmatch(r'Bearer ([a-z0-9_.-]{10,8192})',auth[0],re.I) if len(auth)==1 else None
    if not match:
        return error(401)
    try:
        result = await run_in_threadpool(exchange,match[1],cfg.issuer,'password',
                                         request.headers.get('x-mycombo-remember')=='1')
    except Exception:
        return error(503)
    if not result:
        return error(401 if result is None else 403)
    return issue_cookie(response,ctx,result)


async def authorize(request,operation):
    ctx = site(request)
    if not ctx:
        return 503
    _,origin,cookie = ctx
    digest = cookie_digest(request,cookie)
    if not digest:
        return 401
    if request.method=='POST' and not same_site(request,origin):
        return 403
    if operation not in ('page','premium_page','admin') and (request.headers.get('sec-fetch-site','same-origin')!='same-origin'
                              or request.headers.getlist('origin') not in ([],[origin])):
        return 403
    try:
        status = await run_in_threadpool(query,'SELECT mcp_api.web_admit(%s,%s)',[digest,operation])
    except Exception:
        return 503
    return status if status in (200,401,403,429) else 503


def private_route(path,handler,*,operation='report',methods=None):
    """Authorize before touching filters, cached responses, XLSX bodies or files."""
    async def guarded(request):
        status = await authorize(request,operation)
        if status==401 and operation in ('page','premium_page','admin'):
            target = path+('?' + request.url.query if len(request.url.query)<=2048 and request.url.query else '')
            return RedirectResponse('/login?next='+quote(target,safe=''),status_code=303,headers=PRIVATE)
        if status!=200:
            return error(status)
        response = await handler(request)
        response.headers.update(PRIVATE)
        return response
    return Route(path,guarded,methods=methods,name=handler.__name__)


async def admin_page(request):
    return mcp_endpoint.auth_page(ADMIN,site(request)[0].issuer)


async def management(request):
    ctx = site(request)
    if not ctx:
        return error(503)
    _,origin,cookie = ctx
    digest = cookie_digest(request,cookie)
    if not digest:
        return error(401)
    if (request.headers.get('sec-fetch-site','same-origin')!='same-origin'
            or request.headers.getlist('origin') not in ([],[origin])):
        return error(403)
    action = 'me' if request.url.path=='/auth/web/me' else 'list'
    addresses,premium,deadline = [],False,None
    if request.method=='POST':
        if not same_site(request,origin):
            return error(403)
        if request.headers.get('content-type','').split(';')[0]!='application/json':
            return error(400)
        try:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw)+len(chunk)>16384:
                    return error(400)
                raw.extend(chunk)
            data = json.loads(raw)
            action = data['action']
            if action not in ('allow','update','suspend','restore','logout','cancel'):
                return error(400)
            values = data['emails']
            if not isinstance(values,list) or not 1<=len(values)<=50:
                return error(400)
            addresses = list(dict.fromkeys(v.strip().lower() for v in values))
            if any(len(v)>254 or not re.fullmatch(r'[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+',v) or '\x00' in v
                   for v in addresses):
                return error(400)
            if action in ('allow','update'):
                premium = data['premium']
                if not isinstance(premium,bool):
                    return error(400)
                if data.get('until'):
                    deadline = date.fromisoformat(data['until'])
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError):
            return error(400)
    try:
        result = await run_in_threadpool(query,'SELECT mcp_api.web_manage(%s,%s,%s,%s,%s)',
                                         [digest,action,addresses,premium,deadline])
    except Exception:
        return error(503)
    if not isinstance(result,dict):
        return error(503)
    if 'status' in result:
        return error(result['status'] if result['status'] in ERRORS else 503)
    return JSONResponse(result,headers=PRIVATE)


routes = [
    Route('/login',login),
    Route('/auth/web/config',config),
    Route('/auth/web/session',session,methods=['POST','DELETE']),
    Route('/auth/web/providers',providers),
    Route('/auth/web/social',social_start,methods=['POST']),
    Route('/auth/web/callback',callback),
    Route('/auth/web/me',management),
    Route('/auth/web/members',management,methods=['GET','POST']),
    private_route('/admin',admin_page,operation='admin'),
]
