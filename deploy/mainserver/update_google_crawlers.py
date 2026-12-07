"""Refresh nginx's Google common-crawler CIDRs from Google's HTTPS feed.

Run with --bootstrap before first installing the vhost; subsequent runs validate
and gracefully reload nginx. A failed fetch or validation keeps the last good list.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request

SOURCE = 'https://developers.google.com/static/crawling/ipranges/common-crawlers.json'
OUTPUT = Path('/etc/nginx/snippets/neuroreadout-google-crawlers.geo')
MAX_BYTES = 1_000_000


def render(payload):
    prefixes = payload.get('prefixes', [])
    if not isinstance(prefixes, list) or not 1 <= len(prefixes) <= 10000:
        raise ValueError('Invalid or empty crawler prefix list')
    networks = set()
    for entry in prefixes:
        if not isinstance(entry, dict) or len(entry) != 1:
            raise ValueError('Unexpected prefix entry')
        key, value = next(iter(entry.items()))
        if key not in ('ipv4Prefix', 'ipv6Prefix'):
            raise ValueError('Unknown prefix family')
        network = ipaddress.ip_network(value, strict=True)
        if network.version != (4 if key == 'ipv4Prefix' else 6):
            raise ValueError('Prefix family mismatch')
        # Reject accidental catch-all/private ranges instead of disabling limits.
        if not network.is_global or network.prefixlen < (16 if network.version == 4 else 32):
            raise ValueError('Unexpectedly broad or non-public crawler range')
        networks.add(network)
    lines = ['# Generated from ' + SOURCE, 'default 0;']
    lines.extend(f'{network} 1;' for network in sorted(
        networks, key=lambda n: (n.version, int(n.network_address), n.prefixlen)))
    return ('\n'.join(lines) + '\n').encode('ascii')


def fetch():
    request = urllib.request.Request(SOURCE, headers={'User-Agent': 'NeuroReadout crawler-list updater'})
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.geturl() != SOURCE:
            raise ValueError('Unexpected crawler-feed redirect')
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('Crawler feed exceeds size limit')
    return render(json.loads(data))


def atomic_write(path, data):
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def install(path, data, *, bootstrap=False, run=subprocess.run):
    previous = path.read_bytes() if path.exists() else None
    if previous == data:
        return False
    if bootstrap and previous is not None:
        raise ValueError('Bootstrap cannot replace an existing list; use normal validation')
    if not bootstrap and previous is None:
        raise ValueError('Bootstrap the crawler list before installing the vhost')
    atomic_write(path, data)
    if bootstrap:
        return True
    reload_attempted = False
    try:
        run(['nginx', '-t'], check=True, timeout=30)
        reload_attempted = True
        run(['systemctl', 'reload', 'nginx'], check=True, timeout=30)
    except Exception:
        atomic_write(path, previous)
        if reload_attempted:
            run(['nginx', '-t'], check=True, timeout=30)
            run(['systemctl', 'reload', 'nginx'], check=True, timeout=30)
        raise
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bootstrap', action='store_true')
    args = parser.parse_args()
    # Serialize timer/manual updates. Linux-only lock stays outside nginx includes.
    import fcntl
    with open('/run/lock/neuroreadout-google-crawlers.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        changed = install(OUTPUT, fetch(), bootstrap=args.bootstrap)
    print('Google crawler prefixes updated.' if changed else 'Google crawler prefixes unchanged.')


if __name__ == '__main__':
    main()
