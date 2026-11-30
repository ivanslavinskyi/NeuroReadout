# NeuroReadout repository and domain migration

## Project identity

| Item | Current value |
|---|---|
| Project name | NeuroReadout |
| Repository | [ivanslavinskyi/NeuroReadout](https://github.com/ivanslavinskyi/NeuroReadout) |
| Default branch | `main` |
| Production origin | `https://neuroreadout.com` |
| Local development origin | `http://127.0.0.1:8000` |
| Published contact address | `contact@neuroreadout.com` (provision before launch) |
| Example Linux installation | `/srv/neuroreadout` |
| Example Linux service account | `neuroreadout` |
| Publishing timer | `neuroreadout-publish.timer` |

The previous project was named NeuroSummarizer and used `neurosummarizer.online`.
The new repository starts with a snapshot of the current application, without
importing the legacy Git history. The original local branches retain that history;
the old repository is not updated by this migration.

## Repository layout and local setup

The repository root contains `main.py`, `requirements.txt`, `templates/`, `static/`,
`docs/`, `tests/`, `tools/` and `deploy/`. In the original workspace these files
live inside `app/`. The surrounding `backup/`, `update/` and `neurosummarizer/`
directories are legacy local artifacts, not dependencies of a fresh clone.

Clone the new repository and follow the [README](../README.md). Keep `.env`,
SQLite databases and sidecars, snapshots, generated sitemaps, virtual environments,
browser screenshots and local audit evidence outside Git. The empty `database/`
directory is intentional: initialization or an explicit snapshot restore supplies
its contents. CI runs offline tests and an isolated browser fixture; it does not
deploy or process the real corpus.

## Existing installation

The name change does not require article regeneration or a new database. Article
IDs, slugs, summaries, source provenance, jobs and spending counters remain in
the existing database. Normal schema migration is still required when upgrading
from older code; use the [operations runbook](OPERATIONS.md).

1. Stop web and worker processes and disable the previous publishing timer/cron.
   Back up the database with the supplied SQLite backup utility and retain the
   previous code and environment for rollback.
2. Install a reviewed revision of NeuroReadout with Python 3.12 and pinned
   dependencies. If using the deployment templates, create the `neuroreadout`
   service account and give it access to `/srv/neuroreadout` and its data paths.
   Existing custom paths/accounts can be retained by adjusting both unit files.
3. Configure `.env` with `SITE_URL=https://neuroreadout.com` and the intended
   database/sitemap paths. Preserve the existing credentials securely; do not
   copy production credentials into the repository.
4. Provision DNS, HTTPS and reverse-proxy routing for `neuroreadout.com`.
   Redirect `www` to the apex if that hostname is supported. Provision and test
   the published contact mailbox before launch.
5. Run `python init_db.py` and `python sitemap.py` against the chosen database.
   Canonical URLs, Open Graph URLs, RSS links, robots and sitemap locations derive
   from `SITE_URL`; rebuilding sitemaps removes the old origin from generated XML.
   Run `--admin` only when intentionally resetting the administrator password.
6. Start the web service and verify `/health`, the feed, a known article, RSS,
   sitemap, the contact page and administrator login through the new HTTPS origin.
   Ship the updated admin JavaScript and backend together: login now requires
   `X-Requested-With: NeuroReadout`.
7. When the new service is verified, configure permanent redirects on the old
   domain to the same path and query on `https://neuroreadout.com`. Retain TLS for
   the old host while serving redirects. Configure these at the reverse proxy;
   changing the application origin alone does not redirect the old host.
8. Install `deploy/neuroreadout-publish.service` and
   `deploy/neuroreadout-publish.timer` on the host, review their paths/account,
   reload systemd and enable the new timer. Ensure the old
   `neurosummarizer-publish.timer` and legacy cron entries stay disabled so that
   only one scheduler runs. Check `python tools/check_status.py --automatic`.

DNS, TLS, mail routing, redirects and timer installation are deployment work;
they are not performed by cloning the repository or changing its remote.

## Browser data and compatibility

Saved papers, saved searches, read/view timestamps, notes and collections can be transferred using **Reading list → Back up or transfer your library**. Download the JSON file on the old origin, open the new origin, choose the file, review its counts and confirm the merge. To support this route, serve the updated browser assets on the old domain before switching it to unconditional redirects. The file refers to stable article IDs, so both origins must use the migrated catalogue, not an unrelated fresh database.

Storage does not transfer automatically across domains. The new browser workspace reads legacy reading-list/search keys on the same origin and retains existing read marks. Imported saved/read flags and collection memberships are combined; existing nonempty notes take precedence, and exact name/query search duplicates are skipped. Invalid or oversized files and merges exceeding limits leave the current workspace unchanged. Comparison selections, feed display and theme preferences are not included in the backup. Administrators must sign in again on the new domain; the session-cookie name is unchanged.

Exports now download as `neuroreadout.csv` or `neuroreadout.json`. The application
name, page titles, social preview, RSS title, source request identity and public
date labels use NeuroReadout. Historical audit notes may retain the former name
as evidence of the installation at that time.

For rollback, stop the new processes and scheduler before restoring the previous
code, compatible database snapshot, origin configuration and routing. Do not run
legacy migrations against a database upgraded by the current application.
