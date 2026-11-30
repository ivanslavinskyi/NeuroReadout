"""Read-only operational audit and stratified review material for one archive job."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import database, Article, UpdateJob, UpdateItem
from bulk import job_data, corpus_status
from content import ArticleContent, publication_types_for, source_text_type_for
from publication_dates import date_view, today
from topics import policy, policy_version, validate_topics
from locking import pipeline_is_running


def wait_for_job(job_id):
    """Wait only for this job; never resume, enqueue or generate anything."""
    offline_checks = 0
    while True:
        with database.session() as db:
            job = db.get(UpdateJob, job_id)
            if not job:
                raise ValueError('Unknown job')
            state = job.status
        online = pipeline_is_running(database.path.with_suffix('.worker.lock'))
        if not online:
            offline_checks += 1
            if state in ('completed', 'cancelled', 'paused') or offline_checks >= 3:
                return
        else:
            offline_checks = 0
        time.sleep(5)


def audit(job_id, snapshot, output):
    if output.exists():
        raise ValueError('Choose a new output directory; audit evidence is not overwritten')
    snapshot = snapshot.resolve()
    if not snapshot.is_file() or snapshot == database.path:
        raise ValueError('A separate existing pre-campaign snapshot is required')
    with database.session() as db:
        job = db.get(UpdateJob, job_id)
        if not job:
            raise ValueError('Unknown job')
        data = job_data(db, job)
        items = db.query(UpdateItem).filter_by(job_id=job_id).order_by(UpdateItem.position).all()
        selected = {item.article_id for item in items}
        topic_policy = policy(db)
        rows = {r.id: r for r in db.query(Article).filter(Article.id.in_(selected))}
        findings = []
        if len(items) != job.total:
            findings.append('Job membership does not match total')
        if json.loads(job.filters).get('topic_policy_version') != policy_version(topic_policy):
            findings.append('Current topic policy differs from the pinned job')
        with sqlite3.connect(snapshot.as_uri() + '?mode=ro', uri=True) as old:
            old.row_factory = sqlite3.Row
            previous = {r['id']: dict(r) for r in old.execute('SELECT * FROM articles WHERE id IN (' + ','.join('?' for _ in selected) + ')', sorted(selected))}
        counters = {key: Counter() for key in ('source', 'original_category', 'topic_status', 'primary_topic', 'study_design', 'date_kind', 'attempts')}
        groups = defaultdict(list)
        failures = []
        for item in items:
            row = rows.get(item.article_id)
            counters['attempts'][str(item.attempts)] += 1
            if item.status in ('failed', 'skipped', 'cancelled'):
                failures.append(dict(id=item.article_id, status=item.status, attempts=item.attempts, error=item.last_error))
            if item.status != 'succeeded':
                continue
            if row is None:
                findings.append(f'{item.article_id}: successful article missing')
                continue
            try:
                content = ArticleContent.model_validate_json(row.ai_content)
                validate_topics(content, topic_policy)
            except ValueError as exc:
                findings.append(f'{row.id}: invalid stored contract ({type(exc).__name__})')
                continue
            if (row.content_version, row.prompt_version, row.ai_model) != (job.target_version, job.prompt_version, job.model):
                findings.append(f'{row.id}: version/model mismatch')
            if row.topic_policy_version != json.loads(job.filters).get('topic_policy_version'):
                findings.append(f'{row.id}: topic policy mismatch')
            prior = previous.get(row.id)
            if prior and prior['summary'] and json.loads(row.previous_content or '{}').get('summary') != prior['summary']:
                findings.append(f'{row.id}: previous summary was not preserved')
            dates = date_view(row)
            if dates['publication_date'] and dates['publication_date'] > today().isoformat():
                findings.append(f'{row.id}: future date exposed as publication')
            if not row.manual_metadata and not row.publication_dates:
                findings.append(f'{row.id}: date provenance missing')
            category = str(prior['category_id']) if prior else 'missing'
            for key, value in dict(source=row.source, original_category=category, topic_status=content.topic_status,
                                   primary_topic=content.primary_topic, study_design=content.study_design,
                                   date_kind=dates['display_date_kind']).items():
                counters[key][str(value)] += 1
            sample = dict(id=row.id, source=row.source, original_category=category, title=row.title,
                abstract=row.abstract, source_text_type=source_text_type_for(row), source_types=publication_types_for(row), content=content.model_dump(),
                previous_summary=prior['summary'] if prior else None, dates=dates)
            groups[(category, row.source, content.topic_status)].append(sample)
        # Two spaced examples per original-topic/source/decision stratum. This is
        # review material, not an automated claim about scientific correctness.
        samples = []
        for key in sorted(groups, key=str):
            values = groups[key]
            samples.append(values[0])
            if len(values) > 1:
                samples.append(values[len(values) // 2])
        represented_designs = {sample['content']['study_design'] for sample in samples}
        for values in groups.values():
            for sample in values:
                design = sample['content']['study_design']
                if design not in represented_designs:
                    samples.append(sample)
                    represented_designs.add(design)
        result = dict(job=data, corpus=corpus_status(db), counts={k: dict(v) for k, v in counters.items()},
                      selected_ids=[item.article_id for item in items], findings=findings, failures=failures,
                      review_sample_ids=[r['id'] for r in samples],
                      limitation='Structural checks and stratified review material; not an archive-wide scientific accuracy guarantee.')
    with sqlite3.connect(database.path.as_uri() + '?mode=ro', uri=True) as live:
        live.execute('ATTACH DATABASE ? AS before', (snapshot.as_uri() + '?mode=ro',))
        columns = [r[1] for r in live.execute('PRAGMA main.table_info(articles)')]
        different = ' OR '.join(f'a."{c}" IS NOT b."{c}"' for c in columns)
        changed = [r[0] for r in live.execute(f'SELECT a.id FROM main.articles a JOIN before.articles b ON a.id=b.id WHERE {different}')]
        added = [r[0] for r in live.execute('SELECT id FROM main.articles EXCEPT SELECT id FROM before.articles')]
        removed = [r[0] for r in live.execute('SELECT id FROM before.articles EXCEPT SELECT id FROM main.articles')]
        result['database_changes'] = dict(changed=len(changed), outside_selection=sorted(set(changed)-selected), added=added, removed=removed,
            integrity=live.execute('PRAGMA quick_check').fetchone()[0])
        if set(changed)-selected or added or removed:
            findings.append('Article changes outside the fixed selection or changed article membership')
    output.mkdir(parents=True)
    (output/'audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    (output/'review-samples.json').write_text(json.dumps(samples, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(job=data['id'], status=data['status'], counts=data['counts'], findings=findings,
                         samples=len(samples), database_changes=result['database_changes']), default=str))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job-id', type=int, required=True)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--wait', action='store_true', help='Wait for this job to stop before the read-only audit; never starts processing')
    args = parser.parse_args()
    if args.wait:
        wait_for_job(args.job_id)
    audit(args.job_id, args.snapshot, args.output)
