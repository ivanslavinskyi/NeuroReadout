"""Compare top-three reading recommendations by text, vectors and rank fusion."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import sys

import numpy as np

from score import fuse

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from search_index import SEARCH_WEIGHTS


def main(snapshot, directory):
    folder = Path(directory)

    def read(name):
        return json.loads((folder / f'{name}.json').read_text(encoding='utf-8-sig'))

    def save(name, obj):
        (folder / f'{name}.json').write_text(json.dumps(obj, ensure_ascii=False, indent=2)
                                             + '\n', encoding='utf-8')

    ids, texts, cases = read('ids'), read('texts'), read('cases')
    titles = dict(zip(ids, texts, strict=True))
    docs = np.fromfile(folder / 'docs.f32', dtype='<f4').reshape(len(ids), 384)
    public = set(ids)
    seeds = [c['target'] for t in sorted(read('sample')['eligible'])
             for c in [case for case in cases if case['group'] == t][:6]]
    questions = {case['target']: result['ids'] for case, result in
                 zip(cases, read('pgvector')['results'], strict=True) if case['target']}
    example = 17313
    if example in public and example not in seeds:
        seeds.append(example)
    db = sqlite3.connect(Path(snapshot).resolve(strict=True).as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA query_only=ON')
    db.create_function('allowed', 1, public.__contains__)
    metadata = {key: (doi, title.strip().casefold()) for key, doi, title in
                db.execute('SELECT id,doi_key,title FROM articles') if key in public}
    weights = ','.join(map(str, SEARCH_WEIGHTS))
    sql = f'''SELECT rowid FROM articles_fts WHERE articles_fts MATCH ? AND allowed(rowid)
              ORDER BY bm25(articles_fts,{weights}),rowid DESC LIMIT 60'''
    rows, blind = [], []
    keys = np.array(ids)
    for key in seeds:
        doi, title = metadata[key]

        def distinct(ranking):
            return [int(k) for k in ranking if k != key and metadata[k][1] != title
                    and (not doi or metadata[k][0] != doi)][:50]

        words = dict.fromkeys(w for w in re.findall(r'[^\W_]+', titles[key].lower())
                              if w not in {'and','in','of','a','an','for','on','to','with','the','from','by'})
        terms = ' OR '.join(f'"{word}"' for word in words)
        lexical = distinct([r[0] for r in db.execute(sql, (terms,))])
        vector = distinct(keys[np.lexsort((-keys, -(docs @ docs[ids.index(key)])))])
        ranks = dict(lexical=lexical[:3], vector=vector[:3], hybrid=fuse(lexical, vector)[:3])
        if key in questions:
            ranks['question'] = distinct(questions[key])[:3]
        rows.append(dict(seed=key, **ranks))
        pool = sorted({k for items in ranks.values() for k in items})
        blind.append(dict(seed=key, title=titles[key], items={k: titles[k] for k in pool}))
    db.close()
    save('neighbors', rows)
    save('neighbors-pool', blind[:24])
    digest = sha256((folder / 'neighbors-pool.json').read_text(encoding='utf-8').encode()).hexdigest()
    path = Path(__file__).with_name('related-judgments.json')
    print(digest)
    if not path.exists():
        return
    labels = json.loads(path.read_text(encoding='utf-8'))
    if labels['pool_sha256'] != digest:
        print('Candidate pool changed. Obtain new judgments.')
        return
    counted = []
    methods = ('lexical', 'vector', 'hybrid', 'question')
    for row, item, a, b in zip(rows[:24], blind[:24], labels['rater1'], labels['rater2'], strict=True):
        if not (set(a) | set(b)) <= set(item['items']):
            raise ValueError('Unexpected ID')
        accepted = set(a) & set(b)
        counted.append({m: len(accepted.intersection(row[m])) for m in methods})
    report = {m: dict(success3=sum(bool(r[m]) for r in counted),
                      relevant_slots=sum(r[m] for r in counted)) for m in methods}
    for method in ('vector', 'hybrid', 'question'):
        delta = np.array([r[method] - r['lexical'] for r in counted]) / 3
        boot = np.random.default_rng(471).choice(delta, (10000, len(delta))).mean(axis=1)
        report[method]['precision_delta_pp'] = round(100 * delta.mean(), 2)
        report[method]['ci95_pp'] = np.percentile(100 * boot, [2.5, 97.5]).round(2).tolist()
    save('related-metrics', report)
    print(report)


if __name__ == '__main__':
    main(*sys.argv[1:])
