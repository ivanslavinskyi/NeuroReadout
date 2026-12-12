"""Pending cards and drill-downs describe the same complete record partition."""
import json
from datetime import date

import pytest

from database import Article
from content import CONTENT_VERSION
from summarize_articles import queue_query


@pytest.fixture
def pending_records(store, generated):
    records = {
        'fresh': dict(discovery_lane='new'),
        'fresh_hidden': dict(discovery_lane='new', is_hidden=True),
        'fresh_protected': dict(discovery_lane='new', manual_metadata=True),
        'archive_bootstrap': dict(discovery_lane='bootstrap', source='arXiv', publication_date=date(2026, 10, 1)),
        'archive_updates': dict(discovery_lane='updates'),
        'archive_unknown': dict(discovery_lane=None),
        'archive_empty': dict(discovery_lane='', summary=''),
        'refresh_summary': dict(discovery_lane='new', summary='An earlier summary.'),
        'refresh_version': dict(discovery_lane='new', content_version=1),
        'refresh_structured': dict(discovery_lane='new', ai_content=json.dumps(generated)),
        'refresh_legacy': dict(discovery_lane=None, summary='An earlier summary.'),
        'ready_new': dict(discovery_lane='new', ai_status='ready'),
        'failed_new': dict(discovery_lane='new', ai_status='failed'),
    }
    with store.session() as db:
        result = {}
        for name, values in records.items():
            row = Article(**(dict(title=name, source='PubMed', source_id=name,
                                  ai_status='pending', slug=name) | values))
            db.add(row)
            db.flush()
            result[name] = row.id
        alias = Article(title='Preserved alias', ai_status='pending', discovery_lane='new',
                        duplicate_of=result['fresh'])
        db.add(alias)
        db.commit()
    return result


def test_pending_breakdown_is_complete_disjoint_and_excludes_aliases(admin, pending_records):
    response = admin.get('/api/admin/stats')
    assert response.status_code == 200
    stats = response.json()
    assert stats['pending_breakdown'] == {'new':3, 'archive':4, 'updates':4, 'linked':0}
    assert sum(stats['pending_breakdown'].values()) == stats['statuses']['pending'] == 11
    assert stats['statuses']['ready'] == stats['statuses']['failed'] == 1
    assert stats['total'] == 13 and stats['aliases'] == 1


@pytest.mark.parametrize(('group', 'names'), [
    ('new', {'fresh','fresh_hidden','fresh_protected'}),
    ('archive', {'archive_bootstrap','archive_updates','archive_unknown','archive_empty'}),
    ('updates', {'refresh_summary','refresh_version','refresh_structured','refresh_legacy'}),
])
def test_pending_drilldown_uses_the_card_partition(admin, pending_records, group, names):
    # The group itself is pending-only, even if the optional status is omitted.
    expected = {pending_records[name] for name in names}
    for params in ({'pending_group':group}, {'pending_group':group,'status':'pending'}):
        response = admin.get('/api/admin/articles', params=params)
        assert response.status_code == 200
        result = response.json()
        assert result['total'] == len(expected)
        assert {row['id'] for row in result['results']} == expected
        assert {row['ai_status'] for row in result['results']} == {'pending'}
    assert admin.get('/api/admin/articles', params={'pending_group':group,'status':'ready'}).json()['total'] == 0


def test_pending_group_composes_with_existing_filters(admin, pending_records):
    response = admin.get('/api/admin/articles', params={
        'pending_group':'archive', 'source':'arXiv', 'publication':'excluded',
        'protection':'automatic', 'date_from':'2026-10-01', 'date_to':'2026-10-01',
        'identifier':str(pending_records['archive_bootstrap']),
    })
    assert response.status_code == 200
    assert response.json()['total'] == 1
    assert response.json()['results'][0]['id'] == pending_records['archive_bootstrap']
    hidden = admin.get('/api/admin/articles?pending_group=new&status=hidden').json()
    assert hidden['total'] == 1 and hidden['results'][0]['id'] == pending_records['fresh_hidden']


def test_empty_pending_groups_are_zero_and_invalid_groups_are_rejected(admin):
    assert admin.get('/api/admin/stats').json()['pending_breakdown'] == {'new':0,'archive':0,'updates':0,'linked':0}
    assert admin.get('/api/admin/articles?pending_group=unknown').status_code == 422


def test_public_pending_record_is_an_update_and_remains_public(admin, client, store, published_article):
    with store.session() as db:
        row = db.get(Article, published_article)
        row.ai_status = 'pending'
        row.discovery_lane = 'new'
        db.commit()
    stats = admin.get('/api/admin/stats').json()
    assert stats['pending_breakdown'] == {'new':0,'archive':0,'updates':1,'linked':0}
    assert stats['statuses']['pending'] == 1 and stats['automation']['public'] == 1
    response = admin.get('/api/admin/articles?pending_group=updates&publication=public')
    assert response.json()['total'] == 1
    assert response.json()['results'][0]['id'] == published_article
    assert client.get(f'/api/articles/{published_article}').status_code == 200


def test_pending_statistics_and_filters_stay_private(client):
    assert client.get('/api/admin/stats').status_code == 401
    assert client.get('/api/admin/articles?pending_group=new').status_code == 401
    assert client.get('/api/admin/articles?pending_group=linked').status_code == 401


@pytest.mark.parametrize(('peer_changes', 'version_changes', 'ambiguous', 'group', 'covered'), [
    ({}, {}, False, 'linked', True),
    ({}, {'discovery_lane': 'bootstrap'}, False, 'linked', True),
    ({'ai_status': 'pending', 'ai_content': None, 'content_version': 0}, {}, False, 'linked', False),
    ({'ai_status': 'failed', 'attempts': 2, 'ai_content': None, 'content_version': 0}, {}, False, 'linked', False),
    ({'ai_status': 'failed', 'attempts': 3, 'ai_content': None, 'content_version': 0}, {}, False, 'new', None),
    ({'ai_status': 'pending', 'abstract': '', 'ai_content': None, 'content_version': 0}, {}, False, 'new', None),
    ({'content_version': CONTENT_VERSION - 1}, {}, False, 'new', None),
    ({'is_hidden': True}, {}, False, 'new', None),
    ({}, {'regenerate_requested': True}, False, 'new', None),
    ({}, {}, True, 'new', None),
])
def test_linked_card_and_details_follow_worker_policy(admin, store, generated,
        peer_changes, version_changes, ambiguous, group, covered):
    with store.session() as db:
        peer = Article(**(dict(title='Published version', slug='published-version', source='PubMed',
            source_id='linked-peer', doi='10.1234/linked-paper', abstract='Usable source text.',
            ai_status='ready', ai_content=json.dumps(generated), content_version=CONTENT_VERSION) | peer_changes))
        version = Article(**(dict(title='Preprint version', slug='preprint-version', source='arXiv',
            source_id='linked-version', doi='https://doi.org/10.1234/LINKED-PAPER',
            discovery_lane='new', ai_status='pending') | version_changes))
        db.add_all([peer, version])
        if ambiguous:
            db.add(Article(title='Different PubMed record', source='PubMed', source_id='conflicting-peer',
                           doi='10.1234/linked-paper', ai_status='ready'))
        db.commit()
        peer_id, version_id = peer.id, version.id
        before = (version.ai_status, version.attempts, version.revision)
        assert (queue_query(db).filter(Article.id == version_id).count() == 0) == (group == 'linked')

    stats = admin.get('/api/admin/stats').json()
    assert stats['pending_breakdown']['linked'] == int(group == 'linked')
    assert sum(stats['pending_breakdown'].values()) == stats['statuses']['pending']
    for selected in ('new', 'archive', 'updates', 'linked'):
        result = admin.get('/api/admin/articles', params={'pending_group':selected, 'source':'arXiv'}).json()
        assert [r['id'] for r in result['results']] == ([version_id] if selected == group else [])
    detail = admin.get(f'/api/admin/articles/{version_id}').json()
    assert detail['ai_status'] == 'pending'
    assert detail['generation_link'] == (None if covered is None else dict(id=peer_id, source='PubMed', covered=covered))
    with store.session() as db:
        version = db.get(Article, version_id)
        assert (version.ai_status, version.attempts, version.revision) == before


def test_linked_record_rejoins_pending_when_preferred_version_is_hidden(admin, store, generated):
    with store.session() as db:
        peer = Article(source='PubMed', doi='10.1234/rejoin', ai_status='ready',
                       ai_content=json.dumps(generated), content_version=CONTENT_VERSION)
        version = Article(source='arXiv', doi='10.1234/rejoin', ai_status='pending', discovery_lane='new')
        db.add_all([peer, version]); db.commit()
        peer_id, version_id = peer.id, version.id
    assert admin.get('/api/admin/stats').json()['pending_breakdown'] == dict(new=0, archive=0, updates=0, linked=1)
    with store.session() as db:
        db.get(Article, peer_id).is_hidden = True
        db.commit()
    assert admin.get('/api/admin/stats').json()['pending_breakdown'] == dict(new=1, archive=0, updates=0, linked=0)
    assert admin.get(f'/api/admin/articles/{version_id}').json()['generation_link'] is None


def test_stats_read_snapshot_stays_consistent_while_generation_commits(admin, store, pending_records, monkeypatch):
    import main

    original_breakdown = main.pending_breakdown
    committed = []

    def finish_generation_between_counters(reader):
        # At this point total/statuses/automation have already been read. An
        # independent WAL writer must still commit without waiting for the GET.
        if not committed:
            with store.session() as writer:
                writer.connection().exec_driver_sql('PRAGMA busy_timeout=100')
                row = writer.get(Article, pending_records['fresh'])
                row.ai_status = 'ready'
                row.summary = 'Newly generated summary.'
                writer.commit()
            committed.append(True)
        return original_breakdown(reader)

    monkeypatch.setattr(main, 'pending_breakdown', finish_generation_between_counters)
    first = admin.get('/api/admin/stats')
    assert first.status_code == 200 and committed == [True]
    before = first.json()
    assert before['statuses']['pending'] == sum(before['pending_breakdown'].values()) == 11
    assert before['pending_breakdown'] == {'new':3, 'archive':4, 'updates':4, 'linked':0}
    assert before['statuses']['ready'] == 1

    # A subsequent request starts a new snapshot and observes the committed work.
    after = admin.get('/api/admin/stats').json()
    assert after['statuses']['pending'] == sum(after['pending_breakdown'].values()) == 10
    assert after['pending_breakdown'] == {'new':2, 'archive':4, 'updates':4, 'linked':0}
    assert after['statuses']['ready'] == 2
    assert before['total'] == after['total'] == 13
