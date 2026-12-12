"""Versioned, replaceable pgvector projection. SQLite always opens read-only."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
from string import ascii_lowercase, ascii_uppercase

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.orm import Session

from database import Article, Category
from topics import visibility

MODEL = 'all-MiniLM-L6-v2/1110a243/avx2/mean96/title-keywords/v1'
FILES = {
    'model.onnx': 'b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21',
    'tokenizer.json': 'be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037',
}
ASCII_LOWER = str.maketrans(ascii_uppercase, ascii_lowercase)
STATE = 'SELECT revision, documents FROM semantic_state WHERE singleton AND model=%s'


def sqlite_engine(path):
    # Preserve URI escaping in SQLite filenames, including literal # and ? characters.
    url = URL.create('sqlite', database=Path(path).resolve(strict=True).as_uri(),
                     query={'mode': 'ro', 'uri': 'true'})
    engine = create_engine(url, connect_args={'check_same_thread': False, 'timeout': 0.25})

    @event.listens_for(engine, 'connect')
    def read_only(connection, _):
        connection.execute('PRAGMA query_only=ON')

    return engine


def revision(db):
    return db.execute(text('SELECT requested_revision FROM sitemap_state WHERE id=1')).scalar_one()


@contextmanager
def postgres(dsn, *, writer=False):
    import psycopg
    with psycopg.connect(dsn, connect_timeout=2,
                         options='-c lock_timeout=1500 -c statement_timeout=' +
                         ('900000' if writer else '1800')) as conn:
        if not writer:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        yield conn


def source_text(title, keywords):
    return (title or '') + '. ' + (keywords or '')


def digest(value):
    return sha256(value.encode('utf-8')).hexdigest()


class Encoder:
    """Pinned ONNX weights, no model hub client or external inference."""
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        folder = Path(folder)
        for name, expected in FILES.items():
            if sha256((folder / name).read_bytes()).hexdigest() != expected:
                raise ValueError(f'Unexpected model hash for {name}')
        self.tokenizer = Tokenizer.from_file(str(folder / 'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=96)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.add_session_config_entry('session.intra_op.allow_spinning', '0')
        self.session = ort.InferenceSession(str(folder / 'model.onnx'), sess_options=options,
                                            providers=['CPUExecutionProvider'])

    def encode(self, batch):
        import numpy as np
        tokens = self.tokenizer.encode_batch(batch)
        mask = np.array([t.attention_mask for t in tokens], dtype=np.int64)
        inputs = dict(input_ids=np.array([t.ids for t in tokens], dtype=np.int64),
                      attention_mask=mask, token_type_ids=np.zeros_like(mask))
        hidden, = self.session.run(None, inputs)
        pooled = (hidden * mask[:, :, None].astype(np.float32)).sum(axis=1)
        return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)


def payload(row, categories):
    data = json.loads(row.ai_content)
    topics = json.loads(row.topic_override) if row.topic_override else data
    # SQLite LIKE folds ASCII only. Store the same form for literal keyword filters.
    tags = dict(source=row.source, keyword=(row.keywords or '').translate(ASCII_LOWER),
                category_id=[categories[n] for n in topics['topic_ids'] if n in categories],
                study_design=data.get('study_design'), study_system=data.get('study_systems', []),
                condition=data.get('conditions', []), method=data.get('methods', []))
    return json.dumps(tags, ensure_ascii=False, separators=(',', ':'))


def changes(engine, old):
    """Read one coherent WAL snapshot, releasing it before inference or publication."""
    changed = []
    with Session(engine) as db:
        db.execute(text('BEGIN'))
        version = revision(db)
        categories = dict(db.query(Category.name, Category.id).all())
        rows = db.query(Article.id, Article.title, Article.keywords, Article.source,
                        Article.ai_content, Article.topic_override).filter(visibility())
        count = 0
        for row in rows.order_by(Article.id).yield_per(256):
            count += 1
            value = source_text(row.title, row.keywords)
            tags = payload(row, categories)
            fingerprint, metadata = digest(value), digest(tags)
            prior = old.pop(row.id, None)
            if prior != (fingerprint, metadata):
                changed.append((row.id, fingerprint, metadata, tags,
                                None if prior and prior[0] == fingerprint else value))
    return version, count, changed, list(old)


def bootstrap(folder):
    """Optional offline bootstrap. Only the exact same ID and input qualify."""
    import numpy as np
    folder = Path(folder)
    ids, texts = [json.loads((folder / name).read_text(encoding='utf-8'))
                  for name in ('ids.json', 'texts.json')]
    vectors = np.memmap(folder / 'docs.f32', dtype='<f4', mode='r')
    vectors = vectors.reshape(len(ids), 384)
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-5):
        raise ValueError('Unnormalized bootstrap vectors')
    return {(key, digest(value)): vectors[i]
            for i, (key, value) in enumerate(zip(ids, texts, strict=True))}


def vector_literal(row):
    return '[' + ','.join(map(str, row.tolist())) + ']'


def refresh(engine, dsn, model_dir, import_dir=None):
    """Single writer, atomic insert/update/removal plus marker. Readers see complete revisions."""
    with postgres(dsn, writer=True) as pg:
        if not pg.execute('SELECT pg_try_advisory_xact_lock(4379021850)').fetchone()[0]:
            return {'status': 'busy'}
        pg.execute('''CREATE TABLE IF NOT EXISTS semantic_state (
            singleton boolean PRIMARY KEY CHECK (singleton), model text NOT NULL,
            revision bigint NOT NULL, documents integer NOT NULL)''')
        pg.execute('''CREATE TABLE IF NOT EXISTS semantic_documents (
            id bigint PRIMARY KEY, fingerprint text NOT NULL, metadata text NOT NULL,
            tags jsonb NOT NULL, embedding vector(384) NOT NULL)''')
        state = pg.execute(STATE, (MODEL,)).fetchone()
        with Session(engine) as db:
            if state and state[0] == revision(db) and not import_dir:
                return {'status': 'unchanged', 'revision': state[0], 'documents': state[1]}
        old = {key: (fp, meta) if state else None for key, fp, meta in
               pg.execute('SELECT id,fingerprint,metadata FROM semantic_documents')}
        version, count, changed, removed = changes(engine, old)
        known = bootstrap(import_dir) if import_dir else {}
        encoded = reused = 0
        model = None
        updates = [row for row in changed if row[-1] is not None]
        attributes = [(meta, tags, key) for key, _, meta, tags, value in changed if value is None]
        if attributes:
            with pg.cursor() as cursor:
                cursor.executemany('UPDATE semantic_documents SET metadata=%s,tags=%s::jsonb WHERE id=%s',
                                   attributes)
        if removed:
            pg.execute('DELETE FROM semantic_documents WHERE id = ANY(%s)', (removed,))
        if updates:
            pg.execute('CREATE TEMP TABLE stage (LIKE semantic_documents) ON COMMIT DROP')
            with pg.cursor().copy('COPY stage (id,fingerprint,metadata,tags,embedding) FROM STDIN') as stream:
                for start in range(0, len(updates), 32):
                    batch = updates[start:start+32]
                    pending = [value for key, fp, _, _, value in batch if (key, fp) not in known]
                    if pending:
                        model = model or Encoder(model_dir)
                        generated = iter(model.encode(pending))
                        encoded += len(pending)
                    for key, fp, meta, tags, value in batch:
                        if (key, fp) in known:
                            vector = known[key, fp]
                            reused += 1
                        else:
                            vector = next(generated)
                        stream.write_row((key, fp, meta, tags, vector_literal(vector)))
            pg.execute('''INSERT INTO semantic_documents SELECT * FROM stage ON CONFLICT (id)
                          DO UPDATE SET fingerprint=excluded.fingerprint, metadata=excluded.metadata,
                          tags=excluded.tags, embedding=excluded.embedding''')
        if pg.execute('SELECT count(*) FROM semantic_documents').fetchone()[0] != count:
            raise RuntimeError('Incomplete semantic projection')
        pg.execute('''INSERT INTO semantic_state VALUES (true,%s,%s,%s)
                      ON CONFLICT (singleton) DO UPDATE SET model=excluded.model,
                      revision=excluded.revision, documents=excluded.documents''', (MODEL, version, count))
        return dict(status='published', revision=version, documents=count, encoded=encoded,
                    imported=reused, removed=len(removed), metadata_only=len(attributes))
