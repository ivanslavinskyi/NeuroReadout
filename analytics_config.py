"""Administrator-managed GA4 configuration; disabled until explicitly configured."""
import re
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from database import AnalyticsSettings

MEASUREMENT_ID = re.compile(r'^G-[A-Z0-9]{4,20}$')
PRIVATE_PATHS = ('/admin', '/api', '/library', '/searches', '/compare')


class AnalyticsForm(BaseModel):
    model_config = ConfigDict(extra='forbid')
    measurement_id: str = Field('', max_length=40)
    enabled: bool = False
    revision: int = Field(ge=0)

    @field_validator('measurement_id')
    @classmethod
    def valid_id(cls, value):
        value = value.strip().upper()
        if value and not MEASUREMENT_ID.fullmatch(value):
            raise ValueError('Enter a GA4 measurement ID such as G-XXXXXXXXXX, not a script or URL')
        return value

    @model_validator(mode='after')
    def enabled_requires_id(self):
        if self.enabled and not self.measurement_id:
            raise ValueError('A measurement ID is required to enable Google Analytics')
        return self


def read_analytics(db):
    row = db.get(AnalyticsSettings, 1)
    return dict(measurement_id=row.measurement_id, enabled=row.enabled, revision=row.revision) if row else dict(measurement_id='', enabled=False, revision=0)


def save_analytics(db, form):
    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    row = db.get(AnalyticsSettings, 1)
    revision = row.revision if row else 0
    if form.revision != revision:
        raise HTTPException(409, 'Analytics settings changed. Reload the saved settings before saving again.')
    if row is None:
        row = AnalyticsSettings(id=1)
        db.add(row)
    row.measurement_id, row.enabled, row.revision = form.measurement_id, form.enabled, revision + 1
    db.commit()
    return read_analytics(db)


def public_measurement_id(db, path):
    if any(path == prefix or path.startswith(prefix + '/') for prefix in PRIVATE_PATHS):
        return None
    value = read_analytics(db)
    return value['measurement_id'] if value['enabled'] and MEASUREMENT_ID.fullmatch(value['measurement_id']) else None


def content_security_policy(analytics=False):
    scripts = "'self'"
    images = "'self' data:"
    connects = "'self'"
    if analytics:
        scripts += ' https://www.googletagmanager.com'
        images += ' https://www.googletagmanager.com https://*.google-analytics.com'
        connects += ' https://www.googletagmanager.com https://*.google-analytics.com https://*.google.com'
    return (f"default-src 'self'; script-src {scripts}; style-src 'self'; img-src {images}; "
            f"connect-src {connects}; font-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'")
