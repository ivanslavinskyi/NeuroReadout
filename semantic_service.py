"""Loopback-only vector retrieval service. Run Uvicorn without request access logs."""
from contextlib import asynccontextmanager
import logging
import os
from threading import Event, Thread
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from queries import Filters
from search import parse_search
from semantic_index import Encoder, postgres, sqlite_engine
from semantic_rank import FILTERS, Ranker, Unavailable

logger = logging.getLogger(__name__)
Identifier = Annotated[StrictInt, Field(ge=1, le=9223372036854775807)]


class RankRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['search', 'related', 'library']
    q: str = Field('', max_length=200)
    ids: list[Identifier] = Field(default_factory=list, max_length=3)
    filters: dict = Field(default_factory=dict)
    limit: StrictInt = Field(10, ge=1, le=20)

    @model_validator(mode='after')
    def check_contract(self):
        if self.filters.keys() - FILTERS:
            raise ValueError('Unexpected filter')
        Filters(**self.filters)
        if self.mode == 'search':
            parsed = parse_search(self.q, 2)
            if self.ids or not parsed.expression or '"' in self.q:
                raise ValueError('Use an ordinary text question')
        elif (self.q or not self.ids or len(set(self.ids)) != len(self.ids)
              or (self.mode == 'related' and len(self.ids) != 1)):
            raise ValueError('Expected distinct seed articles')
        return self


def precompute(ranker, stop):
    """Warm the newest papers after publication. Older papers fill the same LRU on demand."""
    warmed = None
    while not stop.wait(10 if warmed is None else 90):
        try:
            status = ranker.health()
            generation = (status['revision'], status['indexed_revision'])
            if generation == warmed:
                continue
            with postgres(ranker.dsn) as pg:
                keys = [r[0] for r in pg.execute(
                    'SELECT id FROM semantic_documents ORDER BY id DESC LIMIT 12')]
            for key in keys:
                if stop.wait(1):
                    return
                ranker.rank('related', '', [key], Filters(), 3, background=True)
            warmed = generation
        except Exception as error:
            logger.warning('Neighbor warmup deferred (%s)', type(error).__name__)


def create_service(ranker=None):
    @asynccontextmanager
    async def lifespan(app):
        if ranker is not None:
            app.state.ranker = ranker
            yield
            return
        engine = sqlite_engine(os.environ['DATABASE_PATH'])
        app.state.ranker = Ranker(engine, os.environ['SEMANTIC_DSN'],
                                  Encoder(os.environ['SEMANTIC_MODEL_DIR']))
        stop = Event()
        thread = Thread(target=precompute, args=(app.state.ranker, stop), daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=5)
            engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def execute(fn):
        try:
            return fn()
        except Exception as error:
            # DB/driver messages and queries can contain reader text or DSN fields.
            if not isinstance(error, Unavailable):
                logger.warning('Semantic retrieval failed (%s)', type(error).__name__)
            raise HTTPException(503, 'Semantic retrieval unavailable') from None

    @app.get('/health')
    def health():
        return dict(status='ok', **execute(app.state.ranker.health))

    @app.post('/rank')
    def rank(body: RankRequest):
        return execute(lambda: app.state.ranker.rank(body.mode, body.q, body.ids,
                                                      Filters(**body.filters), body.limit))

    return app


app = create_service()
