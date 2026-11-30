"""Operator limits persisted in SQLite; environment values are initial defaults only."""
from pydantic import BaseModel, Field, ConfigDict, model_validator
from database import AutomationConfig
from config import Settings


class Options(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool = True
    daily_limit: int = Field(200, ge=0, le=100000)
    update_daily_limit: int = Field(10, ge=0, le=100000)
    batch_limit: int = Field(25, ge=1, le=500)
    concurrency: int = Field(4, ge=1, le=32)

    @model_validator(mode='after')
    def limits(self):
        if self.update_daily_limit > self.daily_limit:
            raise ValueError('Existing-paper limit must not exceed the total daily limit')
        return self


def read_options(db, settings=None):
    row = db.get(AutomationConfig, 1)
    if row:
        return Options.model_validate_json(row.value)
    settings = settings or Settings.from_env()
    return Options(daily_limit=settings.auto_daily_limit, update_daily_limit=min(10, settings.auto_daily_limit),
                   concurrency=settings.auto_concurrency, batch_limit=min(25, settings.batch_limit))


def save_options(db, options):
    row = db.get(AutomationConfig, 1)
    if row is None:
        row = AutomationConfig(id=1)
        db.add(row)
    row.value = options.model_dump_json()
    db.commit()
