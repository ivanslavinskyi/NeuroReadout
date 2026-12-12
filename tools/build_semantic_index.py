"""Publish the public search projection atomically. Never runs the publication pipeline."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from semantic_index import refresh, sqlite_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--import-dir', type=Path,
                        help='Trusted local MiniLM bootstrap containing ids.json, texts.json, docs.f32')
    args = parser.parse_args()
    engine = sqlite_engine(os.environ['DATABASE_PATH'])
    try:
        result = refresh(engine, os.environ['SEMANTIC_DSN'], os.environ['SEMANTIC_MODEL_DIR'],
                         args.import_dir)
        print(json.dumps(result))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
