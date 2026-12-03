"""Arrival counts use visible discovery dates and preserve UTC/calendar boundaries."""
import json
from datetime import date, datetime, timedelta, timezone

from arrival_counts import recent_arrivals
from content import CONTENT_VERSION
from database import Article


def add_public(db, generated, **values):
    defaults = dict(title='A research paper', abstract='Source abstract',
                    source='PubMed', ai_status='ready', content_version=CONTENT_VERSION,
                    ai_content=json.dumps(generated), date_added=date(2000, 1, 1))
    row = Article(**(defaults | values))
    db.add(row)
    db.flush()
    return row


def test_discovery_windows_and_legacy_fallback(store, generated):
    now = datetime(2026, 12, 2, 12)
    with store.session() as db:
        for stamp in [
            datetime(2026, 12, 2), now, datetime(2026, 12, 1, 23, 59),
            datetime(2026, 11, 26), datetime(2026, 11, 25, 23, 59),
            datetime(2026, 11, 3), datetime(2026, 11, 2, 23, 59),
            now + timedelta(seconds=1), datetime(2026, 12, 3),
        ]:
            add_public(db, generated, discovered_at=stamp)
        for day in [date(2026, 12, 2), date(2026, 11, 26), date(2026, 11, 3), date(2026, 12, 3)]:
            add_public(db, generated, date_added=day)
        # A recent legacy date never overrides a known older discovery timestamp.
        add_public(db, generated, discovered_at=datetime(2026, 10, 1), date_added=now.date(),
                   publication_date=now.date(), generated_at=now, updated_at=now)
        add_public(db, generated, discovered_at=now, date_added=date(2000, 1, 1))
        db.commit()
        result = recent_arrivals(db, now)
    assert result == dict(today=4, last_7_days=7, last_30_days=10,
                          timezone='UTC', as_of='2026-12-02T12:00:00Z')


def test_public_visibility_and_linked_versions(store, generated):
    now = datetime(2026, 12, 2, 12)
    with store.session() as db:
        original = add_public(db, generated, discovered_at=now, doi='10.1234/one-paper')
        add_public(db, generated, discovered_at=now, doi='10.1234/one-paper', source='arXiv')
        add_public(db, generated, discovered_at=now, is_hidden=True)
        add_public(db, generated, discovered_at=now, duplicate_of=original.id)
        add_public(db, generated, discovered_at=now, content_version=CONTENT_VERSION-1)
        add_public(db, generated, discovered_at=now, ai_content=None, ai_status='pending')
        add_public(db, generated, discovered_at=now,
                   ai_content=json.dumps(dict(generated, topic_status='out_of_scope', primary_topic=None, topic_ids=[])))
        # Future publication dates do not alter genuine arrival counts.
        add_public(db, generated, discovered_at=now, publication_date=date(2030, 1, 1))
        db.commit()
        result = recent_arrivals(db, now)
    assert [result[key] for key in ('today', 'last_7_days', 'last_30_days')] == [2, 2, 2]


def test_utc_day_uses_timezone_aware_input_and_empty_database(store, generated):
    local = datetime(2026, 12, 2, 0, 30, tzinfo=timezone(timedelta(hours=1)))
    with store.session() as db:
        assert recent_arrivals(db, local)['today'] == 0
        add_public(db, generated, discovered_at=datetime(2026, 12, 1, 23, 15))
        add_public(db, generated, discovered_at=datetime(2026, 12, 2))
        db.commit()
        result = recent_arrivals(db, local)
    assert result['today'] == 1
    assert result['as_of'] == '2026-12-01T23:30:00Z'


def test_source_refresh_does_not_count_old_papers_as_new(store, generated):
    from ingestion import upsert_article
    from timeutils import utcnow

    now = utcnow()
    with store.session() as db:
        row = add_public(db, generated, discovered_at=now-timedelta(days=100), source_id='12345')
        db.commit()
        upsert_article(db, dict(source='PubMed', source_id='12345', title='Revised title',
                              abstract='Revised source abstract', publication_date=now.date()), None)
        db.commit()
        assert row.discovered_at == now-timedelta(days=100)
        assert recent_arrivals(db, now)['last_30_days'] == 0
