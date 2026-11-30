import json
from pathlib import Path
from unittest.mock import Mock
import bulk
from conftest import mock_client
from database import Article
from tools.backup_db import backup_database
from tools import review_campaign


def test_campaign_review_detects_only_selected_updates_and_emits_source_sample(store, article, generated, tmp_path, monkeypatch):
    snapshot = backup_database(store.path, tmp_path/'before.db')
    with store.session() as db:
        job_id = bulk.create_job(db, 1, 'reviewed-batch').id
    bulk.process_one(store, client=mock_client(generated), job_id=job_id)
    monkeypatch.setattr(review_campaign, 'database', store)
    result = review_campaign.audit(job_id, snapshot, tmp_path/'report')
    assert result['job']['counts'] == {'succeeded': 1}
    assert result['database_changes']['outside_selection'] == []
    assert result['database_changes']['changed'] == 1
    assert result['review_sample_ids'] == [article]
    sample = json.loads((tmp_path/'report/review-samples.json').read_text(encoding='utf-8'))[0]
    assert sample['abstract'] and sample['content']['summary'] == generated['summary']
    with store.session() as db:
        db.add(Article(title='Unexpected new row')); db.commit()
    result = review_campaign.audit(job_id, snapshot, tmp_path/'report-2')
    assert result['database_changes']['added']
    assert any('outside the fixed selection' in s for s in result['findings'])


def test_wait_for_job_exits_on_pause_without_resuming(store, article, monkeypatch):
    with store.session() as db:
        job_id = bulk.create_job(db, 1, 'wait-for-paused').id
    with store.session() as db:
        bulk.control_job(db, job_id, 'pause')
    monkeypatch.setattr(review_campaign, 'database', store)
    monkeypatch.setattr(review_campaign, 'pipeline_is_running', lambda _: False)
    sleep = Mock(); monkeypatch.setattr(review_campaign.time, 'sleep', sleep)
    review_campaign.wait_for_job(job_id)
    sleep.assert_not_called()
