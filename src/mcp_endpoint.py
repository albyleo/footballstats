"""OAuth protected, stateless Streamable HTTP endpoint. Disabled until configured."""
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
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
LOG = logging.getLogger(__name__)
CONSENT = Path(__file__).resolve().with_name('mcp_consent.html')
RESET_PASSWORD = CONSENT.with_name('reset_password.html')
ASSISTANTS = 'chatgpt,claude'


@dataclass(frozen=True)
class Resource:
    origin: str
    issuer: str

    @property
    def resource(self):
        return self.origin+'/mcp'

    @property
    def metadata(self):
        return self.origin+'/.well-known/oauth-protected-resource/mcp'


@dataclass(frozen=True)
class Settings(Resource):
    clients: dict | None  # None selects a grant registry in PostgreSQL.
    publishable: str
    include_claude: bool = False

    @property
    def registry(self):
        # Only these two fixed SQL identifiers can be used, never an environment value.
        return 'mcp_api.assistant_clients' if self.include_claude else 'mcp_api.chatgpt_clients'


def _value(name):
    value = os.getenv(name,'').strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        value = value[1:-1].strip()
    return value


def _invalid(name):
    # Never include environment values, request headers, tokens or exception details.
    LOG.warning('MyCombo MCP configuration: check %s',name)
    return None


def resource_settings(*,dashboard=False):
    """Public OAuth discovery must not depend on database logins or registered clients."""
    if os.getenv('FOOTBALL_STORAGE')!='supabase':
        return _invalid('FOOTBALL_STORAGE')
    if not dashboard and os.getenv('FOOTBALL_PREMIUM_MODE','open')!='open':
        return _invalid('FOOTBALL_PREMIUM_MODE')
    origin = _value('MCP_ORIGIN').rstrip('/').removesuffix('/mcp')
    issuer = _value('MCP_ISSUER').rstrip('/')
    if not re.fullmatch(r'https://[a-z0-9.-]+',origin):
        return _invalid('MCP_ORIGIN')
    if re.fullmatch(r'https://[a-z0-9]+\.supabase\.co',issuer):
        issuer += '/auth/v1'
    if not re.fullmatch(r'https://[a-z0-9]+\.supabase\.co/auth/v1',issuer):
        return _invalid('MCP_ISSUER')
    return Resource(origin,issuer)


def publishable_key():
    public = _value('MCP_PUBLISHABLE_KEY')
    if not re.fullmatch(r'sb_publishable_[a-zA-Z0-9_-]+',public):
        return _invalid('MCP_PUBLISHABLE_KEY')
    return public


def settings(resource=None):
    resource = resource or resource_settings()
    if not resource:
        return None
    for name in ('MCP_RUNTIME_DATABASE_URL','FOOTBALL_DATABASE_URL'):
        if not os.getenv(name,'').strip():
            return _invalid(name)
    public = publishable_key()
    if not public:
        return None
    try:
        raw = _value('MCP_OAUTH_CLIENTS')
        registered = raw in ('chatgpt',ASSISTANTS)
        clients = None if registered else json.loads(raw)
        if not registered and not (isinstance(clients,dict) and clients
                and all(str(UUID(cid))==cid and re.fullmatch(r'https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_./-]+',url)
                        for cid,url in clients.items())):
            return _invalid('MCP_OAUTH_CLIENTS')
    except (ValueError,TypeError):
        return _invalid('MCP_OAUTH_CLIENTS')
    return Settings(resource.origin,resource.issuer,clients,public,include_claude=raw==ASSISTANTS)


def valid_host(cfg,headers):
    if not cfg:
        return False
    hosts = headers.getlist('host')
    if len(hosts)!=1 or hosts[0].lower() not in (cfg.origin[8:],cfg.origin[8:]+':443'):
        _invalid('MCP_ORIGIN (Host mismatch)')
        return False
    return True


async def discovery(request):
    cfg = resource_settings()
    if not valid_host(cfg,request.headers):
        return Response(status_code=404,headers=NO_STORE)
    return JSONResponse(dict(resource=cfg.resource,resource_name='MyCombo',
                        authorization_servers=[cfg.issuer],bearer_methods_supported=['header'],
                        scopes_supported=['openid']),headers=NO_STORE)


def consent_clients(cfg):
    if cfg.clients is not None:
        return cfg.clients
    with cloud_store.connect('MCP_RUNTIME_DATABASE_URL') as conn:
        rows = conn.execute(f'SELECT client_id, callback FROM {cfg.registry}(%s)',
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
    return auth_page(CONSENT,cfg.issuer)


def auth_page(page,issuer):
    policy = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
              "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
              "connect-src 'self' "+issuer.split('/auth/')[0])
    return FileResponse(page,headers={**NO_STORE,'Content-Security-Policy':policy,
                        'Referrer-Policy':'no-referrer','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY'})


async def reset_password(request):
    # Recovery is handled directly by Supabase Auth. No DB connection or OAuth grant required.
    resource = resource_settings(dashboard=True)
    if not valid_host(resource,request.headers):
        return Response(status_code=404,headers=NO_STORE)
    if request.url.path.endswith('/config'):
        key = publishable_key()
        if not key:
            return Response(status_code=503,headers=NO_STORE)
        return JSONResponse(dict(issuer=resource.issuer,publishable=key),headers=NO_STORE)
    return auth_page(RESET_PASSWORD,resource.issuer)


@lru_cache(maxsize=2)
def jwks(issuer):
    import jwt
    return jwt.PyJWKClient(issuer+'/.well-known/jwks.json',lifespan=300,timeout=4)


def verified_claims(token,issuer,audience,required):
    """Same pinned keys, distinct audiences and required claims for web and OAuth."""
    import jwt
    try:
        header = jwt.get_unverified_header(token)
        if header.get('alg') not in ('ES256','RS256') or not isinstance(header.get('kid'),str):
            return None
        # Resolve only against the pinned issuer. Unknown key ids cannot trigger forced refreshes.
        key = next((k for k in jwks(issuer).get_signing_keys() if k.key_id==header['kid']
                    and k.algorithm_name==header['alg']),None)
        if key is None:
            return None
        claims = jwt.decode(token,key.key,algorithms=[key.algorithm_name],issuer=issuer,
                            audience=audience,options={'strict_aud':True,
                            'require':['sub','exp','iat','iss','aud',*required]})
        if claims.get('role')!='authenticated' or claims.get('is_anonymous') is not False:
            return None
        return claims
    except jwt.PyJWKClientConnectionError:
        raise cloud_store.StorageUnavailable('OAuth unavailable') from None
    except (jwt.PyJWTError,ValueError,TypeError,AttributeError,OverflowError):
        return None


def authenticate(token,cfg):
    claims = verified_claims(token,cfg.issuer,cfg.resource,['client_id'])
    if not claims or claims.get('mycombo_read') is not True:
        return None
    try:
        client = claims['client_id']
        if cfg.clients is not None and client not in cfg.clients:
            return None
        return UUID(claims['sub']),UUID(client)
    except (ValueError,TypeError,AttributeError):
        return None


def admit(token,cfg):
    identity = authenticate(token,cfg)
    if identity is None:
        return None
    with cloud_store.connect('MCP_RUNTIME_DATABASE_URL') as conn:
        if cfg.clients is None:
            # One DB round trip. Check the active OAuth client AND the exact
            # user/client/resource grant before any tool, including cache hits.
            row = conn.execute(f'''SELECT mcp_api.admit(%s,%s,%s)
                WHERE EXISTS (SELECT 1 FROM {cfg.registry}(%s) WHERE client_id=%s)''',
                [*identity,cfg.resource,cfg.resource,identity[1]]).fetchone()
            return row[0] if row else -1
        return conn.execute('SELECT mcp_api.admit(%s,%s,%s)',[*identity,cfg.resource]).fetchone()[0]


class RemoteMCP:
    async def __call__(self,scope,receive,send):
        headers = Headers(scope=scope)
        resource = resource_settings()
        async def reject(status,extra=None):
            await Response(status_code=status,headers={**NO_STORE,**(extra or {})})(scope,receive,send)
        if not valid_host(resource,headers):
            return await reject(404)
        if headers.getlist('origin') not in ([],[resource.origin]) or scope.get('query_string'):
            return await reject(403)
        challenge = {'WWW-Authenticate':f'Bearer resource_metadata="{resource.metadata}", scope="openid"'}
        if scope['method'] != 'POST':
            return await reject(405,{'Allow':'POST',**challenge})
        cfg = settings(resource)
        auth = headers.getlist('authorization')
        match = re.fullmatch(r'Bearer ([a-z0-9_.-]{10,8192})',auth[0],re.I) if len(auth)==1 else None
        if not match:
            return await reject(401,challenge)
        if not cfg:
            return await reject(503)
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
        security = TransportSecuritySettings(allowed_hosts=[cfg.origin[8:],cfg.origin[8:]+':443'],
                                             allowed_origins=[cfg.origin])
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
          Route('/auth/reset-password',reset_password),
          Route('/auth/reset-password/config',reset_password),
          Route('/.well-known/oauth-protected-resource/mcp',discovery),
          Route('/.well-known/oauth-protected-resource',discovery),
          Route('/oauth/consent',consent),Route('/oauth/consent/config',consent)]
