"""OAuth protected, stateless Streamable HTTP endpoint. Disabled until configured."""
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import re
from uuid import UUID

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route
from pathlib import Path

import cloud_store

NO_STORE = {'Cache-Control':'no-store'}
CONSENT = Path(__file__).resolve().with_name('mcp_consent.html')


@dataclass(frozen=True)
class Settings:
    origin: str
    issuer: str
    clients: dict | None  # None selects the explicit ChatGPT grant registry.
    publishable: str

    @property
    def resource(self):
        return self.origin+'/mcp'

    @property
    def metadata(self):
        return self.origin+'/.well-known/oauth-protected-resource/mcp'


def settings():
    if (os.getenv('FOOTBALL_STORAGE')!='supabase' or os.getenv('FOOTBALL_PREMIUM_MODE','open')!='open'
        or not os.getenv('MCP_RUNTIME_DATABASE_URL') or not os.getenv('FOOTBALL_DATABASE_URL')):
        return None
    origin = os.getenv('MCP_ORIGIN','').rstrip('/')
    issuer = os.getenv('MCP_ISSUER','').rstrip('/')
    public = os.getenv('MCP_PUBLISHABLE_KEY','')
    try:
        raw = os.getenv('MCP_OAUTH_CLIENTS','{}').strip()
        clients = None if raw == 'chatgpt' else json.loads(raw)
        if not (re.fullmatch(r'https://[a-z0-9.-]+',origin)
                and re.fullmatch(r'https://[a-z0-9]+\.supabase\.co/auth/v1',issuer)
                and re.fullmatch(r'sb_publishable_[a-zA-Z0-9_-]+',public)):
            return None
        if raw != 'chatgpt' and not (isinstance(clients,dict) and clients
                and all(str(UUID(cid))==cid and re.fullmatch(r'https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]+',url)
                        for cid,url in clients.items())):
            return None
    except (ValueError,TypeError):
        return None
    return Settings(origin,issuer,clients,public)


def valid_host(cfg,headers):
    return cfg and headers.getlist('host')==[cfg.origin[8:]]


async def discovery(request):
    cfg = settings()
    if not valid_host(cfg,request.headers):
        return Response(status_code=404,headers=NO_STORE)
    return JSONResponse(dict(resource=cfg.resource,resource_name='MyCombo',
                        authorization_servers=[cfg.issuer],bearer_methods_supported=['header'],
                        scopes_supported=['openid']),headers=NO_STORE)


def consent_clients(cfg):
    if cfg.clients is not None:
        return cfg.clients
    with cloud_store.connect('MCP_RUNTIME_DATABASE_URL') as conn:
        rows = conn.execute('SELECT client_id, callback FROM mcp_api.chatgpt_clients(%s)',
                            [cfg.resource]).fetchall()
    return {str(cid): callback for cid,callback in rows}


async def consent(request):
    cfg = settings()
    if not valid_host(cfg,request.headers):
        return Response(status_code=404,headers=NO_STORE)
    if request.url.path.endswith('/config'):
        try:
            clients = await run_in_threadpool(consent_clients,cfg)
        except Exception:
            return Response(status_code=503,headers=NO_STORE)
        return JSONResponse(dict(issuer=cfg.issuer,clients=clients,publishable=cfg.publishable),headers=NO_STORE)
    policy = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
              "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
              "connect-src 'self' "+cfg.issuer.split('/auth/')[0])
    return FileResponse(CONSENT,headers={**NO_STORE,'Content-Security-Policy':policy,
                        'Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY'})


@lru_cache(maxsize=2)
def jwks(issuer):
    import jwt
    return jwt.PyJWKClient(issuer+'/.well-known/jwks.json',lifespan=300,timeout=4)


def authenticate(token,cfg):
    import jwt
    try:
        header = jwt.get_unverified_header(token)
        if header.get('alg') not in ('ES256','RS256') or not isinstance(header.get('kid'),str):
            return None
        # Resolve only against the pinned issuer. Unknown key ids cannot trigger forced refreshes.
        key = next((k for k in jwks(cfg.issuer).get_signing_keys() if k.key_id==header['kid']
                    and k.algorithm_name==header['alg']),None)
        if key is None:
            return None
        claims = jwt.decode(token,key.key,algorithms=[key.algorithm_name],issuer=cfg.issuer,
                            audience=cfg.resource,options={'strict_aud':True,
                            'require':['sub','exp','iat','iss','aud','client_id']})
        client = claims['client_id']
        if (claims.get('role')!='authenticated' or claims.get('is_anonymous') is not False
                or claims.get('mycombo_read') is not True
                or (cfg.clients is not None and client not in cfg.clients)):
            return None
        return UUID(claims['sub']),UUID(client)
    except jwt.PyJWKClientConnectionError:
        raise cloud_store.StorageUnavailable('OAuth unavailable') from None
    except (jwt.PyJWTError,ValueError,TypeError,AttributeError,OverflowError):
        return None


def admit(token,cfg):
    identity = authenticate(token,cfg)
    if identity is None:
        return None
    with cloud_store.connect('MCP_RUNTIME_DATABASE_URL') as conn:
        if cfg.clients is None:
            # One DB round trip. Check the active OAuth client AND the exact
            # user/client/resource grant before any tool, including cache hits.
            row = conn.execute('''SELECT mcp_api.admit(%s,%s,%s)
                WHERE EXISTS (SELECT 1 FROM mcp_api.chatgpt_clients(%s) WHERE client_id=%s)''',
                [*identity,cfg.resource,cfg.resource,identity[1]]).fetchone()
            return row[0] if row else -1
        return conn.execute('SELECT mcp_api.admit(%s,%s,%s)',[*identity,cfg.resource]).fetchone()[0]


class RemoteMCP:
    async def __call__(self,scope,receive,send):
        headers = Headers(scope=scope)
        cfg = settings()
        async def reject(status,extra=None):
            await Response(status_code=status,headers={**NO_STORE,**(extra or {})})(scope,receive,send)
        if not valid_host(cfg,headers):
            return await reject(404)
        if headers.getlist('origin') not in ([],[cfg.origin]) or scope.get('query_string'):
            return await reject(403)
        if scope['method'] != 'POST':
            return await reject(405,{'Allow':'POST'})
        challenge = {'WWW-Authenticate':f'Bearer resource_metadata="{cfg.metadata}", scope="openid"'}
        auth = headers.getlist('authorization')
        match = re.fullmatch(r'Bearer ([a-z0-9_.-]{10,8192})',auth[0],re.I) if len(auth)==1 else None
        if not match:
            return await reject(401,challenge)
        try:
            rev = await run_in_threadpool(admit,match[1],cfg)
        except Exception:
            return await reject(503,{'Retry-After':'15'})
        if rev is None:
            return await reject(401,challenge)
        if rev == -1:
            return await reject(403)
        if rev == -2:
            return await reject(429,{'Retry-After':str(60-datetime.now(timezone.utc).second)})
        from mcp.server.transport_security import TransportSecuritySettings
        from mcp_tools import api, revision
        security = TransportSecuritySettings(allowed_hosts=[cfg.origin[8:]],allowed_origins=[cfg.origin])
        transport = api.streamable_http_app(stateless_http=True,json_response=True,
                    transport_security=security,max_request_body_size=16384)
        token = revision.set(rev)
        async def private_send(message):
            if message['type']=='http.response.start':
                message['headers'] = [(k,v) for k,v in message.get('headers',[]) if k.lower()!=b'cache-control']
                message['headers'].append((b'cache-control',b'no-store'))
            await send(message)
        try:
            # One independent transport per call, even on runtimes without ASGI lifespan.
            async with transport.router.lifespan_context(transport):
                await transport(scope,receive,private_send)
        finally:
            revision.reset(token)


routes = [Route('/mcp',RemoteMCP()),
          Route('/.well-known/oauth-protected-resource/mcp',discovery),
          Route('/.well-known/oauth-protected-resource',discovery),
          Route('/oauth/consent',consent),Route('/oauth/consent/config',consent)]
