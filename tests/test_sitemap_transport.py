"""Transport regression: large immutable XML and Connection: close on Windows."""
import asyncio
import hashlib
import os
import socket
import threading
import time
from dataclasses import replace
from urllib.request import HTTPHandler, OpenerDirector, Request

import pytest
import uvicorn
from starlette.background import BackgroundTask

from config import Settings
from main import create_app
from sitemap import SitemapResponse


@pytest.mark.parametrize('size', [0, 65536, 65537, 1_970_123])
def test_asgi_frames_are_bounded_complete_and_content_length_matches(size):
    payload = (b'<url><loc>https://example.org/paper</loc></url>' * (size // 40 + 1))[:size]
    finished = []
    response = SitemapResponse(payload, media_type='application/xml',
                               background=BackgroundTask(lambda: finished.append(True)))
    messages = []
    async def send(message):
        messages.append(message)
    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}
    asyncio.run(response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send))
    assert messages[0]['type'] == 'http.response.start'
    assert dict(messages[0]['headers'])[b'content-length'] == str(len(payload)).encode()
    frames = messages[1:]
    assert all(frame['type'] == 'http.response.body' and len(frame['body']) <= 65536 for frame in frames)
    assert all(frame.get('more_body') for frame in frames[:-1])
    assert not frames[-1].get('more_body', False)
    assert b''.join(frame['body'] for frame in frames) == payload
    assert response.body == payload and finished == [True]


def test_transport_checkpoints_allow_other_tasks_to_run_between_body_frames():
    async def run():
        ticks = 0
        observed = []
        async def heartbeat():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0)
        async def send(message):
            if message['type'] == 'http.response.body':
                observed.append(ticks)
        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        pump = asyncio.create_task(heartbeat())
        try:
            response = SitemapResponse(b'x' * (8 * 65536 + 1))
            await response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send)
        finally:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)
        assert len(observed) == 10  # Nine data frames and the terminal empty frame.
        assert all(after > before for before, after in zip(observed, observed[1:]))
    asyncio.run(run())


def test_large_connection_close_response_through_application(client):
    payload = b'<urlset>' + b'<url><loc>https://example.org/paper</loc></url>' * 45000 + b'</urlset>'
    @client.app.get('/transport-regression.xml')
    def large_xml():
        return SitemapResponse(payload, media_type='application/xml', headers={'Cache-Control': 'no-cache'})
    result = client.get('/transport-regression.xml', headers={'Connection': 'close'})
    assert result.status_code == 200
    assert int(result.headers['Content-Length']) == len(payload)
    assert result.content == payload


@pytest.mark.skipif(os.environ.get('NEUROREADOUT_TRANSPORT_TESTS') != '1',
                   reason='Opt-in native TCP stress; Windows baseline FileResponse also intermittently times out. See docs/SITEMAPS.md.')
@pytest.mark.parametrize('server_run', range(5))
def test_large_xml_survives_repeated_connection_close_in_real_server(store, tmp_path, server_run):
    payload = b'<?xml version="1.0"?><urlset>' + b'<url><loc>https://example.org/paper</loc></url>' * 45000 + b'</urlset>'
    expected = hashlib.sha256(payload).digest()
    settings = replace(Settings.from_env(), database_path=store.path, sitemap_dir=tmp_path/'maps')
    app = create_app(settings, store)
    @app.get('/transport-regression.xml')
    def large_xml():
        return SitemapResponse(payload, media_type='application/xml', headers={'Cache-Control': 'no-cache'})
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', lifespan='off', access_log=False))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        assert server.started
        # This loopback HTTP test needs no HTTPS handler, system trust store or
        # inherited SSL key-log file (some Windows security products configure one).
        opener = OpenerDirector()
        opener.add_handler(HTTPHandler())
        for _ in range(20):
            request = Request(f'http://127.0.0.1:{port}/transport-regression.xml', headers={'Connection': 'close'})
            with opener.open(request, timeout=10) as result:
                assert result.status == 200
                assert int(result.headers['Content-Length']) == len(payload)
                assert hashlib.sha256(result.read()).digest() == expected
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
    assert not thread.is_alive()
