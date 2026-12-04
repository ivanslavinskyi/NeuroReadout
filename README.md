# NeuroReadout

Neuroscience research discovery for researchers and graduate students. The service collects PubMed and arXiv records, generates a concise structured summary with **GPT-6 Luna**, and publishes it automatically. Optional editing is available; routine editorial review is not required.

- Repository: [ivanslavinskyi/NeuroReadout](https://github.com/ivanslavinskyi/NeuroReadout)
- Production domain: [neuroreadout.com](https://neuroreadout.com)
- Application: Python 3.12, FastAPI, Jinja, SQLite/FTS5 and vanilla JavaScript.

NeuroReadout is the new name of the application previously called NeuroSummarizer. This repository contains the current application at its root. Databases, credentials, local backups and historical audit artifacts are not included. Domain activation and server deployment are separate operations; see the [repository and domain migration guide](docs/MIGRATION.md).

## What is included

The **Forest & Paper** interface uses locally bundled Manrope fonts, the approved brain/dendrite mark, light/dark themes and responsive layouts. The production UI remains server-rendered Jinja with vanilla JavaScript; the design atlas under ignored `design/` is a separate reference and is not a runtime dependency. Article editing groups the original fields into Content, Study facts, Topics, Metadata and SEO tabs, preserving validation and revision protection. See [asset provenance](static/ASSETS.md) and [design verification](design-qa.md).

- Server-rendered research feed, topic pages and permanent article URLs.
- Homepage arrival counts for Today, Last 7 days and Last 30 days, based on first addition to the catalogue in UTC rather than publication or regeneration dates.
- A single strict JSON response for the headline, summary, SEO title, description, keywords, study design and reported limitations.
- Source-derived bibliography, original scientific titles, canonical/OG metadata and safe JSON-LD.
- Mobile layouts, full-text search with phrase matching, relevance ordering, scientific identifiers and server-rendered highlights, removable active filters, stable pagination and dark mode. A browser-local switch offers cards or a compact list with expandable summaries.
- A browser-local Library with independent read history, direct collection assignment, private notes, guarded Undo, filtered RIS export and validated JSON backup/recovery for browser or domain transfers.
- Editable saved searches retaining filters and sort order, filtered RSS, and a row-aligned comparison table for two to four public papers.
- Structured research facts from the same JSON response, read markers, citations, RIS/BibTeX and filtered CSV/JSON export.
- Topic colors controlled in administration, with automatic label text contrast and mobile topic navigation without horizontal scrolling.
- Controlled research tags and outcome/follow-up fields from the same model response.
- Durable bulk updates with exact selection previews, progress, pause/resume/cancel and content-version tracking; selected failures can be retried as a new job with the original history preserved. A separate worker is started explicitly.
- Six admin sections: Articles, Topics, Pages, Status, Archive updates and Analytics. Identifier search, combined publication/protection filters, paginated job diagnostics, optional edits, regeneration, one-version rollback and reversible hiding.
- Optional GA4 connection through Admin → Analytics, with automatic visitor tracking, an informational cookie notice, a visitor opt-out, and exclusions for administration and private browser workspaces. See [Analytics](docs/ANALYTICS.md).
- Page management with a locally bundled Tiptap editor, separate drafts and published versions, preview, revision history, reversible trash, navigation settings and image uploads.
- Revision checks protect article, topic and page edits from stale tabs.
- Daily arrivals, finite initial catch-up, weekly source updates, frozen PubMed ID lists and a locked publishing tick with bounded parallelism.
- Admin spending controls: new-paper priority, separate daily allowance for existing summaries, persistent pause and request counters.
- Pending generation is split into new source arrivals, archive first summaries and updates to existing content, with a filtered article list for each count.
- Exact DOI links across sources, retained preprint/journal versions and one public representative for unambiguous DOI links; conflicting source metadata is kept separate.
- Explicit SQLite migration, backups, revocable administrator sessions, CSRF protection and escaped templates.

Existing summaries survive migration. Public discovery includes only current-contract JSON with an in-scope topic decision; unconverted archive records remain accessible by direct link with noindex. The entire historical corpus is **not** automatically regenerated. Missing source metadata remains empty until that record is collected again or explicitly regenerated; legacy regeneration refreshes the source when possible. Retired PDF export returns HTTP 410.

## Quick start

Python **3.12** is the tested runtime. SQLite must include FTS5. Run commands from the repository directory.

```bash
git clone https://github.com/ivanslavinskyi/NeuroReadout.git
cd NeuroReadout
python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows PowerShell instead:
# .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Copy `.env.example` to `.env`. Set `OPENAI_API_KEY` to enable generation and `ADMIN_PASSWORD` to a unique password of at least 12 characters (at most 72 UTF-8 bytes). Keep `SITE_URL=http://127.0.0.1:8000` for local development; production uses `SITE_URL=https://neuroreadout.com`. It must match the browser origin, including the port. No default admin account is created on startup.

```bash
python init_db.py --seed --admin
python sitemap.py
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [the local service](http://127.0.0.1:8000) and [administration](http://127.0.0.1:8000/admin). A fresh database has no articles until collection runs. `--seed` is an explicit operation for initial topics; omit it when migrating an existing installation.

For an existing installation, copy a consistent server snapshot to a separate destination; never migrate the authoritative backup in place. Replace `/path/to/backup/articles.db` with your actual snapshot path:

```bash
python tools/backup_db.py /path/to/backup/articles.db database/articles.db
python init_db.py --admin
python sitemap.py
```

The current SQLite schema is **12**. Deploy backend and static files together, stop web/worker processes, take a consistent backup, and run `python init_db.py` before restarting an existing installation. Schema 12 adds disabled-by-default analytics settings without modifying articles, credentials or discovery progress. Schema 11 introduced the split FTS index, summary provenance and durable sitemap state. Existing CMS pages and publication snapshots remain intact. Back up the `page-media/` directory beside the database together with the SQLite snapshot. See [page management](docs/STATIC_PAGES.md) and [operations](docs/OPERATIONS.md).

The destination must not already exist. `--admin` resets the configured user's password and revokes sessions; ordinary `python init_db.py` only migrates the schema.

## Run the automation

```bash
python automation.py                       # one due-discovery/publishing tick
python pipeline.py                         # manual new discovery and bounded publishing
python pipeline.py --skip-fetch --limit 5  # bounded generation only
python pipeline.py --skip-fetch --skip-ai  # rebuild sitemap and record a run
python summarize_articles.py --check-model # ONE small paid synthetic JSON request
```

Initial routine limits: 200 model requests per UTC day, at most 10 for existing summaries, 25 candidates per tick and 4 concurrent requests. Change them in Admin → Status; set the existing-paper limit to 0 to spend only on new papers. Source collection allows 100 results **per query per source**. Each model call allows up to 8,000 completion tokens (reasoning plus structured output), a 60-second request timeout and two SDK retries. Routine request reservations persist across restarts; explicit archive jobs and the synthetic model diagnostic are outside that allowance. Request limits are not currency caps. See the operations guide before scheduling production jobs.

## Documentation

- [Repository, branding and production domain migration](docs/MIGRATION.md)
- [Automatic discovery, DOI links and spending controls](docs/AUTOMATIC_PUBLISHING.md)
- [Architecture and data model](docs/ARCHITECTURE.md)
- [AI JSON contract and optional editing](docs/CONTENT_PIPELINE.md)
- [Search syntax, relevance and highlights](docs/SEARCH.md)
- [Sitemap publication and recovery](docs/SITEMAPS.md)
- [SEO and summary provenance](docs/SEO_AND_PROVENANCE.md)
- [Source abstracts, plain-language summaries and input provenance](docs/SOURCE_INPUTS.md)
- [Installation, scheduling, backups and incident runbook](docs/OPERATIONS.md)
- [Public/admin API reference](docs/API.md)
- [Page editor, publishing and arrival counts](docs/STATIC_PAGES.md)
- [Publication dates and metadata-only repairs](docs/PUBLICATION_DATES.md)
- [Saved searches, RSS, comparison and source queries](docs/RESEARCH_TOOLS.md)
- [Content contracts and durable updates](docs/BULK_UPDATES.md)
- [Audited archive campaigns in batches of 1,000](docs/ARCHIVE_CAMPAIGNS.md)
- [Content semantics and quality evaluation](docs/CONTENT_QUALITY.md)
- [Tag coverage, multifocus relevance and audit regression cases](docs/BOUNDARY_QUALITY.md)
- [Development and verification](docs/DEVELOPMENT.md)
- [Security model](SECURITY.md)

Project documentation is maintained in English. Local Russian planning/audit notes and their evidence files are intentionally ignored by Git.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m pip check
node --test tests/workspace.test.cjs tests/library_actions.test.cjs
```

Tests use temporary databases and mocked model/source responses, without spending API credits. For browser verification, start the local server, then run `python tools/ui_smoke.py`. It uses installed Chrome by default; alternatively install Chromium with `python -m playwright install chromium` and pass `--channel chromium`. For the complete isolated admin/mobile acceptance flow, install Chromium and WebKit and run `python tools/review_browser.py` (set `BROWSER_CHANNEL=chromium` if using bundled Chromium instead of installed Chrome). This harness starts its own fixture server, uses synthetic credentials and mocks paid generation. Screenshots remain under ignored `test-results/`.

For the personal-library acceptance flow, run `python tools/review_library.py`. It starts a disposable catalogue and isolated headless browser, blocks external requests, and covers read history, collections, notes, filtered export, Undo, migration and recovery. It uses installed Chrome by default. The broad harness can run only installed Chrome with `BROWSER_ENGINES=chromium BROWSER_CHANNEL=chrome`; the default still checks Chromium and WebKit. Node.js is required for the workspace/action contract tests above.

## Scope

The application helps discover papers; it is not a systematic-review search engine or a source of clinical recommendations. Summaries use available source text (usually an abstract, sometimes a labelled alternative) and can be wrong. Libraries are local to one browser, not user accounts. Save keeps paper identity and personal organization, not an offline copy of the publication. Source collection is bounded, and source corrections/retractions are reflected when those records are fetched again. No deployment, public upload or scheduled paid generation is performed by a local setup.

Topic relevance, editable scope, source queries and migration: [Topic relevance](docs/TOPIC_RELEVANCE.md).
