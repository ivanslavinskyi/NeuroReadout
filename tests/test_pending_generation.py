"""Pending cards and drill-downs describe the same complete record partition."""
import json
from datetime import date

import pytest

from database import Article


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
    assert stats['pending_breakdown'] == {'new':3, 'archive':4, 'updates':4}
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
    assert admin.get('/api/admin/stats').json()['pending_breakdown'] == {'new':0,'archive':0,'updates':0}
    assert admin.get('/api/admin/articles?pending_group=unknown').status_code == 422


def test_public_pending_record_is_an_update_and_remains_public(admin, client, store, published_article):
    with store.session() as db:
        row = db.get(Article, published_article)
        row.ai_status = 'pending'
        row.discovery_lane = 'new'
        db.commit()
    stats = admin.get('/api/admin/stats').json()
    assert stats['pending_breakdown'] == {'new':0,'archive':0,'updates':1}
    assert stats['statuses']['pending'] == 1 and stats['automation']['public'] == 1
    response = admin.get('/api/admin/articles?pending_group=updates&publication=public')
    assert response.json()['total'] == 1
    assert response.json()['results'][0]['id'] == published_article
    assert client.get(f'/api/articles/{published_article}').status_code == 200


def test_pending_statistics_and_filters_stay_private(client):
    assert client.get('/api/admin/stats').status_code == 401
    assert client.get('/api/admin/articles?pending_group=new').status_code == 401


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
    assert before['pending_breakdown'] == {'new':3, 'archive':4, 'updates':4}
    assert before['statuses']['ready'] == 1

    # A subsequent request starts a new snapshot and observes the committed work.
    after = admin.get('/api/admin/stats').json()
    assert after['statuses']['pending'] == sum(after['pending_breakdown'].values()) == 10
    assert after['pending_breakdown'] == {'new':2, 'archive':4, 'updates':4}
    assert after['statuses']['ready'] == 2
    assert before['total'] == after['total'] == 13
