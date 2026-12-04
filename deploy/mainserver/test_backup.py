"""Offline backup/restore and failure-recovery checks; no systemd or production writes."""
import importlib.util
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('neuroreadout_backup', Path(__file__).with_name('backup.py'))
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)


class BackupTests(unittest.TestCase):
    def test_wal_snapshot_and_media_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, dest = root / 'data', root / 'backups'
            data.mkdir()
            dest.mkdir()
            (data / 'page-media').mkdir()
            image = b'fixture image bytes'
            (data / 'page-media' / 'fixture.png').write_bytes(image)
            with closing(sqlite3.connect(data / 'articles.db')) as source:
                source.execute('PRAGMA journal_mode=WAL')
                source.execute('CREATE TABLE articles(id INTEGER PRIMARY KEY, title TEXT)')
                source.execute('INSERT INTO articles VALUES (1, ?)', ('From WAL',))
                source.commit()
                staging, name = backup.capture(data, dest)
                result = backup.finalize(staging, name, dest)
            with closing(sqlite3.connect(result / 'articles.db')) as restored:
                self.assertEqual(restored.execute('SELECT title FROM articles').fetchone(), ('From WAL',))
                self.assertEqual(restored.execute('PRAGMA integrity_check').fetchone(), ('ok',))
            with tarfile.open(result / 'page-media.tar.gz') as archive:
                self.assertEqual(archive.extractfile('page-media/fixture.png').read(), image)
            manifest = json.loads((result / 'manifest.json').read_text())
            self.assertEqual(manifest['files']['articles.db']['sha256'], backup.sha256(result / 'articles.db'))

    def test_failed_capture_restores_only_previously_active_services(self):
        calls = []
        enabled = {'neuroreadout-web.service', 'neuroreadout-publish.timer'}
        def control(*args):
            calls.append(args)
            return 'active\n' if args[0] == 'show' and args[1] in enabled else 'inactive\n'
        with self.assertRaisesRegex(RuntimeError, 'capture failed'):
            with backup.stopped_writers(control):
                raise RuntimeError('capture failed')
        self.assertEqual([args[-1] for args in calls if args[0] == 'start'],
                         ['neuroreadout-web.service', 'neuroreadout-publish.timer'])

    def test_restart_failure_still_attempts_remaining_active_units(self):
        calls = []
        def control(*args):
            calls.append(args)
            if args[0] == 'start' and args[-1] == 'neuroreadout-web.service':
                raise RuntimeError('fixture restart failure')
            return 'active\n'
        with self.assertRaisesRegex(RuntimeError, 'Service restoration failed'):
            with backup.stopped_writers(control):
                pass
        self.assertEqual([args[-1] for args in calls if args[0] == 'start'], list(reversed(backup.UNITS)))

    def test_retention_preserves_unrecognized_and_partial_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index in range(3):
                dest = root / f'2026120{index + 1}T000000Z-aaaaaaaa'
                dest.mkdir()
                (dest / 'manifest.json').write_text(json.dumps({'format': backup.FORMAT}))
            (root / '.partial-keep').mkdir()
            (root / 'unrelated').mkdir()
            (root / '20251101T000000Z-bbbbbbbb').mkdir()
            backup.prune(root, keep=2)
            self.assertFalse((root / '20261201T000000Z-aaaaaaaa').exists())
            self.assertTrue((root / '20261202T000000Z-aaaaaaaa').exists())
            self.assertTrue((root / '.partial-keep').exists())
            self.assertTrue((root / 'unrelated').exists())
            self.assertTrue((root / '20251101T000000Z-bbbbbbbb').exists())

    def test_failed_capture_cleans_own_partial_and_preserves_complete_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data, backups = root / 'data', root / 'backups'
            data.mkdir()
            backups.mkdir()
            with closing(sqlite3.connect(data / 'articles.db')) as db:
                db.execute('CREATE TABLE fixture(id INTEGER)')
            complete = backups / '20261201T000000Z-aaaaaaaa'
            complete.mkdir()
            (complete / 'manifest.json').write_text(json.dumps({'format': backup.FORMAT}))
            with patch.object(backup.tarfile, 'open', side_effect=OSError('fixture disk failure')):
                with self.assertRaisesRegex(OSError, 'fixture disk failure'):
                    backup.capture(data, backups)
            self.assertEqual(list(backups.iterdir()), [complete])

    def test_failed_finalize_removes_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = '20261201T000000Z-aaaaaaaa'
            staging = root / (backup.PARTIAL_PREFIX + name)
            staging.mkdir()
            (staging / 'articles.db').write_bytes(b'corrupt sqlite snapshot')
            with self.assertRaises(sqlite3.DatabaseError):
                backup.finalize(staging, name, root)
            self.assertFalse(staging.exists())

    def test_abandoned_partial_cleanup_keeps_recent_unrecognized_and_complete_sets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / '.partial-20261201T000000Z-aaaaaaaa'
            recent = root / '.partial-20261203T000000Z-bbbbbbbb'
            unrelated = root / '.partial-unrelated'
            complete = root / '20261201T000000Z-cccccccc'
            for entry in (old, recent, unrelated, complete):
                entry.mkdir()
            now = 2000000000
            for entry in (old, unrelated, complete):
                os.utime(entry, (now - 49 * 3600, now - 49 * 3600))
            os.utime(recent, (now - 1, now - 1))
            backup.prune_abandoned(root, now=now)
            self.assertFalse(old.exists())
            for entry in (recent, unrelated, complete):
                self.assertTrue(entry.exists())

    def test_partial_cleanup_rejects_path_outside_backup_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backups = root / 'backups'
            backups.mkdir()
            outside = root / '.partial-20261201T000000Z-aaaaaaaa'
            outside.mkdir()
            with self.assertRaisesRegex(ValueError, 'escaped cleanup root'):
                backup.remove_partial(backups, outside)
            self.assertTrue(outside.exists())


if __name__ == '__main__':
    unittest.main()
