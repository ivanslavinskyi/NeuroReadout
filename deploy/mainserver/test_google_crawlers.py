"""Updater failures must preserve the last working crawler exemption."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('crawler_updater', Path(__file__).with_name('update_google_crawlers.py'))
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


class CrawlerUpdaterTests(unittest.TestCase):
    def test_official_prefix_shapes_and_deduplication(self):
        data = updater.render({'prefixes': [
            {'ipv4Prefix': '66.249.66.0/27'}, {'ipv6Prefix': '2001:4860:4801:10::/64'},
            {'ipv4Prefix': '66.249.66.0/27'}]})
        self.assertIn(b'default 0;', data)
        self.assertEqual(data.count(b'66.249.66.0/27 1;'), 1)
        self.assertIn(b'2001:4860:4801:10::/64 1;', data)

    def test_rejects_empty_broad_private_and_injected_prefixes(self):
        for prefixes in ([], [{'ipv4Prefix': '0.0.0.0/0'}],
                         [{'ipv4Prefix': '127.0.0.0/24'}],
                         [{'ipv6Prefix': '66.249.66.0/27'}],
                         [{'ipv4Prefix': '66.249.66.0/27; default 1;'}]):
            with self.subTest(prefixes=prefixes), self.assertRaises(ValueError):
                updater.render({'prefixes': prefixes})

    def test_failed_validation_restores_previous_without_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ranges.geo'
            path.write_bytes(b'old')
            run = Mock(side_effect=subprocess.CalledProcessError(1, 'nginx'))
            with self.assertRaises(subprocess.CalledProcessError):
                updater.install(path, b'new', run=run)
            self.assertEqual(path.read_bytes(), b'old')
            self.assertEqual(run.call_count, 1)

    def test_failed_reload_restores_and_reloads_previous(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ranges.geo'
            path.write_bytes(b'old')
            run = Mock(side_effect=[None, subprocess.CalledProcessError(1, 'reload'), None, None])
            with self.assertRaises(subprocess.CalledProcessError):
                updater.install(path, b'new', run=run)
            self.assertEqual(path.read_bytes(), b'old')
            self.assertEqual(run.call_count, 4)

    def test_unchanged_list_does_not_reload_and_bootstrap_is_non_destructive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ranges.geo'
            run = Mock()
            self.assertTrue(updater.install(path, b'old', bootstrap=True, run=run))
            self.assertFalse(updater.install(path, b'old', run=run))
            with self.assertRaises(ValueError):
                updater.install(path, b'new', bootstrap=True, run=run)
            run.assert_not_called()
            self.assertEqual(path.read_bytes(), b'old')


if __name__ == '__main__':
    unittest.main()
