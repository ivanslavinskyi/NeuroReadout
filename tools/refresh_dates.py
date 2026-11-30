"""Preview or explicitly refresh dates of a fixed number of latest canonical papers."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import database
from date_refresh import select_rows, fetch_date_records, update_dates
from tools.backup_db import backup_database
from timeutils import utcnow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--latest', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--apply', action='store_true', help='Write only selected dates, after an automatic SQLite snapshot')
    args = parser.parse_args()
    if not 1 <= args.latest <= 1000:
        parser.error('--latest must be between 1 and 1000')
    if args.output.exists():
        parser.error('Output already exists; choose a new report path')
    database.check()
    selected = select_rows(database, args.latest)
    records = fetch_date_records(selected)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    snapshot = None
    if args.apply:
        snapshot = backup_database(database.path, args.output.with_suffix('.before.db'))
    results = update_dates(database, selected, records, apply=args.apply)
    report = dict(at=utcnow().isoformat(), apply=args.apply, selected=selected,
                  snapshot=str(snapshot) if snapshot else None, results=results)
    args.output.write_text(json.dumps(report, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
    print(json.dumps(dict(report=str(args.output), counts=Counter(r['status'] for r in results))))


if __name__ == '__main__':
    main()
