"""Bound mutation bodies before parsing JSON, including chunked transfer requests."""
from starlette.responses import JSONResponse


class RequestBodyLimit:
    def __init__(self, app, limit=131072):
        self.app, self.limit = app, limit

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in ('POST', 'PUT', 'PATCH'):
            return await self.app(scope, receive, send)
        limit = 5 * 1024 * 1024 if scope.get('path') == '/api/admin/pages/media' and scope['method'] == 'POST' else self.limit
        if scope.get('path') == '/api/discovery':
            limit = 8192
        length = dict(scope.get('headers', [])).get(b'content-length')
        try:
            if length is not None and (int(length) < 0 or int(length) > limit):
                return await JSONResponse({'detail': 'Request too large'}, status_code=413)(scope, receive, send)
        except ValueError:
            return await JSONResponse({'detail': 'Invalid Content-Length'}, status_code=400)(scope, receive, send)
        body = bytearray()
        while True:
            event = await receive()
            if event['type'] == 'http.disconnect':
                return
            body.extend(event.get('body', b''))
            if len(body) > limit:
                return await JSONResponse({'detail': 'Request too large'}, status_code=413)(scope, receive, send)
            if not event.get('more_body', False):
                break
        delivered = False
        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': bytes(body), 'more_body': False}
            return await receive()
        await self.app(scope, replay, send)
