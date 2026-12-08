"""Pin an entire HTTP response (including streamed exports) to one published dataset."""
from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from stock_agents.common.config import load_settings
from stock_agents.storage.publication import current, dataset
from stock_agents.jobs.queue import sync_engine


def enabled():
    return load_settings().env('ATOMIC_MARKET_PUBLICATION','false').lower()=='true'


class PublishedMarket:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or not enabled():
            return await self.app(scope,receive,send)
        path=scope.get('path','')
        # Control-plane and authentication stay independent of research publication.
        if path.startswith(('/admin','/_admin','/health','/market-release','/login','/logout','/signup','/register','/me','/account','/verify-email','/resend-verification','/forgot-password','/reset-password','/change-password','/docs','/openapi','/static','/screener/market-status')):
            return await self.app(scope,receive,send)
        # A dated operational report is published independently of the EOD generation.
        if path == "/screener/technical-coverage":
            return await self.app(scope,receive,send)
        # US observations have their own provider timestamps and do not belong to an NSE release.
        if path.startswith(('/us/', '/company-description/us/')):
            return await self.app(scope,receive,send)
        headers=dict(scope['headers'])
        version=headers.get(b'x-market-release',b'').decode()
        # The news feed is collected intraday. Explicit release requests still
        # read the archived headlines used by that research snapshot.
        if not version and (path == '/company-news' or path.startswith('/company-news/')):
            return await self.app(scope,receive,send)
        try:
            release=await run_in_threadpool(current,sync_engine(),version or None)
        except ValueError:
            return await JSONResponse({'detail':'Invalid market release'},status_code=400)(scope,receive,send)
        if not release:
            return await JSONResponse({'detail':'No complete published market dataset is available. Check Admin.'},status_code=503)(scope,receive,send)
        async def published_send(message):
            if message['type']=='http.response.start':
                message['headers']=[*message.get('headers',[]),(b'x-market-release',release['schema_name'].encode())]
            await send(message)
        with dataset(release['schema_name']):
            await self.app(scope,receive,published_send)
