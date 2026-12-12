"""Measure the two live sorts and one relaxed FTS5 baseline, offline only."""
import json
from pathlib import Path
import sys
from time import perf_counter

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from database import Article
from queries import Filters, article_query
from search import _words
from search_index import SEARCH_WEIGHTS
from topics import visibility

STOP = set('''a an and are as at be been between by can do does did for from had has have
how if in into is it of on or that the their there these this to was were what when whether
which who will with would'''.split())


def main(snapshot, directory):
    folder = Path(directory)
    cases = json.loads((folder / 'cases.json').read_text(encoding='utf-8'))
    ids = json.loads((folder / 'ids.json').read_text(encoding='utf-8'))
    path = Path(snapshot).resolve(strict=True)
    engine = create_engine('sqlite:///' + path.as_uri() + '?mode=ro&uri=true')
    output = []
    weights = ','.join(map(str, SEARCH_WEIGHTS))
    sql = text(f'''SELECT rowid FROM articles_fts
                   WHERE articles_fts MATCH :terms AND allowed(rowid)
                   ORDER BY bm25(articles_fts,{weights}), rowid DESC LIMIT 50''')
    with Session(engine) as db:
        db.execute(text('PRAGMA query_only=ON'))
        if ids != [r.id for r in db.query(Article.id).filter(visibility()).order_by(Article.id)]:
            raise ValueError('Public corpus changed')
        # Avoid thousands of JSON visibility checks for the offline OR comparator.
        db.connection().connection.driver_connection.create_function('allowed', 1, set(ids).__contains__)
        for i, case in enumerate(cases):
            result = {}
            for sort_by in ('date', 'relevance'):
                filters = Filters(q=case['q'], qv=2, sort_by=sort_by)
                start = perf_counter()
                rows = article_query(db, filters).with_entities(Article.id).all()
                result[sort_by + '_ms'] = round((perf_counter() - start) * 1000, 2)
                result[sort_by] = [r.id for r in rows[:50]]
                if sort_by == 'date':
                    result['total'] = len(rows)
                elif len(rows) != result['total']:
                    raise ValueError('Sorts disagree on membership count')
            start = perf_counter()
            words = dict.fromkeys(w.lower() for w in _words(case['q']) if w.lower() not in STOP)
            terms = ' OR '.join(f'"{word}"' for word in words)
            result['partial'] = list(db.scalars(sql, {'terms': terms})) if terms else []
            result['partial_ms'] = round((perf_counter() - start) * 1000, 2)
            output.append(result)
            if i % 40 == 0:
                print(i, result['date_ms'], result['relevance_ms'], result['partial_ms'], flush=True)
    (folder / 'lexical.json').write_text(json.dumps(output), encoding='utf-8')


if __name__ == '__main__':
    main(*sys.argv[1:])
