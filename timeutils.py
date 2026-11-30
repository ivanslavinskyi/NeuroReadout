"""UTC storage uses naive timestamps consistently for SQLite compatibility."""
from datetime import datetime, timezone

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)
