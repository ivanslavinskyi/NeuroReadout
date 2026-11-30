# Security model

NeuroReadout is a single-administrator, single-host service. The public UI does not need accounts. Administrator credentials are stored as bcrypt hashes; passwords are not silently truncated. New passwords require at least 12 characters and no more than 72 UTF-8 bytes.

Sessions use cryptographically random tokens; only their hashes are stored in SQLite. Cookies are HttpOnly/SameSite=Strict, Secure when SITE_URL is HTTPS, and expire after 12 hours. Logout deletes the session; explicit CLI password resets revoke all sessions. Authentication checks the user still exists. Mutation requests require a session-bound CSRF token and same-origin checks. There is no default password or hard-coded signing secret.

Public rendering uses Jinja autoescape, safe JSON-LD serialization and DOM text nodes. A restrictive Content Security Policy disallows executable inline scripts and framing. Source links must use HTTP(S). Mutation bodies are capped at 128 KiB before parsing, including chunked transfers. Production SITE_URL must be an HTTPS origin without credentials or extra URL components. SQL search uses bound values; FTS tokens are escaped rather than treated as user-supplied query syntax. Topic slugs/colors and category references are validated. CSV protects against spreadsheet formulas. The unsafe wkhtmltopdf/pdfkit path and JWT/passlib dependencies have been removed.

Hidden articles are filtered across public APIs, HTML, citations, search and export. Old sitemap snapshots can contain a newly hidden URL until the next build, but the article immediately returns 404. Search/admin/library noindex directives are discovery controls, not access control.

The model only produces plain JSON content. Source material is treated as untrusted instructions, and model output is never executed. Strict JSON validates shape, not scientific correctness. Source-derived identifiers and bibliography are kept separate from generated claims.

## Deployment responsibilities

Use HTTPS, one trusted reverse proxy, request-body/rate limits, controlled forwarded headers and restrictive filesystem permissions. Keep database snapshots and `.env` outside served static paths. Configure service restarts, backups and provider project spending limits. Do not enable sensitive request/provider-body logging. The app's token counters are not a hard monetary budget.

Raw abstracts are not republished on public detail pages; original source links are provided. Citation metadata and source updates are best-effort, with missing fields left empty. Review hosting privacy/retention and source terms for the deployment's jurisdiction and use case.

## Reporting

Report a suspected vulnerability privately to `contact@neuroreadout.com`, including reproduction steps and affected paths. Do not include API keys, administrator passwords or a full production database. No response-time guarantee or external security certification is implied.
