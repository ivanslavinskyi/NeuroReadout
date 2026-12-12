"""Select public articles and known-item queries from a private offline snapshot."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from database import Article
from search import parse_search
from topics import visibility


def main(snapshot, directory):
    path = Path(snapshot).resolve(strict=True)
    output = Path(directory)
    output.mkdir(parents=True, exist_ok=True)
    engine = create_engine('sqlite:///' + path.as_uri() + '?mode=ro&uri=true')
    documents, candidates = [], defaultdict(list)
    with Session(engine) as db:
        db.execute(text('PRAGMA query_only=ON'))
        stats = dict(schema=db.scalar(text('PRAGMA user_version')),
                     records=db.scalar(text('SELECT count(*) FROM articles')),
                     revision=db.scalar(text('SELECT requested_revision FROM sitemap_state')))
        rows = db.query(Article.id, Article.title, Article.keywords, Article.ai_content,
                        Article.topic_override).filter(visibility()).order_by(Article.id)
        for key, title, keywords, content, override in rows.yield_per(500):
            data = json.loads(content)
            topic = (json.loads(override) if override else data)['primary_topic']
            documents.append([key, (title or '') + '. ' + (keywords or '')])
            question = (data.get('research_question') or '').strip()
            try:
                parsed = parse_search(question, 2)
            except ValueError:
                continue
            if parsed.expression:
                candidates[topic].append(dict(target=key, q=question, group=topic))
    stats.update(public=len(documents), eligible={k: len(v) for k, v in candidates.items()})
    # Include each text at most once. Never sample on retrieval success.
    seen = set()
    queries = []
    for topic, group in sorted(candidates.items()):
        unique = 0
        for item in sorted(group, key=lambda x: sha256(str(x['target']).encode()).digest()):
            if item['q'] not in seen:
                seen.add(item['q'])
                queries.append(item)
                unique += 1
                if unique == 100:
                    break
        if unique != 100:
            raise ValueError(f'Insufficient eligible queries for {topic}')
    probes = json.loads(Path(__file__).with_name('probes.json').read_text(encoding='utf-8'))
    for group, questions in probes.items():
        for question in questions:
            if not parse_search(question, 2).expression:
                raise ValueError(question)
            queries.append(dict(target=None, q=question, group=group))
    stats['sample'] = dict(Counter(row['group'] for row in queries))
    for name, data in [('ids', [d[0] for d in documents]), ('texts', [d[1] for d in documents]),
                       ('cases', queries), ('sample', stats)]:
        (output / f'{name}.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    print(stats)


if __name__ == '__main__':
    main(*sys.argv[1:])
