"""Export the generated model schema, or verify the checked-in artifact with --check."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from content import SCHEMA, GENERATION_SCHEMA


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, schema in [('article-content.schema.json', SCHEMA), ('article-generation.schema.json', GENERATION_SCHEMA)]:
        target = ROOT / 'docs' / name
        if args.check:
            if json.loads(target.read_text(encoding='utf-8-sig')) != schema:
                raise SystemExit('Schema artifact is stale; run python tools/export_content_schema.py')
        else:
            target.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('Content and generation schemas are synchronized.' if args.check else 'Exported content and generation schemas.')


if __name__ == '__main__':
    main()
