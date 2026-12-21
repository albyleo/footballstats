"""Read-only dashboard over saved provider data with Supabase-backed access control.

Run: python src/webapp.py --port 8078
Feed acquisition is a separate CLI process in scripts/fetch_provider.py.
"""
from __future__ import annotations

from datetime import datetime, timezone
import argparse
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import provider_stats
import cloud_store
import premium_stats
import forecasting
import mcp_endpoint
import web_auth
import web_ai
from web_auth import private_route
from public_report import public_report
from excel_export import export_excel
from report_cache import ReportCache
import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

STATIC = Path(__file__).resolve().parent / "static"
REPORT_CACHE = ReportCache()
PREMIUM_CACHE = ReportCache(max_entries=16)


class Assets(StaticFiles):
    def lookup_path(self,path):
        # Serve page templates through their routes, never as public static files.
        if path.lower().endswith('.html'):
            return '',None
        return super().lookup_path(path)


async def premium_page(request):
    return FileResponse(STATIC / 'premium.html', headers={'Cache-Control': 'no-cache'})


async def forecast_page(request):
    return FileResponse(STATIC / 'forecast.html', headers={'Cache-Control':'no-cache'})


async def forecast_report(request):
    headers = {'Cache-Control':'no-store'}
    if os.environ.get('FOOTBALL_PREMIUM_MODE', 'open') != 'open':
        return JSONResponse({'error':'Analisi Premium non disponibili.'},status_code=403,headers=headers)
    try:
        params = request.query_params
        if len(request.url.query)>2048 or any(len(v)>128 for v in params.values()):
            raise ValueError('Invalid filters')
        result = await run_in_threadpool(forecasting.report, params.get('league',''),
                                         params.get('season',''),params.get('team',''))
        return JSONResponse(result,headers=headers)
    except ValueError:
        return JSONResponse({'error':'Campionato, stagione o squadra non disponibili.'},status_code=400,headers=headers)
    except cloud_store.StorageUnavailable:
        return JSONResponse({'error':'Previsioni temporaneamente non disponibili.'},status_code=503,headers=headers)


async def premium_report(request):
    # Login and membership are enforced by private_route, even during the preview.
    if os.environ.get('FOOTBALL_PREMIUM_MODE', 'open') != 'open':
        return JSONResponse({'error': 'Analisi Premium non disponibili.'}, status_code=403, headers={'Cache-Control':'no-store'})
    p = request.query_params
    try:
        if len(request.url.query) > 2048 or any(len(v) > 128 for v in p.values()):
            raise ValueError('Invalid filters')
        args = (p.get('kind','teams'),p.get('league',''),p.get('season',''),p.get('entity',''),p.get('compare',''),
                p.get('metric','xg'),p.get('venue','all'),int(p.get('last_n','0')),p.get('basis','match'),float(p.get('threshold','1')))
        def read():
            if cloud_store.enabled():
                snapshot = cloud_store.SNAPSHOTS.get()
                return PREMIUM_CACHE.get(args, ('supabase',snapshot['revision'],datetime.now(timezone.utc).date().isoformat()), lambda: public_report(premium_stats.report(*args,snapshot=snapshot)))
            return PREMIUM_CACHE.get(args,(provider_stats.input_revision(),datetime.now(timezone.utc).date().isoformat()),lambda: public_report(premium_stats.report(*args)))
        body, etag, hit = await run_in_threadpool(read)
        headers = {'Cache-Control':'no-cache', 'ETag':etag, 'X-Report-Cache':'HIT' if hit else 'MISS'}
        if request.headers.get('if-none-match') == etag:
            return Response(status_code=304,headers=headers)
        return Response(body,media_type='application/json',headers=headers)
    except (ValueError,TypeError):
        return JSONResponse({'error':'Filtri non validi per questa analisi.'},status_code=400,headers={'Cache-Control':'no-store'})
    except cloud_store.StorageUnavailable:
        return JSONResponse({'error':'Archivio temporaneamente non disponibile.'},status_code=503,headers={'Cache-Control':'no-store'})


async def provider_page(request):
    return FileResponse(STATIC / "providers.html", headers={"Cache-Control": "no-cache"})


async def home_page(request):
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def documentation_page(request):
    return FileResponse(STATIC / "documentation.html", headers={"Cache-Control": "no-cache"})


async def provider_report(request):
    p = request.query_params
    try:
        if len(request.url.query) > 2048 or any(len(p.get(k, "")) > 128
                for k in ("league", "season", "team", "search")):
            raise ValueError("Filtri troppo lunghi")
        args = (p.get("kind", "players"), p.get("metric", "shots-on-target"),
                p.get("league", ""), p.get("season", ""), max(0, int(p.get("min_minutes", "0"))),
                p.get("team", ""), p.get("search", ""),
                max(0, min(100, int(p.get("last_n", "0")))), p.get("sort", "total"))

        def read_local():
            if cloud_store.enabled():
                snapshot = cloud_store.SNAPSHOTS.get()
                return REPORT_CACHE.get(args, ('supabase', snapshot['revision'],datetime.now(timezone.utc).date().isoformat()),
                                        lambda: public_report(provider_stats.report(*args, snapshot=snapshot)))
            return REPORT_CACHE.get(args, (provider_stats.input_revision(),datetime.now(timezone.utc).date().isoformat()),
                                    lambda: public_report(provider_stats.report(*args)))

        body, etag, hit = await run_in_threadpool(read_local)
        # ReportCache is server-side. The route sets private, no-store for browsers.
        headers = {"Cache-Control": "no-cache", "ETag": etag,
                   "X-Report-Cache": "HIT" if hit else "MISS"}
        candidates = [value.strip().removeprefix("W/") for value in
                      request.headers.get("if-none-match", "").split(",")]
        if etag in candidates or "*" in candidates:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type="application/json", headers=headers)
    except cloud_store.StorageUnavailable:
        return JSONResponse({'error': 'Archivio temporaneamente non disponibile.'}, status_code=503,
                            headers={'Cache-Control': 'no-store', 'Retry-After': '15'})
    except (ValueError, TypeError):
        return JSONResponse({"error": "Parametri non validi o dati non disponibili."}, status_code=400,
                            headers={"Cache-Control": "no-store"})


app = Starlette(routes=[
    *mcp_endpoint.routes,
    *web_auth.routes,
    *web_ai.routes,
    private_route('/premium/forecasting', forecast_page, operation='premium_page'),
    private_route('/api/premium/forecasting', forecast_report, operation='premium'),
    private_route('/premium', premium_page, operation='premium_page'),
    private_route('/api/premium/report', premium_report, operation='premium'),
    Route("/", home_page),
    private_route("/providers", provider_page, operation='page'),
    Route("/documentation", documentation_page),
    private_route("/api/providers/report", provider_report),
    private_route("/api/export.xlsx", export_excel, operation='export', methods=["POST"]),
    Mount("/static", Assets(directory=STATIC), name="static"),
])


def load_local_storage_config(path=None):
    """Use the local reader settings without loading importer or admin secrets."""
    if path is None:
        for filename in ('.env.supabase','.env.mcp','.env.ai'):
            load_local_storage_config(Path(__file__).resolve().parents[1] / filename)
        return
    path = Path(path)
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        key, separator, value = line.partition('=')
        key = key.strip()
        if separator and key in ('FOOTBALL_STORAGE', 'FOOTBALL_DATABASE_URL','MCP_RUNTIME_DATABASE_URL',
                                  'MCP_ORIGIN','MCP_ISSUER','MCP_PUBLISHABLE_KEY','MCP_OAUTH_CLIENTS',
                                  'CLOUDFLARE_ACCOUNT_ID','CLOUDFLARE_AI_TOKEN'):
            value = value.strip().strip('"\'')
            if value:
                os.environ.setdefault(key, value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8078)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    load_local_storage_config()
    print(f"Football UI -> http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
