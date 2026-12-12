"""Configuration shared by the web app and the single-process worker."""
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import load_dotenv
ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env')

@dataclass(frozen=True)
class Settings:
    database_path: Path
    site_url: str
    model: str
    secure_cookie: bool
    batch_limit: int
    source_limit: int
    sitemap_dir: Path
    max_abstract_chars: int = 32000
    max_output_tokens: int = 8000
    api_timeout: float = 60.0
    auto_daily_limit: int = 200
    auto_concurrency: int = 4
    semantic_enabled: bool = False

    @classmethod
    def from_env(cls):
        site = os.getenv('SITE_URL', 'http://127.0.0.1:8000').rstrip('/')
        parts = urlsplit(site)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.path
                or parts.query or parts.fragment or parts.username or parts.password):
            raise ValueError('SITE_URL must be an absolute origin without a path')
        if parts.scheme == 'http' and parts.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('SITE_URL must use HTTPS except for local development')
        if parts.port is not None and not 1 <= parts.port <= 65535:
            raise ValueError('Invalid SITE_URL port')
        db = Path(os.getenv('DATABASE_PATH', str(ROOT / 'database/articles.db')))
        maps = Path(os.getenv('SITEMAP_DIR', str(ROOT / 'database/sitemaps')))
        return cls(db.resolve(), site, os.getenv('OPENAI_MODEL', 'gpt-6-luna'),
                   parts.scheme == 'https', min(500, max(1, int(os.getenv('BATCH_LIMIT', '50')))),
                   min(1000, max(1, int(os.getenv('SOURCE_LIMIT', '100')))), maps.resolve(),
                   min(100000, max(1000, int(os.getenv('MAX_ABSTRACT_CHARS', '32000')))),
                   min(8000, max(600, int(os.getenv('MAX_OUTPUT_TOKENS', '8000')))),
                   min(180.0, max(10.0, float(os.getenv('OPENAI_TIMEOUT', '60')))),
                   min(100000, max(0, int(os.getenv('AUTO_DAILY_LIMIT', '200')))),
                   min(32, max(1, int(os.getenv('AUTO_CONCURRENCY', '4')))),
                   semantic_enabled=os.getenv('SEMANTIC_ENABLED', '0') == '1')
