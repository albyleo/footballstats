"""Premium web assistant. Data access is always subject to the dashboard ACL."""
import json
import os
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

import ai_analysis
import ai_filters
import cloud_store
import cloudflare_ai
import mcp_endpoint
from mcp_analytics import SelectionError
import web_auth


async def page(request):
    return mcp_endpoint.auth_page(Path(__file__).with_name('web_ai.html'),web_auth.site(request)[0].issuer)


def build(digest,data):
    snapshot = cloud_store.SNAPSHOTS.get()
    if data is None:
        return dict(topics=ai_analysis.TOPICS,leagues=ai_analysis.catalog(snapshot),main_leagues=ai_filters.MAIN,
                    metrics={kind:{k:ai_analysis.LABELS[k] for k in keys}
                             for kind,keys in [('players',ai_analysis.analytics.PLAYER),
                                               ('teams',ai_analysis.analytics.TEAM)]},
                    models={name:model[1] for name,model in cloudflare_ai.MODELS.items()},
                    usage=cloudflare_ai.status(digest),revision=snapshot['revision'])
    return cloudflare_ai.assistance(digest,data,snapshot)


async def api(request):
    if os.getenv('FOOTBALL_PREMIUM_MODE','open')!='open':
        return web_auth.error(403)
    if request.url.query:
        return JSONResponse({'error':'Invia la domanda nel corpo della richiesta.'},400)
    data=None
    if request.method=='POST':
        if request.headers.get('content-type','').split(';')[0]!='application/json':
            return JSONResponse({'error':'Formato non valido.'},415)
        try:
            buf=bytearray()
            async for chunk in request.stream():
                if len(buf)+len(chunk)>4096:
                    return JSONResponse({'error':'Domanda troppo lunga.'},413)
                buf.extend(chunk)
            data=json.loads(buf)
            if not isinstance(data,dict) or data.get('model','local') not in ('local',*cloudflare_ai.MODELS):
                raise ValueError()
        except (ValueError,TypeError,RecursionError):
            return JSONResponse({'error':'Selezione non valida.'},400)
    digest=web_auth.cookie_digest(request,web_auth.site(request)[2])
    try:
        result=await run_in_threadpool(build,digest,data)
        if result.get('explanation',{}).get('state')=='denied':
            return web_auth.error(403)
        return JSONResponse(result)
    except SelectionError as exc:
        return JSONResponse({'error':str(exc)},400)
    except Exception:
        return JSONResponse({'error':'Archivio temporaneamente non disponibile. Riprova tra poco.'},503)


routes = [
    web_auth.private_route('/ai',page,operation='premium_page'),
    web_auth.private_route('/api/ai/options',api,operation='premium'),
    web_auth.private_route('/api/ai/ask',api,operation='premium',methods=['POST']),
]
