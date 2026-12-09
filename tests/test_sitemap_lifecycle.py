"""Isolated publication, failure and concurrent-edit contracts for sitemap."""
import asyncio
import json
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from fastapi import HTTPException
from sqlalchemy import text

import sitemap
from config import Settings
from content import CONTENT_VERSION, PROMPT_VERSION
from database import Article, Category, Database, UpdateJob
from locking import AlreadyRunning, pipeline_lock
from sitemap_state import ensure_origin, retry_pending, status, warnings
from timeutils import utcnow


@pytest.fixture
def maps(store, tmp_path):
    return replace(Settings.from_env(), database_path=store.path,
                   sitemap_dir=tmp_path/'maps', site_url='https://research.example')


def read_state(store, maps=None):
    with store.session() as db:
        return status(db, maps)


def article_urls(store, maps):
    data = read_state(store, maps)
    result = []
    for number in range(data['chunk_count']):
        response = sitemap.serve_sitemap(store, maps, data['generation'], number)
        result += [n.text for n in ET.fromstring(response.body).findall('.//{*}loc') if '/articles/' in n.text]
    return result


def assert_http(status_code, function, *args):
    with pytest.raises(HTTPException) as error:
        function(*args)
    assert error.value.status_code == status_code


def test_legacy_aliases_follow_current_publication_and_origin_change(store, published_article, maps):
    sitemap.build_sitemaps(store, maps)
    first = read_state(store, maps)
    assert first['ready'] and len(article_urls(store, maps)) == 1
    assert_http(404, sitemap.serve_sitemap, store, maps, '../old', 0)
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True
        db.commit()
    assert sitemap.serve_sitemap(store, maps).status_code == 200
    assert sitemap.serve_sitemap(store, maps, first['generation'], 1).status_code == 200
    assert retry_pending(store, maps)
    assert article_urls(store, maps) == []
    assert (maps.sitemap_dir / f"sitemap-{first['generation']}-1.xml").is_file()
    retired = sitemap.serve_sitemap(store, maps, first['generation'], 1)
    assert retired.status_code == 200
    assert ET.fromstring(retired.body).findall('.//{*}loc') == []
    changed = replace(maps, site_url='https://new.example')
    assert_http(503, sitemap.serve_sitemap, store, changed)
    ensure_origin(store, changed)
    assert read_state(store)['pending']
    assert retry_pending(store, changed)
    assert b'https://new.example/' in sitemap.serve_sitemap(store, changed).body
    assert b'https://research.example/' not in sitemap.serve_sitemap(store, changed).body


def test_pending_retry_preserves_valid_summary_and_lastmod(store, published_article, maps):
    with store.session() as db:
        db.execute(text("UPDATE articles SET public_modified_at='2020-01-02 03:04:05' WHERE id=:id"), {'id': published_article})
        db.commit()
    sitemap.build_sitemaps(store, maps)
    before = read_state(store)
    with store.session() as db:
        row = db.get(Article, published_article)
        row.ai_status = 'pending'
        row.regenerate_requested = True
        row.updated_at = utcnow()
        row.attempts = 0
        row.source_record = json.dumps({'source_parser_version': 999, 'private_snapshot': 'changed'})
        db.commit()
    after = read_state(store)
    assert after['requested_revision'] == before['requested_revision']
    assert after['generation'] == before['generation']
    assert len(article_urls(store, maps)) == 1
    with store.session() as db:
        assert db.get(Article, published_article).public_modified_at == datetime(2020, 1, 2, 3, 4, 5)
    response = sitemap.serve_sitemap(store, maps, after['generation'], 1)
    assert b'2020-01-02T03:04:05Z' in response.body


def test_raw_metadata_transaction_and_category_changes_invalidate(store, published_article, maps):
    sitemap.build_sitemaps(store, maps)
    revision = read_state(store)['requested_revision']
    with store.session() as db:
        db.execute(text('UPDATE articles SET journal=:journal WHERE id=:id'), {'journal': 'Temporary', 'id': published_article})
        assert status(db)['requested_revision'] > revision
        db.rollback()
    assert read_state(store)['requested_revision'] == revision
    with store.session() as db:
        db.execute(text('UPDATE articles SET journal=:journal WHERE id=:id'), {'journal': 'New journal', 'id': published_article})
        db.commit()
    assert read_state(store)['pending']
    assert retry_pending(store, maps)
    with store.session() as db:
        db.add(Category(name='new-topic', display_name='New topic'))
        db.commit()
    assert read_state(store)['pending']
    sitemap.build_sitemaps(store, maps)
    current = read_state(store)
    assert b'/topics/new-topic' in sitemap.serve_sitemap(store, maps, current['generation'], 0).body


def test_doi_peer_changes_cover_unassessed_imports_and_deletion(store, published_article, generated, maps):
    with store.session() as db:
        journal = db.get(Article, published_article)
        journal.doi = '10.1234/shared'
        preprint = Article(title='Preprint', source='arXiv', source_id='2601.12345', doi='10.1234/shared',
            slug='preprint', summary=generated['summary'], ai_content=json.dumps(generated), content_version=CONTENT_VERSION)
        db.add(preprint)
        db.commit()
        preprint_id = preprint.id
    sitemap.build_sitemaps(store, maps)
    assert len(article_urls(store, maps)) == 1
    with store.session() as db:
        # The extra same-source DOI makes the group ambiguous even before AI.
        pending = Article(title='Another source record', source='arXiv', source_id='2601.54321', doi='10.1234/shared')
        db.add(pending)
        db.commit()
        pending_id = pending.id
    assert read_state(store)['pending']
    sitemap.build_sitemaps(store, maps)
    assert len(article_urls(store, maps)) == 2
    with store.session() as db:
        db.delete(db.get(Article, pending_id))
        db.commit()
    assert read_state(store)['pending']
    sitemap.build_sitemaps(store, maps)
    assert len(article_urls(store, maps)) == 1
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True
        db.commit()
    sitemap.build_sitemaps(store, maps)
    assert article_urls(store, maps) == [maps.site_url + f'/articles/{preprint_id}-preprint']
    with store.session() as db:
        db.get(Article, published_article).is_hidden = False
        db.commit()
    sitemap.build_sitemaps(store, maps)
    assert len(article_urls(store, maps)) == 1
    assert f'/articles/{published_article}-' in article_urls(store, maps)[0]


def test_independent_raw_doi_edit_and_out_of_scope_classification(store, published_article, generated, maps):
    sitemap.build_sitemaps(store, maps)
    with store.session() as db:
        db.execute(text('UPDATE articles SET doi=:doi, doi_key=:doi WHERE id=:id'), {'doi': '10.1234/new', 'id': published_article})
        db.commit()
    assert read_state(store)['pending']
    # No generation/job follows this metadata commit. The independent retry works.
    assert retry_pending(store, maps)
    with store.session() as db:
        row = db.get(Article, published_article)
        row.topic_override = json.dumps({'topic_status': 'out_of_scope', 'topic_ids': [], 'primary_topic': None})
        db.commit()
    sitemap.build_sitemaps(store, maps)
    assert article_urls(store, maps) == []
    with store.session() as db:
        db.get(Article, published_article).topic_override = None
        db.commit()
    sitemap.build_sitemaps(store, maps)
    assert len(article_urls(store, maps)) == 1


def test_intervening_commit_never_publishes_obsolete_snapshot(store, published_article, maps, monkeypatch):
    sitemap.build_sitemaps(store, maps)
    previous = read_state(store)
    with store.session() as db:
        db.get(Article, published_article).summary = 'A change that requires a rebuild.'
        db.commit()
    write_chunk = sitemap._write_chunk
    def write_and_change(*args):
        result = write_chunk(*args)
        if args[2] == 1:
            with pytest.raises(AlreadyRunning):
                sitemap.build_sitemaps(store, maps)
            with store.session() as db:
                db.get(Article, published_article).is_hidden = True
                db.commit()
        return result
    monkeypatch.setattr(sitemap, '_write_chunk', write_and_change)
    assert sitemap.build_sitemaps(store, maps) == 0
    assert read_state(store)['generation'] == previous['generation']
    assert read_state(store)['pending']
    assert sitemap.serve_sitemap(store, maps).status_code == 200
    monkeypatch.setattr(sitemap, '_write_chunk', write_chunk)
    assert retry_pending(store, maps)
    assert article_urls(store, maps) == []


def test_separate_sitemap_lock_is_cross_process_and_not_pipeline_lock(store, maps):
    with pipeline_lock(store.path.with_suffix('.pipeline.lock')):
        assert sitemap.build_sitemaps(store, maps) == 1
    script = ('from pathlib import Path; from locking import pipeline_lock, AlreadyRunning; import sys\n'
              'try:\n with pipeline_lock(Path(sys.argv[1])): sys.exit(2)\n'
              'except AlreadyRunning: sys.exit(0)\n')
    with pipeline_lock(store.path.with_suffix('.sitemap.lock')):
        result = subprocess.run([sys.executable, '-c', script, str(store.path.with_suffix('.sitemap.lock'))],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr.decode()


def test_failed_publication_survives_reopen_and_retry(store, published_article, maps, monkeypatch):
    sitemap.build_sitemaps(store, maps)
    before = read_state(store)
    before_index = (maps.sitemap_dir/'sitemap.xml').read_bytes()
    with store.session() as db:
        db.get(Article, published_article).summary = 'An updated public summary.'
        db.commit()
    original_replace = sitemap.os.replace
    def failure(*args):
        raise OSError('Simulated disk failure')
    monkeypatch.setattr(sitemap.os, 'replace', failure)
    with pytest.raises(OSError):
        sitemap.build_sitemaps(store, maps)
    assert read_state(store)['last_error'] == 'OSError'
    assert read_state(store)['generation'] == before['generation']
    assert (maps.sitemap_dir/'sitemap.xml').read_bytes() == before_index
    assert sitemap.serve_sitemap(store, maps).body == before_index
    reopened = Database(store.path)
    try:
        assert read_state(reopened)['pending']
        monkeypatch.setattr(sitemap.os, 'replace', original_replace)
        assert retry_pending(reopened, maps)
        assert read_state(reopened)['ready'] and read_state(reopened)['last_error'] is None
    finally:
        reopened.engine.dispose()


@pytest.mark.parametrize('state', ['paused', 'completed', 'cancelled'])
def test_terminal_worker_flush_bypasses_recent_error_throttle(store, published_article, maps, state):
    import worker
    sitemap.build_sitemaps(store, maps)
    with store.session() as db:
        db.get(Article, published_article).summary = 'A newly revised summary.'
        job = UpdateJob(request_key='terminal-'+state, status=state, target_version=CONTENT_VERSION,
                        prompt_version=PROMPT_VERSION, model=maps.model, total=0,
                        sitemap_dirty=True, sitemap_at=utcnow(), sitemap_error='OSError')
        db.add(job)
        db.commit()
        job_id = job.id
    assert worker.run_worker(store, maps, job_id=job_id) == state
    assert read_state(store)['ready']
    with store.session() as db:
        assert not db.get(UpdateJob, job_id).sitemap_dirty
        assert db.get(UpdateJob, job_id).sitemap_error is None


def test_retry_recovers_missing_current_file_and_pending_age_is_not_reset(store, published_article, maps):
    sitemap.build_sitemaps(store, maps)
    before = read_state(store)
    (maps.sitemap_dir/f"sitemap-{before['generation']}-1.xml").unlink()
    assert_http(503, sitemap.serve_sitemap, store, maps, before['generation'], 1)
    assert retry_pending(store, maps)
    with store.session() as db:
        db.get(Article, published_article).summary = 'First changed summary.'
        db.commit()
        old = utcnow()-timedelta(minutes=10)
        db.execute(text('UPDATE sitemap_state SET requested_at=:old WHERE id=1'), {'old': old.isoformat(sep=' ')})
        db.commit()
        db.get(Article, published_article).summary = 'Second changed summary.'
        db.commit()
        _, reasons = warnings(db)
    assert any('five minutes' in reason for reason in reasons)


def test_retry_loop_runs_without_pipeline_or_bulk_job(store, published_article, maps):
    from sitemap_state import retry_loop
    async def run():
        stopped = asyncio.Event()
        task = asyncio.create_task(retry_loop(store, maps, stopped, interval=.01))
        try:
            for _ in range(100):
                await asyncio.sleep(.01)
                if read_state(store, maps)['ready']:
                    break
            assert read_state(store, maps)['ready']
        finally:
            stopped.set()
            await task
    asyncio.run(run())


def test_visible_source_evidence_and_editor_caption_change_lastmod(store, published_article, maps):
    sitemap.build_sitemaps(store, maps)
    changes = [
        {'source_record': json.dumps({'source_text_type': 'plain_language_summary'})},
        {'manual_edit': True},
        {'source_record': json.dumps({'authors': 'Smith Jane, Jones Alex',
            'authors_structured': [{'family': 'Smith', 'given': 'Jane'}, {'family': 'Jones', 'given': 'Alex'}]})},
        {'topic_pending': True, 'last_error': 'NoUsableSource'},
    ]
    for change in changes:
        with store.session() as db:
            db.execute(text("UPDATE articles SET public_modified_at='2020-01-01 00:00:00' WHERE id=:id"), {'id': published_article})
            db.commit()
            row = db.get(Article, published_article)
            for key, value in change.items():
                setattr(row, key, value)
            db.commit()
        assert read_state(store)['pending']
        with store.session() as db:
            assert db.get(Article, published_article).public_modified_at > datetime(2020, 1, 1)
        sitemap.build_sitemaps(store, maps)


def test_publication_policy_change_invalidates_previous_generation(store, published_article, maps, monkeypatch):
    import sitemap_state
    sitemap.build_sitemaps(store, maps)
    previous = read_state(store)['generation']
    monkeypatch.setattr(sitemap_state, 'policy_signature', lambda: 'new-policy')
    monkeypatch.setattr(sitemap, 'policy_signature', lambda: 'new-policy')
    assert_http(503, sitemap.serve_sitemap, store, maps)
    ensure_origin(store, maps)
    assert read_state(store)['pending']
    sitemap.build_sitemaps(store, maps)
    assert read_state(store)['ready'] and read_state(store)['generation'] != previous


def test_unchanged_calls_keep_generation_files_and_timestamps(store, published_article, maps, monkeypatch):
    count = sitemap.build_sitemaps(store, maps)
    before = read_state(store)
    files = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in maps.sitemap_dir.iterdir()}
    def unexpected_write(*args):
        pytest.fail('An unchanged catalogue must not write sitemap chunks')
    monkeypatch.setattr(sitemap, '_write_chunk', unexpected_write)
    for _ in range(3):
        assert sitemap.build_sitemaps(store, maps) == count
    assert not retry_pending(store, maps)
    after = read_state(store)
    for key in ('generation', 'last_attempt_at', 'last_success_at', 'published_revision'):
        assert after[key] == before[key]
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in maps.sitemap_dir.iterdir()} == files


def test_delayed_crawler_reads_stable_and_legacy_urls_after_rebuild(client, store, published_article):
    settings = client.app.state.settings
    sitemap.build_sitemaps(store, settings)
    first = read_state(store)
    index = client.get('/sitemap.xml').content
    children = [n.text for n in ET.fromstring(index).findall('.//{*}loc')]
    assert children == [settings.site_url + '/sitemap-pages.xml',
                        settings.site_url + '/sitemap-catalogue-0.xml',
                        settings.site_url + '/sitemap-catalogue-1.xml']
    legacy = f"/sitemap-{first['generation']}-1.xml"
    with store.session() as db:
        db.get(Article, published_article).slug = 'updated-article-address'
        db.commit()
    # Crawling can continue while the replacement is being prepared.
    assert client.get('/sitemap.xml').content == index
    assert all(client.get(url).status_code == 200 for url in children)
    sitemap.build_sitemaps(store, settings)
    assert client.get('/sitemap.xml').content == index
    stable = client.get('/sitemap-catalogue-1.xml')
    assert stable.status_code == 200 and b'updated-article-address' in stable.content
    assert client.get(legacy).content == stable.content
    # Compatibility does not depend on retaining private historical XML files.
    for path in settings.sitemap_dir.glob(f"*{first['generation']}*.xml"):
        path.unlink()
    assert client.get(legacy).content == stable.content
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True
        db.commit()
    sitemap.build_sitemaps(store, settings)
    for url in (legacy, '/sitemap-catalogue-1.xml'):
        response = client.get(url)
        assert response.status_code == 200
        assert ET.fromstring(response.content).findall('.//{*}loc') == []
    assert client.get(f'/articles/{published_article}-updated-article-address').status_code == 404
    assert client.get('/sitemap-catalogue--1.xml').status_code == 404
    assert client.get('/sitemap-catalogue-10001.xml').status_code == 404
    assert client.get('/sitemap-not-a-generation-1.xml').status_code == 404


def test_noop_builder_settles_bulk_diagnostics_without_new_files(store, published_article, maps):
    sitemap.build_sitemaps(store, maps)
    before = read_state(store)
    with store.session() as db:
        job = UpdateJob(request_key='already-published', status='completed', target_version=CONTENT_VERSION,
                        prompt_version=PROMPT_VERSION, model=maps.model, total=0,
                        sitemap_dirty=True, sitemap_error='OSError')
        db.add(job)
        db.commit()
        job_id = job.id
    sitemap.build_sitemaps(store, maps)
    assert read_state(store)['generation'] == before['generation']
    with store.session() as db:
        job = db.get(UpdateJob, job_id)
        assert not job.sitemap_dirty and job.sitemap_error is None
