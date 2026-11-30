"""Preview/apply reviewed topic defaults; preserve custom queries and snapshot changes."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import database, Category
from init_db import INITIAL
from source_queries import TOPIC_QUERIES


def update_queries(db_store=database, apply=False):
    legacy = {name: {queries} for name, _, queries, _ in INITIAL}
    legacy['neuroimaging'].add('neuroimaging,brain imaging,fMRI,MRI brain,PET brain')
    with db_store.session() as db:
        changes = []
        for row in db.query(Category).all():
            if row.name in legacy and row.search_queries in legacy[row.name] and row.search_queries != TOPIC_QUERIES[row.name]:
                changes.append(dict(id=row.id, name=row.name, before=row.search_queries, after=TOPIC_QUERIES[row.name]))
        if apply and changes:
            folder = db_store.path.parent / 'query-backups'; folder.mkdir(exist_ok=True)
            snapshot = folder / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
            with snapshot.open('x', encoding='utf-8') as stream: json.dump(changes, stream, indent=2)
            for change in changes: db.get(Category, change['id']).search_queries = change['after']
            db.commit()
    return changes


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(json.dumps({'applied': args.apply, 'changes': update_queries(apply=args.apply)}, indent=2))
