"""Read-only catalogue benchmark. Use a private offline snapshot, never a live load test."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    path = args.database.resolve(strict=True)
    from sqlalchemy import create_engine, event, text
    from sqlalchemy.orm import sessionmaker
    from fastapi.testclient import TestClient
    from arrival_counts import recent_arrivals
    from catalogue_cache import CatalogueCache
    from config import Settings
    from database import Category
    from main import create_app
    from queries import Filters, article_count, article_query, articles_by_ids
    from topics import collection_counts

    engine = create_engine('sqlite:///' + path.as_uri() + '?mode=ro&uri=true',
                           connect_args={'check_same_thread': False})
    @event.listens_for(engine, 'connect')
    def read_only(connection, record):
        connection.execute('PRAGMA query_only=ON')
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    cache = CatalogueCache(sessions)
    result = {'database': path.name, 'mode': 'read-only, offline, no lifespan/worker'}
    with sessions() as db:
        if db.execute(text('PRAGMA user_version')).scalar_one() != 12:
            raise ValueError('Benchmark requires schema 12; migrate only your offline snapshot first.')
        result['records'] = db.execute(text('SELECT count(*) FROM articles')).scalar_one()
        categories = [(c.id, c.name) for c in db.query(Category).order_by(Category.id)]

    def measure(fn):
        start = perf_counter()
        value = fn()
        return value, round(perf_counter() - start, 4)

    checks = [('home', Filters()), ('search', Filters(q='imaging'))]
    checks += [(slug, Filters(category_id=id)) for id, slug in categories[:4]]
    measurements = []
    for label, filters in checks:
        def baseline():
            with sessions() as db:
                total = article_count(db, filters)
                ids = tuple(a.id for a in article_query(db, filters).limit(filters.limit))
                counts = collection_counts(db)
                arrivals = recent_arrivals(db) if not filters.category_id else None
                return total, ids, counts, arrivals
        def cached():
            total, ids = cache.page(filters)
            counts = cache.topics()
            arrivals = cache.arrivals() if not filters.category_id else None
            with sessions() as db:
                ids = tuple(a.id for a in articles_by_ids(db, ids))
            return total, ids, counts, arrivals
        _, baseline_first = measure(baseline)
        old, baseline_time = measure(baseline)
        new, cold_time = measure(cached)
        warm, warm_time = measure(cached)
        assert old[:3] == new[:3] == warm[:3], label
        if old[3]:
            for key in ('today', 'last_7_days', 'last_30_days'):
                assert old[3][key] == new[3][key] == warm[3][key], (label, key)
        row = dict(route=label, total=old[0], baseline_first_seconds=baseline_first,
                   baseline_seconds=baseline_time,
                   cache_first_seconds=cold_time, cache_warm_seconds=warm_time, same_results=True)
        measurements.append(row)
        print(json.dumps(row), flush=True)
    result['queries'] = measurements

    store = SimpleNamespace(path=path, session=sessions, engine=engine)
    settings = replace(Settings.from_env(), database_path=path, site_url='http://testserver')
    # No context-manager startup: sitemap lifespan may write and is not benchmarked.
    client = TestClient(create_app(settings, store))
    try:
        client.get('/')  # prime this independent application's cache
        paths = ['/'] + ['/topics/' + slug for _, slug in categories[:4]]
        for route in paths:
            client.get(route)
        def request(index):
            route = paths[index % len(paths)]
            response, elapsed = measure(lambda: client.get(route))
            assert response.status_code == 200, (route, response.status_code)
            return dict(route=route, status=response.status_code, seconds=elapsed)
        result['http_warm'] = [request(i) for i in range(len(paths))]
        with ThreadPoolExecutor(max_workers=6) as pool:
            result['http_concurrent_6'] = list(pool.map(request, range(18)))
    finally:
        client.close()
        engine.dispose()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key.startswith('http_')}), flush=True)


if __name__ == '__main__':
    main()
