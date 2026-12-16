"""Encode catalogue exports incrementally while keeping a complete HTTP response."""
import csv
import io
import json

from fastapi.responses import JSONResponse

from content import RESEARCH_FIELDS, public_article
from queries import article_query, csv_cell

EXPORT_LIMIT = 1000
FETCH_SIZE = 32
CSV_FIELDS = (
    'id', 'original_title', 'authors', 'journal', 'doi', 'source', 'source_status', 'source_text_type',
    'publication_date', 'date_precision', 'publication_date_kind', 'display_date', 'display_date_kind',
    'date_label', 'url', 'summary', 'study_type', 'limitations', *RESEARCH_FIELDS,
    'study_design', 'study_systems', 'methods', 'conditions',
    'topic_status', 'primary_topic', 'topic_ids', 'topic_reason', 'content_version',
)


def _json_bytes(rows):
    with io.BytesIO() as output:
        output.write(b'[')
        for index, article in enumerate(rows):
            if index:
                output.write(b',')
            output.write(JSONResponse(public_article(article)).body)
        output.write(b']')
        return output.getvalue()


def _csv_bytes(rows):
    with io.TextIOWrapper(io.BytesIO(), encoding='utf-8-sig', newline='') as output:
        writer = csv.writer(output)
        writer.writerow(CSV_FIELDS)
        for article in rows:
            row = public_article(article)
            writer.writerow(csv_cell(json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value)
                            for value in (row.get(field) for field in CSV_FIELDS))
        output.flush()
        return output.buffer.getvalue()


def export_body(db, filters, format):
    # One ordered cursor keeps a consistent snapshot across batches. Close it
    # before sending the response so a slow download cannot pin a SQLite reader.
    query = article_query(db, filters).offset(filters.offset).limit(EXPORT_LIMIT)
    with db.scalars(query.statement, execution_options={'yield_per': FETCH_SIZE}) as rows:
        return _json_bytes(rows) if format == 'json' else _csv_bytes(rows)
