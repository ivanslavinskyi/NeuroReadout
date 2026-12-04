#!/usr/bin/env python3
"""Root-only, consistent NeuroReadout database/media backups; no API calls."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import tarfile
import uuid

DATA = Path('/var/lib/neuroreadout')
BACKUPS = Path('/var/backups/neuroreadout')
UNITS = (
    'neuroreadout-publish.timer',
    'neuroreadout-publish.service',
    'neuroreadout-worker.service',
    'neuroreadout-web.service',
)
FORMAT = 'neuroreadout-backup-v1'
NAME = re.compile(r'^\d{8}T\d{6}Z-[a-f0-9]{8}$')
PARTIAL_PREFIX = '.partial-'


def remove_partial(backups, staging):
    """Remove only a validated direct child with our exact staging name."""
    root, staging = Path(backups).resolve(strict=True), Path(staging)
    if root.parent == root or not staging.name.startswith(PARTIAL_PREFIX):
        raise ValueError('Invalid partial backup cleanup path')
    if not NAME.fullmatch(staging.name[len(PARTIAL_PREFIX):]):
        raise ValueError('Unrecognized partial backup name')
    if staging.is_symlink() or staging.resolve().parent != root:
        raise ValueError('Partial backup escaped cleanup root')
    if staging.exists():
        if not staging.is_dir():
            raise ValueError('Partial backup must be a directory')
        shutil.rmtree(staging)


def prune_abandoned(backups, now=None):
    """Run under the backup lock; remove staging sets abandoned for 48 hours."""
    root = Path(backups).resolve(strict=True)
    cutoff = (datetime.now(timezone.utc).timestamp() if now is None else now) - 48 * 60 * 60
    for entry in root.iterdir():
        if (entry.is_symlink() or not entry.is_dir() or not entry.name.startswith(PARTIAL_PREFIX)
                or not NAME.fullmatch(entry.name[len(PARTIAL_PREFIX):])):
            continue
        if entry.stat().st_mtime < cutoff:
            remove_partial(root, entry)


def systemctl(*args):
    return subprocess.run(['systemctl', *args], check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


@contextmanager
def stopped_writers(control=systemctl):
    """Pause only this project's writers, including a running oneshot tick."""
    active = []
    for unit in UNITS:
        state = control('show', unit, '--property=ActiveState', '--value').strip()
        if state in ('active', 'activating', 'reloading'):
            active.append(unit)
        elif state not in ('inactive', 'failed', ''):
            raise RuntimeError(f'Cannot safely snapshot while {unit} is {state}')
    try:
        # Stop the timer first so it cannot dispatch a tick during the snapshot.
        for unit in active:
            control('stop', unit)
        yield
    finally:
        failures = []
        for unit in reversed(active):
            try:
                # A publishing tick can last 45 minutes; enqueue its restart.
                args = ('start', '--no-block', unit) if unit.endswith('publish.service') else ('start', unit)
                control(*args)
            except Exception as exc:
                failures.append(f'{unit}: {type(exc).__name__}')
        if failures:
            raise RuntimeError('Service restoration failed: ' + '; '.join(failures))


def capture(data, backups):
    """Call while writers are stopped. Return an uncommitted backup directory."""
    data, backups = Path(data).resolve(strict=True), Path(backups).resolve(strict=True)
    db = data / 'articles.db'
    media = data / 'page-media'
    if not db.is_file() or db.is_symlink() or (media.exists() and (media.is_symlink() or not media.is_dir())):
        raise RuntimeError('Unexpected database or media path')
    name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:8]
    staging = backups / (PARTIAL_PREFIX + name)
    staging.mkdir(mode=0o700)
    try:
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(staging / 'articles.db')) as target:
                source.backup(target)
        with tarfile.open(staging / 'page-media.tar.gz', 'w:gz') as archive:
            if media.exists():
                # Never follow symlinked files out of the project's media directory.
                def safe_member(info):
                    if not (info.isdir() or info.isfile()):
                        raise RuntimeError('Unexpected nonregular media file')
                    return info
                archive.add(media, arcname='page-media', filter=safe_member)
    except BaseException:
        remove_partial(backups, staging)
        raise
    return staging, name


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def finalize(staging, name, backups):
    """Verify the offline snapshot after the application has resumed."""
    try:
        return _finalize(staging, name)
    except BaseException:
        remove_partial(backups, staging)
        raise


def _finalize(staging, name):
    with closing(sqlite3.connect((staging / 'articles.db').as_uri() + '?mode=ro', uri=True)) as db:
        if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Snapshot quick_check failed')
        schema_version = db.execute('PRAGMA user_version').fetchone()[0]
    metadata = {
        'format': FORMAT,
        'created_at': datetime.now(timezone.utc).isoformat(),
        'sqlite_user_version': schema_version,
        'files': {name: {'sha256': sha256(staging / name), 'bytes': (staging / name).stat().st_size}
                  for name in ('articles.db', 'page-media.tar.gz')},
    }
    (staging / 'manifest.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    # Complete sets become visible atomically only after integrity verification.
    for file in staging.iterdir():
        file.chmod(0o600)
        with file.open('rb+') as stream:
            os.fsync(stream.fileno())
    destination = staging.parent / name
    staging.rename(destination)
    return destination


def prune(backups, keep=14):
    """Delete only recognized completed sets that resolve inside this root."""
    if keep < 1:
        raise ValueError('At least one backup must be retained')
    root = Path(backups).resolve(strict=True)
    if root.parent == root:
        raise ValueError('Refusing filesystem root as backup directory')
    complete = []
    for entry in root.iterdir():
        if entry.is_symlink() or not entry.is_dir() or not NAME.fullmatch(entry.name):
            continue
        if entry.resolve(strict=True).parent != root:
            raise RuntimeError('Backup escaped retention root')
        manifest = entry / 'manifest.json'
        if manifest.is_symlink() or not manifest.is_file():
            continue
        try:
            valid = json.loads(manifest.read_text(encoding='utf-8')).get('format') == FORMAT
        except (ValueError, OSError):
            valid = False
        if valid:
            complete.append(entry)
    for entry in sorted(complete, reverse=True)[keep:]:
        if entry.is_symlink() or entry.resolve(strict=True).parent != root:
            raise RuntimeError('Backup path changed during retention')
        shutil.rmtree(entry)


def interrupted(signum, frame):
    raise RuntimeError(f'Backup interrupted by signal {signum}')


def main():
    if os.geteuid() != 0:
        raise RuntimeError('Run this backup using its root-owned systemd service')
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
    if BACKUPS.is_symlink():
        raise RuntimeError('Backup root must not be a symlink')
    import fcntl
    with (BACKUPS / '.backup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        prune_abandoned(BACKUPS)
        staging = None
        try:
            with stopped_writers():
                staging, name = capture(DATA, BACKUPS)
            destination = finalize(staging, name, BACKUPS)
        except BaseException:
            # Also covers a service restoration failure after capture succeeded.
            if staging is not None:
                remove_partial(BACKUPS, staging)
            raise
        prune(BACKUPS)
        print(f'Backup verified: {destination.name}; retention: 14 complete sets', flush=True)


if __name__ == '__main__':
    main()
