"""Evaluate stored content or explicitly request one live response per selected case.

This developer tool never modifies articles or starts a worker. Expectations cover
known semantic boundaries, not full scientific correctness. Synthetic cases are
marked in the fixture file and must never be published as research.
"""
import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from content import CONTENT_VERSION, PROMPT_VERSION, GENERATION_EFFORT, SCHEMA, GENERATION_SCHEMA, publication_types_for, source_text_type_for
from database import Article, database
from config import Settings
from summarize_articles import create_client, generate_content
from topics import policy, policy_version
from taxonomy import TAXONOMY_VERSION
from timeutils import utcnow


def evaluate(content, checks):
    failures = []
    for key, expected in checks.get('equals', {}).items():
        if key not in content or content[key] != expected:
            failures.append(f'{key}: expected {expected!r}, got {content.get(key)!r}')
    for operation in ('includes', 'excludes'):
        for key, expected in checks.get(operation, {}).items():
            actual = content.get(key) or []
            for value in expected:
                if (value in actual) != (operation == 'includes'):
                    failures.append(f'{key}: {operation} {value}')
    for key in checks.get('nonempty', []):
        if not content.get(key):
            failures.append(f'{key}: expected source-supported information')
    for key, patterns in checks.get('matches', {}).items():
        for pattern in patterns:
            if not re.search(pattern, str(content.get(key) or ''), re.IGNORECASE):
                failures.append(f'{key}: missing expected fact matching {pattern}')
    for key, patterns in checks.get('when_present_matches', {}).items():
        if content.get(key) is not None:
            for pattern in patterns:
                if not re.search(pattern, str(content[key]), re.IGNORECASE):
                    failures.append(f'{key}: present value lacks source-supported context matching {pattern}')
    for key, patterns in checks.get('not_matches', {}).items():
        for pattern in patterns:
            if re.search(pattern, str(content.get(key) or ''), re.IGNORECASE):
                failures.append(f'{key}: contains unsupported claim matching {pattern}')
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=['corpus', 'synthetic', 'all'], default='corpus')
    parser.add_argument('--case', action='append', help='Restrict to named cases')
    parser.add_argument('--cases', type=Path, default=ROOT/'evals/content_cases.json', help='Case definitions to evaluate')
    parser.add_argument('--live', action='store_true', help='Make paid model requests; never write article content')
    parser.add_argument('--report', type=Path, help='Recheck previously saved responses without model calls or database access')
    parser.add_argument('--output', required=True, type=Path, help='New report path; existing files are never overwritten')
    args = parser.parse_args()
    if args.output.exists(): parser.error('Choose a new output path; this report already exists')
    case_text = args.cases.read_text(encoding='utf-8')
    cases = json.loads(case_text)
    checks_hash = hashlib.sha256(case_text.encode()).hexdigest()
    known = {c['name'] for c in cases}
    if args.case and set(args.case) - known: parser.error('Unknown case name')
    cases = [c for c in cases if (args.kind == 'all' or bool(c.get('synthetic')) == (args.kind == 'synthetic'))
             and (not args.case or c['name'] in args.case)]
    if not cases: parser.error('No cases selected')
    if args.report:
        if args.live: parser.error('--report and --live are mutually exclusive')
        saved = json.loads(args.report.read_text(encoding='utf-8'))
        previous = {r['name']: r for r in saved['results']}
        if any(c['name'] not in previous for c in cases): parser.error('Selected cases are missing from the saved report')
        results = []
        for case in cases:
            item = dict(previous[case['name']])
            item['failures'] = evaluate(item['content'], case['checks']) if item.get('content') else ['Missing response']
            results.append(item)
            print(json.dumps({'case':item['name'], 'failures':item['failures']}))
        report = dict(saved, results=results, rechecked_from=str(args.report), checks_sha256=checks_hash)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        passed = sum(not r['failures'] for r in results)
        print(f'{passed}/{len(cases)} saved responses passed; no model calls.')
        return int(passed != len(cases))
    if not args.live and any(c.get('synthetic') for c in cases): parser.error('Synthetic cases require --live or --report')
    # A pilot is one request per case: preserve failures, never retry until green.
    client = create_client().with_options(max_retries=0) if args.live else None
    with database.session() as db: topic_policy = policy(db)
    report = {'content_version': CONTENT_VERSION, 'prompt_version': PROMPT_VERSION, 'reasoning_effort': GENERATION_EFFORT, 'model': Settings.from_env().model,
              'max_output_tokens': Settings.from_env().max_output_tokens, 'started_at_utc': utcnow().isoformat(),
              'schema_sha256': hashlib.sha256(json.dumps(SCHEMA, sort_keys=True).encode()).hexdigest(),
              'generation_schema_sha256': hashlib.sha256(json.dumps(GENERATION_SCHEMA, sort_keys=True).encode()).hexdigest(),
              'live': args.live, 'taxonomy_version': TAXONOMY_VERSION, 'sdk_max_retries': 0 if args.live else None,
              'checks_sha256': checks_hash, 'topic_policy_version':policy_version(topic_policy), 'topic_definitions':topic_policy, 'results': []}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        for case in cases:
            started = time.monotonic()
            item = {'name': case['name'], 'synthetic': bool(case.get('synthetic')), 'usage': {}}
            try:
                if case.get('synthetic'):
                    title, abstract, types = case['title'], case['abstract'], case['publication_types']
                    text_type = case.get('source_text_type', 'abstract')
                else:
                    with database.session() as db:
                        row = db.query(Article).filter_by(source=case.get('source', 'PubMed'), source_id=case['source_id'], duplicate_of=None).one()
                        item['article_id'] = row.id
                        title, abstract, types = row.title, row.abstract, publication_types_for(row)
                        text_type = source_text_type_for(row)
                        if not args.live:
                            if row.content_version != CONTENT_VERSION: raise ValueError('Stored contract is not current')
                            content = json.loads(row.ai_content)
                            item['generation'] = dict(content_version=row.content_version, prompt_version=row.prompt_version,
                                                      model=row.ai_model, topic_policy_version=row.topic_policy_version)
                if args.live:
                    result, item['usage'] = generate_content(title, abstract, client, publication_types=types, topics=topic_policy, source_text_type=text_type)
                    content = result.model_dump()
                item.update(title=title, source_text_type=text_type, input_sha256=hashlib.sha256(json.dumps([title, abstract, types, text_type]).encode()).hexdigest(),
                            content=content, failures=evaluate(content, case['checks']))
            except Exception as exc:
                item['error'] = type(exc).__name__
                item['usage'] = getattr(exc, 'usage', {})
                if hasattr(exc, 'detail'): item['error_detail'] = exc.detail
                item['failures'] = ['Could not evaluate this case']
            item['elapsed_seconds'] = round(time.monotonic() - started, 3)
            report['results'].append(item)
            report['updated_at_utc'] = utcnow().isoformat()
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
            print(json.dumps({'case': item['name'], 'failures': item['failures'], 'usage': item['usage']}), flush=True)
            if item.get('error'): break
    finally:
        if client is not None: client.close()
    passed = sum(not i['failures'] for i in report['results'])
    print(f'{passed}/{len(cases)} cases passed. Report: {args.output}')
    return int(passed != len(cases))


if __name__ == '__main__':
    raise SystemExit(main())
