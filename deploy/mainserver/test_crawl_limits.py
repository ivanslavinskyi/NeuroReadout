"""Exercise both nginx vhosts against a loopback fixture with controllable requests.

No requests reach the application or production vhost. Run on Linux with nginx;
other environments skip this integration test. X-Test-Peer is trusted ONLY in
this isolated fixture to simulate verified IPv4/IPv6 crawler peers.
"""
from contextlib import contextmanager
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).parent
CRAWLERS = ('66.249.66.1', '2001:4860:4801:10::1')


def policy(template):
    source = (ROOT / template).read_text(encoding='utf-8')
    maps = source.split('server {', 1)[0]
    # Only the public server directives. The login location has its own budget.
    server = source.split('    access_log /var/log/nginx/neuroreadout.access.log;', 1)[1]
    limits = '\n'.join(line for line in server.split('    location ', 1)[0].splitlines()
                       if line.strip().startswith(('limit_req', 'limit_conn')))
    return maps, limits


class PolicyTests(unittest.TestCase):
    def test_http_and_tls_share_public_policy(self):
        plain, secure = (policy(t) for t in ('nginx-http.conf', 'nginx-tls.conf'))
        self.assertEqual(plain[0].split('limit_req_zone', 1)[1], secure[0].split('limit_req_zone', 1)[1])
        self.assertEqual(plain[1], secure[1])
        self.assertIn('limit_req zone=neuroreadout_catalogue ', secure[1])
        self.assertNotIn('neuroreadout_login', secure[1])
        self.assertNotIn('$http_user_agent', secure[0])
        self.assertNotIn('X-Test-Peer', secure[0])


@contextmanager
def upstream():
    entered = threading.Event()
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.endswith('&hold=1'):
                entered.set()
                release.wait(timeout=10)
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'ok')

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        loop = threading.Thread(target=server.serve_forever, daemon=True)
        loop.start()
        try:
            yield server.server_port, entered, release
        finally:
            release.set()
            server.shutdown()
            loop.join(timeout=5)


@unittest.skipUnless(shutil.which('nginx'), 'nginx required for integration test')
class CrawlLimitTests(unittest.TestCase):
    def test_public_crawling_and_filtered_abuse(self):
        for template in ('nginx-http.conf', 'nginx-tls.conf'):
            with self.subTest(template=template), tempfile.TemporaryDirectory() as directory, upstream() as fixture:
                self.check_template(template, Path(directory), *fixture)

    def check_template(self, template, directory, upstream_port, entered, release):
        maps, limits = policy(template)
        self.assertIn('geo $neuroreadout_google_crawler {', maps)
        self.assertNotIn('$http_user_agent', maps)
        ranges = directory / 'google.geo'
        ranges.write_text('default 0;\n66.249.66.0/27 1;\n2001:4860:4801:10::/64 1;\n')
        maps = maps.replace('/etc/nginx/snippets/neuroreadout-google-crawlers.geo', str(ranges))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        config = directory / 'nginx.conf'
        config.write_text((('user root;\n' if os.geteuid() == 0 else '') + '''
worker_processes 1;
daemon off;
master_process off;
pid PID;
error_log ERROR warn;
events { worker_connections 128; }
http {
    access_log off;
    client_body_temp_path ROOT/body;
    proxy_temp_path ROOT/proxy;
    fastcgi_temp_path ROOT/fastcgi;
    uwsgi_temp_path ROOT/uwsgi;
    scgi_temp_path ROOT/scgi;
    MAPS
    server {
        listen 127.0.0.1:PORT;
        set_real_ip_from 127.0.0.1;
        real_ip_header X-Test-Peer;
        LIMITS
        location / { proxy_pass http://127.0.0.1:BACKEND; }
    }
}
''').replace('PID', str(directory / 'pid')).replace('ERROR', str(directory / 'error.log'))
            .replace('LIMITS', limits).replace('BACKEND', str(upstream_port))
            .replace('MAPS', maps).replace('PORT', str(port)).replace('ROOT', str(directory)))
        cmd = ['nginx', '-p', str(directory) + '/', '-e', 'stderr', '-c', str(config)]
        subprocess.run(cmd + ['-t'], check=True, capture_output=True)
        process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        def begin(path, *, peer='198.51.100.1', agent='test'):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
            connection.request('GET', path, headers={'X-Test-Peer': peer, 'User-Agent': agent})
            return connection

        def finish(connection):
            try:
                response = connection.getresponse()
                response.read()
                return response.status
            finally:
                connection.close()

        def request(path, **kwargs):
            return finish(begin(path, **kwargs))

        @contextmanager
        def busy(path, count):
            connections = []
            release.clear()
            try:
                for i in range(count):
                    entered.clear()
                    connections.append(begin(path + '&hold=1', peer=f'203.0.113.{i + 1}'))
                    self.assertTrue(entered.wait(timeout=2), (path, i))
                yield
            finally:
                release.set()
                for connection in connections:
                    self.assertEqual(finish(connection), 200, path)

        try:
            for attempt in range(50):
                try:
                    request('/')
                    break
                except OSError:
                    if attempt == 49:
                        raise
                    time.sleep(.02)
            # Exceed the former allowance, including default form and paging URLs.
            public = ['/', '/topics/glioma', '/topics/epilepsy?offset=40&limit=20',
                      '/?offset=20', '/?limit=100&offset=100', '/?utm_source=test',
                      '/?q=&source=&order=desc&sort_by=date', '/topics/glioma?category_id=1',
                      '/rss.xml', '/api/articles?offset=20', '/articles/123-paper?q=x',
                      '/sitemap.xml', '/sitemap-catalogue-1.xml', '/robots.txt',
                      '/static/brain-mark-46.webp', '/health', '/api/discovery']
            for _ in range(3):
                for path in public:
                    self.assertEqual(request(path), 200, path)
            # Saturate independent budgets across different client IPs. Both
            # verified address families must still get through every full pool.
            for path, count in [('/api/export/csv?q=a', 1), ('/api/export/json?q=a&limit=20', 2),
                                ('/?q=a&qv=2', 6), ('/api/articles/100/citation?format=ris', 12)]:
                with busy(path, count):
                    self.assertEqual(request(path, peer='198.51.100.201'), 429, path)
                    self.assertEqual(request('/'), 200)
                    self.assertEqual(request('/sitemap.xml'), 200)
                    for peer in CRAWLERS:
                        self.assertEqual(request(path, peer=peer), 200, (peer, path))
                    if count == 1:
                        self.assertEqual(request('/api/export/json?q=a&limit=20'), 200)
                if count != 1:
                    self.assertEqual(request(path), 200, path)

            # Requests without a page size share one slow export rate across
            # both encodings. The RSS and legacy search budgets are separate.
            for paths in [('/api/export/json?q=test', '/api/export/csv?q=test'),
                          ('/rss.xml?q=brain', '/rss.xml?keyword=EEG'),
                          ('/?q=brain', '/topics/glioma?q=brain', '/api/articles?q=brain&qv=1')]:
                statuses = [request(path, peer=f'192.0.2.{i}') for i, path in enumerate(paths * 3, 1)]
                if not paths[0].startswith('/api/export/'):
                    self.assertEqual(statuses[0], 200, paths)
                self.assertIn(429, statuses, paths)
                for peer in CRAWLERS:
                    for path in paths:
                        self.assertEqual(request(path, peer=peer), 200, (peer, path))
            self.assertEqual(request('/api/export/csv?q=a&limit=20'), 200)
            self.assertEqual(request('/?qv=2&q=brain'), 200)

            filtered = ['/?q=brain', '/?keyword=brain', '/?category_id=1', '/?source=PubMed',
                        '/?study_design=observational', '/?study_system=human', '/?method=fmri',
                        '/?condition=epilepsy', '/?sort_by=relevance', '/?order=asc',
                        '/topics/glioma?q=brain', '/api/articles/?source=arXiv', '/rss.xml?q=brain',
                        '/?offset=20&q=&q=brain', '/topics/epilepsy?sort_by=id']
            # qv=2 exercises the per-IP rule independently of the global
            # legacy-link limit, which may already be exhausted.
            for index, path in enumerate(filtered):
                if not path.startswith('/rss.xml'):
                    path += '&qv=2'
                statuses = [request(path, peer=f'198.51.100.{index + 2}') for _ in range(14)]
                if not path.startswith('/rss.xml'):
                    self.assertEqual(statuses[0], 200, path)
                self.assertIn(429, statuses, path)
            # Exhausted filter allowance must never block the indexable catalogue.
            for path in public:
                self.assertEqual(request(path, peer='198.51.100.2'), 200, path)
            for peer in CRAWLERS:
                for path in filtered * 2:
                    self.assertEqual(request(path, peer=peer), 200, (peer, path))
            statuses = [request('/?q=brain&qv=2', peer='198.51.100.100', agent='Googlebot') for _ in range(14)]
            self.assertIn(429, statuses, 'Spoofed User-Agent must not bypass limits')
        finally:
            process.terminate()
            process.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main()
