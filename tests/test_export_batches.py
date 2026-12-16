"""Wire compatibility and bounded row hydration for catalogue downloads."""
import csv
import io
import json

import pytest
from fastapi.responses import JSONResponse
from sqlalchemy import event, insert

import export_articles
from content import CONTENT_VERSION, public_article
from database import Article
from queries import Filters, article_query, csv_cell


# Freeze the original column order independently of the implementation.
FIELDS = ('id original_title authors journal doi source source_status source_text_type '
          'publication_date date_precision publication_date_kind display_date display_date_kind '
          'date_label url summary study_type limitations research_question population sample_size '
          'comparator key_result primary_outcome follow_up study_design study_systems methods '
          'conditions topic_status primary_topic topic_ids topic_reason content_version').split()


def add_papers(store, generated, count):
    data = dict(generated, summary='Résultats, "quotes"\r\nβ → 🧠', methods=['fmri', 'eeg'])
    record = dict(title='=1+2', authors='\tName, Author', journal='Médecine',
                  summary=data['summary'], source='PubMed', content_version=CONTENT_VERSION,
                  ai_content=json.dumps(data))
    with store.session() as db:
        db.execute(insert(Article), [dict(record, source_id=str(i + 1)) for i in range(count)])
        db.add(Article(**record, is_hidden=True, source_id='999999'))
        db.commit()


def legacy_csv(papers):
    out = io.StringIO(newline='')
    writer = csv.writer(out)
    writer.writerow(FIELDS)
    for row in papers:
        writer.writerow([csv_cell(json.dumps(row[f], ensure_ascii=False)
                                  if isinstance(row.get(f), list) else row.get(f)) for f in FIELDS])
    return ('\ufeff' + out.getvalue()).encode('utf-8')


@pytest.mark.parametrize('expected', [0, 1, 32, 33, 1000])
def test_export_matches_original_bytes_headers_filters_and_limit(client, store, generated, expected):
    add_papers(store, generated, expected + 2 + int(expected == 1000))
    params = dict(offset=2, limit=1, q='imaging', qv=2, method='fmri', sort_by='relevance')
    with store.session() as db:
        original = article_query(db, Filters(**params)).offset(2).limit(1000).all()
        papers = [public_article(row) for row in original]
    assert len(papers) == expected
    assert all(row['source_id'] != '999999' for row in papers)
    for fmt, media, body in [('csv', 'text/csv; charset=utf-8', legacy_csv(papers)),
                             ('json', 'application/json', JSONResponse(papers).body)]:
        response = client.get('/api/export/' + fmt, params=params)
        assert response.status_code == 200
        assert response.headers['content-disposition'] == f'attachment; filename="neuroreadout.{fmt}"'
        assert response.headers['content-type'] == media
        assert response.headers['content-length'] == str(len(body))
        assert response.headers['x-export-limit'] == '1000'
        assert response.content == body


@pytest.mark.parametrize('fmt', ['json', 'csv'])
@pytest.mark.parametrize('fail', [False, True])
def test_export_uses_one_bounded_cursor_and_closes_on_error(store, generated, monkeypatch, fmt, fail):
    add_papers(store, generated, 99)
    loaded = rendered = 0
    cursors = []
    with store.session() as db:
        scalars = db.scalars

        def track_cursor(*args, **kwargs):
            result = scalars(*args, **kwargs)
            cursors.append(result)
            return result

        @event.listens_for(db, 'loaded_as_persistent')
        def track_loaded(session, item):
            nonlocal loaded
            if isinstance(item, Article):
                loaded += 1

        def render(article):
            nonlocal rendered
            assert 0 < loaded - rendered <= 32
            rendered += 1
            if fail and rendered == 35:
                raise ValueError('synthetic encoding failure')
            return public_article(article)

        monkeypatch.setattr(db, 'scalars', track_cursor)
        monkeypatch.setattr(export_articles, 'public_article', render)
        if fail:
            with pytest.raises(ValueError, match='synthetic encoding failure'):
                export_articles.export_body(db, Filters(), fmt)
        else:
            export_articles.export_body(db, Filters(), fmt)
            assert rendered == loaded == 99
        assert len(cursors) == 1 and cursors[0].closed
