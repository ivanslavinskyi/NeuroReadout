"""Exercise the actual nginx maps and limiter against a loopback static fixture.

No requests reach the application or production vhost. Run on Linux with nginx;
other environments skip this integration test. X-Test-Peer is trusted ONLY in
this isolated fixture to simulate verified IPv4/IPv6 crawler peers.
"""
import http.client
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).parent


@unittest.skipUnless(shutil.which('nginx'), 'nginx required for integration test')
class CrawlLimitTests(unittest.TestCase):
    def test_public_crawling_and_filtered_abuse(self):
        for template in ('nginx-http.conf', 'nginx-tls.conf'):
            with self.subTest(template=template), tempfile.TemporaryDirectory() as directory:
                self.check_template(template, Path(directory))

    def check_template(self, template, directory):
        maps = (ROOT / template).read_text().split('server {', 1)[0]
        self.assertIn('geo $neuroreadout_google_crawler {', maps)
        self.assertNotIn('$http_user_agent', maps)
        ranges = directory / 'google.geo'
        ranges.write_text('default 0;\n66.249.66.0/27 1;\n2001:4860:4801:10::/64 1;\n')
        maps = maps.replace('/etc/nginx/snippets/neuroreadout-google-crawlers.geo', str(ranges))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        (directory / 'ok.txt').write_text('ok')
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
    MAPS
    server {
        listen 127.0.0.1:PORT;
        set_real_ip_from 127.0.0.1;
        real_ip_header X-Test-Peer;
        root ROOT;
        limit_req zone=neuroreadout_catalogue burst=10 nodelay;
        limit_req_status 429;
        location / { try_files /ok.txt =404; }
    }
}
''').replace('PID', str(directory / 'pid')).replace('ERROR', str(directory / 'error.log'))
            .replace('MAPS', maps).replace('PORT', str(port)).replace('ROOT', str(directory)))
        subprocess.run(['nginx', '-t', '-c', str(config)], check=True, capture_output=True)
        process = subprocess.Popen(['nginx', '-c', str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        def request(path, *, peer='198.51.100.1', agent='test'):
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
            try:
                connection.request('GET', path, headers={'X-Test-Peer': peer, 'User-Agent': agent})
                response = connection.getresponse()
                response.read()
                return response.status
            finally:
                connection.close()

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
                      '/sitemap.xml', '/robots.txt', '/static/brain-mark-46.webp']
            for _ in range(3):
                for path in public:
                    self.assertEqual(request(path), 200, path)
            filtered = ['/?q=brain', '/?keyword=brain', '/?category_id=1', '/?source=PubMed',
                        '/?study_design=observational', '/?study_system=human', '/?method=fmri',
                        '/?condition=epilepsy', '/?sort_by=relevance', '/?order=asc',
                        '/topics/glioma?q=brain', '/api/articles/?source=arXiv', '/rss.xml?q=brain',
                        '/?offset=20&q=&q=brain', '/topics/epilepsy?sort_by=id']
            for index, path in enumerate(filtered):
                statuses = [request(path, peer=f'198.51.100.{index + 2}') for _ in range(14)]
                self.assertEqual(statuses[0], 200, path)
                self.assertIn(429, statuses, path)
            # Exhausted filter allowance must never block the indexable catalogue.
            for path in public:
                self.assertEqual(request(path, peer='198.51.100.2'), 200, path)
            for peer in ('66.249.66.1', '2001:4860:4801:10::1'):
                for path in filtered * 2:
                    self.assertEqual(request(path, peer=peer), 200, (peer, path))
            statuses = [request('/?q=brain', peer='198.51.100.100', agent='Googlebot') for _ in range(14)]
            self.assertIn(429, statuses, 'Spoofed User-Agent must not bypass limits')
        finally:
            process.terminate()
            process.communicate(timeout=10)


if __name__ == '__main__':
    unittest.main()
