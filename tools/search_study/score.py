"""Evaluate known-item retrieval and produce a method-blind pool for the probes."""
from collections import defaultdict
from hashlib import sha256
import json
from math import comb
from pathlib import Path
import sys

import numpy as np

METHODS = ('date', 'relevance', 'partial', 'vector', 'hybrid')


def fuse(left, right):
    score = defaultdict(float)
    for ranking in (left, right):
        for rank, key in enumerate(ranking, 1):
            score[key] += 1 / (20 + rank)
    return sorted(score, key=lambda key: (score[key], key), reverse=True)


def rank(row, method):
    top = row[method][:10]
    return top.index(row['target']) + 1 if row['target'] in top else 0


def metrics(rows):
    result = dict(n=len(rows), empty=sum(not r['date'] for r in rows))
    for method in METHODS:
        ranks = [rank(r, method) for r in rows]
        result[method] = {
            **{f'hit{k}': sum(0 < pos <= k for pos in ranks) for k in (1, 3, 10)},
            'mrr10': round(sum(1 / pos for pos in ranks if pos) / len(rows), 4)
        }
    return result


def paired(rows, method, baseline, k):
    delta = np.array([int(0 < rank(r, method) <= k) - int(0 < rank(r, baseline) <= k)
                      for r in rows])
    rng = np.random.default_rng(471)
    samples = rng.choice(delta, size=(10000, len(delta))).mean(axis=1)
    return dict(gains=int((delta > 0).sum()), losses=int((delta < 0).sum()),
                pp=round(100 * delta.mean(), 2),
                ci95_pp=np.percentile(samples * 100, [2.5, 97.5]).round(2).tolist())


def verify(folder, ids, results):
    # The encoder L2-normalizes each row. Compare pgvector with an independent
    # exact scan. Count ties / small float differences instead of hiding them.
    docs = np.fromfile(folder / 'docs.f32', dtype='<f4').reshape(len(ids), 384)
    queries = np.fromfile(folder / 'queries.f32', dtype='<f4').reshape(len(results), 384)
    for matrix in (docs, queries):
        if not np.allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-5):
            raise ValueError('Invalid vector norms')
    order_matches, set_matches, first_matches = 0, 0, 0
    keys = np.array(ids)
    for vector, row in zip(queries @ docs.T, results, strict=True):
        top = keys[np.lexsort((-keys, -vector))[:10]].tolist()
        first_matches += top[0] == row['ids'][0]
        order_matches += top == row['ids'][:10]
        set_matches += set(top) == set(row['ids'][:10])
    return dict(n=len(results), first=first_matches, order10=order_matches, set10=set_matches)


def judge_probes(folder, probes):
    labels = json.loads(Path(__file__).with_name('judgments.json').read_text(encoding='utf-8'))
    pool = (folder / 'pool.json').read_text(encoding='utf-8')
    if sha256(pool.encode()).hexdigest() != labels['pool_sha256']:
        return {'status': 'Candidate pool changed. Obtain new blind judgments before scoring.'}
    groups = defaultdict(list)
    disagreements = 0
    for probe, item, left, right in zip(probes, json.loads(pool), labels['rater1'],
                                         labels['rater2'], strict=True):
        if not (set(left) | set(right)) <= set(map(int, item['items'])):
            raise ValueError('Unknown label')
        disagreements += len(set(left) ^ set(right))
        relevant = set(left) & set(right)
        counts = {method: len(relevant.intersection(probe[method][:3])) for method in METHODS}
        groups[probe['group']].append(counts)
        if probe['group'] != 'controls':
            groups['all'].append(counts)
            if not probe['total']:
                groups['empty'].append(counts)
    summary = dict(pairs=sum(len(row['items']) for row in json.loads(pool)),
                   disagreements=disagreements)
    for group, rows in groups.items():
        gains = sum(bool(r['hybrid']) and not r['partial'] for r in rows)
        losses = sum(bool(r['partial']) and not r['hybrid'] for r in rows)
        n = gains + losses
        probability = 2 * sum(comb(n, i) for i in range(min(gains, losses) + 1)) / 2**n
        summary[group] = dict(n=len(rows),
            success3={m: sum(bool(r[m]) for r in rows) for m in METHODS},
            relevant_slots={m: sum(r[m] for r in rows) for m in METHODS},
            hybrid_vs_partial=dict(gains=gains, losses=losses, sign_test_p=min(1, probability)))
    summary['controls']['nonempty'] = {m: sum(bool(r[m]) for r in probes if r['group'] == 'controls')
                                      for m in METHODS}
    if 'with_summary' in labels:
        rerated = []
        empty = [r for r in probes if r['group'] == 'questions' and not r['total']]
        for row, accepted in zip(empty, labels['with_summary'], strict=True):
            if not set(accepted) <= {key for m in METHODS for key in row[m][:3]}:
                raise ValueError('Unexpected ID in summary review')
            rerated.append({m: len(set(accepted).intersection(row[m][:3])) for m in METHODS})
        summary['empty_with_summary'] = dict(
            n=len(rerated), success3={m: sum(bool(r[m]) for r in rerated) for m in METHODS},
            relevant_slots={m: sum(r[m] for r in rerated) for m in METHODS})
    return summary


def main(directory):
    folder = Path(directory)

    def read(name):
        return json.loads((folder / (name + '.json')).read_text(encoding='utf-8-sig'))

    def save(name, obj):
        (folder / (name + '.json')).write_text(json.dumps(obj, indent=2, ensure_ascii=False)
                                              + '\n', encoding='utf-8')

    ids = read('ids')
    titles = dict(zip(ids, read('texts'), strict=True))
    pg = read('pgvector')
    results = pg.pop('results')
    known, probes, pool = [], [], []
    for i, (case, lex, vec) in enumerate(zip(read('cases'), read('lexical'), results, strict=True)):
        if vec['index'] != i or len(vec['ids']) != 50:
            raise ValueError('Inconsistent pgvector result')
        row = dict(case, **lex, vector=vec['ids'], hybrid=fuse(lex['partial'], vec['ids']),
                   cosine=round(1 - vec['distances'][0], 4))
        for method in METHODS:
            if len(set(row[method])) != len(row[method]) or not all(key in titles for key in row[method]):
                raise ValueError('Unexpected ID or duplicate')
        if row['target'] is not None:
            known.append(row)
        else:
            candidates = sorted({key for method in METHODS for key in row[method][:3]})
            pool.append(dict(q=row['q'], items={key: titles[key] for key in candidates}))
            probes.append(row)

    zero = [r for r in known if not r['date']]
    report = dict(corpus=read('sample'), all=metrics(known), zero=metrics(zero) if zero else None,
                  by_topic={t: metrics([r for r in known if r['group'] == t])
                            for t in sorted({r['group'] for r in known})},
                  paired={f'{a}-{b}@{k}': paired(known, a, b, k)
                          for a, b in [('partial', 'relevance'), ('vector', 'partial'),
                                       ('hybrid', 'partial'), ('hybrid', 'relevance')] for k in (1, 3, 10)},
                  inference=read('inference'), pgvector=pg, numpy=verify(folder, ids, results))
    save('probes', probes)
    save('pool', pool)
    report['probes'] = judge_probes(folder, probes)
    report['lexical_ms_p50_p95'] = {m: np.percentile([row[m + '_ms'] for row in known + probes],
                                                     [50, 95]).round(2).tolist()
                                    for m in ('date', 'relevance', 'partial')}
    save('metrics', report)
    save('ranks', [dict(target=row['target'], group=row['group'], total=row['total'],
                        **{m: rank(row, m) for m in METHODS}) for row in known])
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main(*sys.argv[1:])
