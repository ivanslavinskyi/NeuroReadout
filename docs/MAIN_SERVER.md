# NeuroReadout on MainServer

## 12 December 2026 — semantic discovery

The web and semantic services run release
`/opt/neuroreadout/releases/20261212-semantic-4cd4711` from application commit
`4cd4711eb60e97364571a58d9fc322f31f2e8953`. Activated at 19:17 UTC
(20:17 Europe/Zurich) after [all four CI jobs](https://github.com/ivanslavinskyi/NeuroReadout/actions/runs/49014690497)
passed. Linux passed 747 tests with eight skips and Windows passed 746
with nine skips. The separate native pgvector job passed all 93 tests.
Chromium and WebKit exercised the new flows as well as existing browser checks.

The web flag lives in
`/etc/systemd/system/neuroreadout-web.service.d/50-discovery.conf`.
The publishing worker kept its PID. SQLite remains authoritative at schema
12. A separate PostgreSQL 17 instance with pgvector holds a rebuildable
projection of 79,153 public papers at revision 58,109 at launch. A timer
checks for updates every five minutes after each pass. Service layout and
refresh procedures are in [semantic operations](../deploy/mainserver/semantic-operations.md).

Production HTTPS checks covered the example question, retry after zero
results, source and human-study filters, PMID routing, no suggestions for
unrecognized text, blocked requests, related papers, four-way Compare,
Library selection and exclusions, Methodology, Privacy, RSS and health.
Desktop Chromium at 1440 px and mobile WebKit at 390 px passed in light
and dark mode respectively. Six concurrent HTTPS searches all returned
ten results in 584–1,032 ms. Warm loopback web p95 for the example question
was 308 ms and for a source- and topic-filtered glioblastoma query 277 ms
(12 sequential calls each). Home page p95 was 65 ms before and 59 ms after
the switch (20 calls each). These short checks do not establish capacity
under sustained traffic. Before activation, stopping the isolated database
returned 503 from the ranker while the original web health check stayed 200.
The index and ranker recovered.

The [release probes](../tools/search_study/release-4cd4711.json) record
the first three IDs and accepted matches for the fixed
[offline prompts](../tools/search_study/probes.json). The three ranking
modules matched the deployed SHA-256 hashes. Two independent AI reviewers
had to agree on direct relevance from original titles and keywords.
77 positions reused existing judgments and 19 new pairs were reviewed
without the ranks. At least one relevant result appeared in the first
three for 10/16 questions versus 1/16 with standard search, including
9/15 previously empty searches. Standard relevance and discovery each
covered 16/16 short terms. All four negative controls returned no papers.
Some phrase boosts were developed on these prompts. Reader outcomes
and performance on unseen prompts remain unmeasured.

### Rollback of this release

The root-only deployment directory contains a consistent SQLite backup
verified by `quick_check`, the manifest, previous release link target,
preflight results and activation record. For this specific rollout run
the following commands on MainServer as root.

```bash
cd /root/neuroreadout-deploy-20261212-semantic-4cd4711
python3 -B switch.py rollback
curl -fsS https://neuroreadout.com/health
```

The helper checks the current release, removes the matching flag override,
switches the web link back to `20261212-pending-linked-8b8f904` and restarts
only the web service. Manual and automatic rollback paths were rehearsed
on temporary links with simulated HTTP and service restarts. Check regular
search and follow [the service shutdown procedure](../deploy/mainserver/semantic-operations.md#rollback)
if the optional stack should also stop. Preserve the live catalogue and any
articles published since release.

## 12 December 2026 — linked versions in generation status

Release at that rollout: `/opt/neuroreadout/releases/20261212-pending-linked-8b8f904`,
application commit `8b8f9046db1ae003a59a351e0d2f0dcc20f7f9eb` (implementation
`813e741662c1fd7e4be6b7fff5cc8b1bd9cd26f6`). Activated at 09:38 UTC
(10:38 Europe/Zurich), after Linux, Windows and browser CI passed.

Admin pending cards and their filters now use the worker's existing DOI
representative rule to separate linked versions from new/archive/update groups.
The summary reads **0 pending, 2 linked versions**. The linked list identifies
arXiv record 106763 as covered by PubMed 40048, and 53173 by PubMed 26188, with
links to those records. Waiting for a viable preferred version is distinguished
from already generated content. Hidden or exhausted preferred versions, ambiguous
DOI groups and explicit regeneration preserve the existing fallback behavior.
Stored AI statuses and source records are not rewritten; the all-status pending
filter is labelled "Pending / linked" to make its broader scope explicit.

Validation: 656 Python tests passed, six skipped, five subtests passed. Focused
tests cover the linked partition, matching drill-downs, live details, overrides
and fallback. Chromium pending acceptance is now included in CI. Local general
WebKit acceptance passed on retry after a transient navigation-time fetch error;
the final GitHub browser job passed. Authenticated production checks covered both
themes at 390/1440px, counts, all four filters, covered labels and the link to the
ready PubMed editor, with no overflow or JavaScript errors. The temporary admin
session was logged out after verification.

Only the web service restarted (PID 3855979); worker PID 3681300 and the publishing
timer remain active. The four involved source records matched the pre-release
snapshot exactly. Public pages and both sitemap endpoints returned 200; the
published FPGL version remains indexable and its preserved preprint remains
`noindex,follow`. No generation, content publication, schema or crawler-policy
change was made. The backup (SQLite quick_check passed), original article rows,
checksums and activation record are under
`/root/neuroreadout-deploy-20261212-pending-linked/`. Local browser/HTTPS evidence
is under `.audit-local/deploy-20261212-pending-linked/`. Rollback only requires
switching to the prior retained release and restarting the web service.

## 11 December 2026 — support portrait and PayPal profile link

Release at that rollout: `/opt/neuroreadout/releases/20261211-support-portrait-7eb56c2`,
application commit `7eb56c25f15cf7493a6e6f7ef06e615e6ebee5eb`.
Activated at 18:52 UTC (19:52 Europe/Zurich) after Linux, Windows and browser CI
passed. Support revision 4 adds the existing author portrait; About revision 8
replaces Contact in the author row with PayPal and shortens the repository label
to GitHub. The rest of both documents and the other three support publications
are unchanged. A subsequent CMS plan was entirely unchanged.

The PayPal link uses the approved hosted-button URL with `nofollow` and a 16px
Phosphor micro-logo. The profile row fits at 320px with all three brand icons and
external arrows, in both themes. Local validation: 47 focused Python tests and
Chromium/WebKit at 320/390/1440px passed. Live Chromium repeated the six layouts:
portrait loaded, profile links stayed on one line, no overflow or JavaScript
errors. Public HTTPS checks confirmed the portrait, icon, CMS pages, home, article,
API, citation and sitemap endpoints returned 200; canonical and noindex policies
remain correct. The CMS sitemap still includes six indexable pages.

Only the web service restarted (PID 3329875). The worker and publishing timer
remain active. The pre-release database backup, original CMS rows, media archive,
checksums, release archive, publication plan and activation record are protected
under `/root/neuroreadout-deploy-20261211-support-portrait/`. Local acceptance
evidence is under `.audit-local/deploy-20261211-support-portrait/`. The previous
release is retained; rollback only needs the prior About/Support publications
from CMS history and the previous web release, not a full database restore.

## 11 December 2026 — project story and PayPal support

Release at that rollout: `/opt/neuroreadout/releases/20261211-support-70196cd`,
application commit `70196cdcebadf5d1e537c9a2a17788eb29cd17d0`.
Activated at 18:15 UTC (19:15 Europe/Zurich) after all three CI jobs passed.
Local acceptance: 645 Python tests passed, six skipped, five subtests passed;
dependency checks passed. Chromium and WebKit covered light/dark and 320/390/1440px
layouts, contrast, link activation and return-page policy. Chromium uses real Tab
traversal; WebKit uses focus plus Enter to accommodate its native link-tab setting.
The external payment destination is intercepted only in the offline acceptance.

The article template has a primary PayPal action beside the upper reading controls
and a separate shared support panel after the scientific content. Both use the
existing theme and exact approved hosted-button URL with `nofollow noopener`.
Donation copy is excluded from snippets and scientific API/citation/export/JSON-LD
data. The homepage, information navigation and footer link to `/support/`.

Published through normal CMS history and revision checks:

- About revision 6: approved author story; project description, portrait and prior
  GitHub/LinkedIn links preserved, Contact and support links included.
- Privacy revision 4: voluntary contributions and the official PayPal privacy link.
- Support, support-thank-you and support-cancelled: new published pages, revision 2.

All five pages returned HTTPS 200. Support is indexable; both return pages have
`noindex,follow` and are absent from navigation and sitemap even if their CMS footer
toggle is enabled. The CMS sitemap now contains six indexable pages, including
Support. The article sitemap revision stayed 57254 and the old-generation sitemap
probe still returned 200. A second CMS publication plan was entirely unchanged.
Only the web process restarted (PID 3307934); worker PID 2893169 and the publisher
timer remained active. No schema migration, nginx change or article edit was needed.

Live Chromium checks at 390/1440px in both themes passed without overflow or JS
errors. The upper button was visible in the initial mobile viewport, including
with the existing cookie notice. Verified example:
[Epilepsy article](https://neuroreadout.com/articles/106740-too-much-too-little-or-in-the-wrong-place-voltage-gated-sodium-channel-dysregulation-in-epilepsy).
The short post-release log sample contained 164 HTTP 200s and 23 redirects, including
four verified common-Google-crawler HTTP 200s; no 429 or 5xx occurred in that window.

PayPal's exact destination was opened read-only in a fresh Chrome session. PayPal
returned HTTP 403 and a security-challenge error, so the payment screen could not
be verified from that automated session. No transaction, login or bypass occurred.

The SQLite backup (quick_check passed), portrait/media archive, original CMS rows,
checksums, Git archive, content plan and activation record are protected under
`/root/neuroreadout-deploy-20261211-support/`. Local HTTPS and browser evidence is
under `.audit-local/deploy-20261211-support/`; PayPal's blocked-screen evidence is
under `.audit-local/paypal-ui-review/`. The prior sitemap release is retained.
For rollback, restore the previous About/Privacy publications through CMS history
and unpublish the three new pages before switching to the prior web release; old
code does not enforce the return-page noindex policy. Retain unrelated newer data
and do not restore the entire database merely to undo these page changes.

## 9 December 2026 — stable and backwards-compatible sitemaps

Release at that rollout: `/opt/neuroreadout/releases/20261209-sitemaps-c90b0b1`,
application commit `c90b0b17584561c6989f72b26b27e1036546cdde`.
Activated at 10:04 UTC (11:04 Europe/Zurich), after Linux, Windows and browser
CI passed. Local acceptance: 633 Python tests passed, six skipped. Schema remains
12; nginx and crawler exemptions are unchanged. Both web and worker were restarted
from the new release, with the publisher timer paused during the switch and then
resumed. All sitemap writers must use the new publication policy together.

The index now advertises permanent `/sitemap-catalogue-0.xml` through
`/sitemap-catalogue-8.xml`, plus `/sitemap-pages.xml`. Historical generation URLs
serve the corresponding current complete chunk instead of 410, including after
old files are cleaned up. Compatible last-complete publications remain readable
while content changes await publication or a replacement fails. Unchanged build
requests reuse the existing files and publication timestamps. See
[Sitemap lifecycle](SITEMAPS.md) for the full contract and failure boundaries.

Public HTTPS verification found all ten child maps readable, containing 77,824
unique URLs: 77,814 articles, home, four topics and five CMS pages. The article URL
set matched the live public-visibility query exactly. Twenty-five historical
URLs returned 200 and byte-identical current chunks, including URLs for which
verified Google crawlers had previously received 410. Two explicit CLI
builds preserved the generation, revisions, file mtimes and publication clocks.
Home, all four topics and a sample article returned 200, self-canonicals and no
noindex. Robots.txt still advertises the same root index.

An isolated production database copy also verified a real content edit followed
by rebuilding: index URLs stayed identical and legacy URLs resolved to the updated
chunks. These checks did not edit production articles. During the initial live
observation, verified common Google crawler IPs received 56 HTTP 200s and three
301s, with no 429 or 5xx. No new Google sitemap fetch was observed in that short
window; successful endpoint checks do not prove Search Console reprocessing or
index inclusion. Keep submitting only `https://neuroreadout.com/sitemap.xml`;
resubmitting that same index after this repair can request a fresh read.

Archive/manifest, consistent pre-release SQLite backup, isolated validation,
activation record and live verification are protected under
`/root/neuroreadout-deploy-20261209-sitemaps/`. The prior release
`/opt/neuroreadout/releases/20261207-crawl-logo-a74bbf5` is retained. Emergency
rollback must pause the publisher, switch the symlink and restart both web and
worker before resuming the timer; the old code rebuilds its old policy at startup.
No database restore or schema migration is required. Such a rollback also restores
the historical sitemap availability defect and should only be an emergency measure.

## 7 December 2026 — crawl policy and logo follow-up

Release at that rollout: `/opt/neuroreadout/releases/20261207-crawl-logo-a74bbf5`,
application commit `a74bbf5c6f5351a18d9c85386af3542f1450b2a7`.
Activated at 11:53 UTC (12:53 Europe/Zurich), after all three GitHub CI jobs passed.
Schema remains 12. Only the web process restarted; the worker kept PID 3821513.
Both vhost templates passed validation against the host configuration before
activation, and nginx was gracefully reloaded. The first crawler-list refresh
succeeded; the daily timer is enabled with 317 validated Google CIDRs.

Local acceptance: 630 Python tests passed, six skipped (including the Linux-only
nginx integration on Windows). The isolated real-nginx integration passed for
both templates, including unlimited landing pages/pagination, filtered-request
throttling, IPv4/IPv6 Google exemption and rejected User-Agent spoofing. Chromium
passed; WebKit passed on retry after one transient admin-fetch/navigation error.
Linux, Windows and complete browser CI then passed on the deployed commit.

Public HTML checks confirmed HTTP 200, server-rendered article links, correct
canonical and absence of noindex on home, all four topics and ordinary pagination.
Filtered results retain noindex,follow. Robots.txt is unchanged and the sitemap
contains home and all topics. All three WebP asset hashes match the Git archive.
Twenty paced HTTPS probes returned 200; repeated TTFB medians were 0.440 s for
home and 0.153–0.210 s for topics. These are a short live sample, not a guarantee.

Fresh mobile PageSpeed runs at 12:54–12:55 Europe/Zurich:

| Page / report | Performance | LCP | TBT | Speed Index |
|---|---:|---:|---:|---:|
| [Home](https://pagespeed.web.dev/analysis/https-neuroreadout-com/nwy6ydd3ua0t8y5i0dogja?form_factor=mobile) | 99 | 1.2 s | 90 ms | 2.4 s |
| [Glioma](https://pagespeed.web.dev/analysis/https-neuroreadout-com-topics-glioma/y7q6bftlqr7enyyyygwwtm?form_factor=mobile) | 100 | 1.2 s | 50 ms | 1.2 s |
| [Neurodegenerative](https://pagespeed.web.dev/analysis/https-neuroreadout-com-topics-neurodegenerative/4anfe6b444vplfq9zzjn6g?form_factor=mobile) | 100 | 1.2 s | 30 ms | 1.2 s |
| [Neuroimaging](https://pagespeed.web.dev/analysis/https-neuroreadout-com-topics-neuroimaging/shshrr3n22qgvqx28ksuop?form_factor=mobile) | 97 | 1.4 s | 60 ms | 4.4 s |
| [Epilepsy](https://pagespeed.web.dev/analysis/https-neuroreadout-com-topics-epilepsy/3ekcl09sym0who1vqqlbci?form_factor=mobile) | 100 | 1.2 s | 40 ms | 1.2 s |

Accessibility, Best Practices and SEO were 100 on all five. The 560 KiB image
delivery warning disappeared. These are individual lab runs; CrUX has no data.

From 11:53:22 through 11:56:33 UTC, verified common Google crawlers received
107 HTTP 200s and seven 301s. Googlebot specifically received 19 HTTP 200s from
five verified IPs, including search URLs; no Google 429/503 responses occurred.
No server 5xx responses occurred in that interval. Twelve 429 responses remained
for other clients' filtered requests. This checks crawl access, not Search Console
index inclusion or a long-term availability guarantee.

Archive hashes, pre-release SQLite snapshot, old vhost and deployment/smoke/log
evidence are under `/root/neuroreadout-deploy-20261207-crawl-logo/`. The prior
release `/opt/neuroreadout/releases/20261207-performance-9d979ef` is retained.
For rollback, disable the new crawler timer, restore that release symlink and
the saved vhost, validate/reload nginx and restart only the web service. No
database migration or restore is needed. The unused geo include may remain.

## Google crawler exemptions and header assets

The follow-up crawler policy leaves home, topic landing pages and normal
pagination outside the catalogue limiter. Only search/filter/nondefault-sort
requests share the 30/minute allowance. Google's verified common-crawler IP
ranges are exempt even for filtered results; login limits still apply to all.
The header loads 2–10 KiB lossless WebP variants instead of the 560 KiB PNG.
See [Catalogue performance](PERFORMANCE.md) for exact parameter boundaries.

Before installing either current nginx template on a new host, generate its
required include from Google's official HTTPS feed:

```bash
python3 -B /opt/neuroreadout/current/deploy/mainserver/update_google_crawlers.py --bootstrap
```

Bootstrap refuses to overwrite an existing different list. Thereafter, refresh
with the same command without `--bootstrap`; it validates nginx and reloads only
when CIDRs change. Install the bundled `neuroreadout-google-crawlers.service` and
`.timer` in `/etc/systemd/system/`, run `systemctl daemon-reload`, and enable the
timer with `systemctl enable --now neuroreadout-google-crawlers.timer`. It runs
daily at 03:15 UTC with up to 15 minutes jitter. Inspect failures with
`journalctl -u neuroreadout-google-crawlers.service` and verify timer scheduling
with `systemctl list-timers neuroreadout-google-crawlers.timer`.

The generated include is `/etc/nginx/snippets/neuroreadout-google-crawlers.geo`.
Failed refreshes retain the last good CIDRs; operators must investigate failures
so newly added Google IPs do not lose the exemption. Direct client IPs are trusted
here; introducing a CDN requires explicitly configured trusted proxy ranges.
Neither `X-Forwarded-For` nor a `Googlebot` User-Agent grants an exemption.

## 7 December 2026 — catalogue performance release

Release at that rollout: `/opt/neuroreadout/releases/20261207-performance-9d979ef`,
application commit `9d979ef493804de4fd243cb59ffb091f08b844e3`.
Activated at 11:19 UTC (12:19 Europe/Zurich). Schema remains **12**.
Only the web service was restarted; nginx was validated and gracefully reloaded.
The worker retained its PID/start time, and other application services were unchanged.

The release removes nested web database checkouts, caches bounded ordered IDs
and shared counters with transactional revision invalidation, and hydrates only
the selected page. The nginx vhost limits catalogue requests per IP to 30/minute
with a burst of 10. See [Catalogue performance](PERFORMANCE.md) for boundaries.

Public HTTPS time to first byte, measured from the same client immediately before
and after switching (seconds):

| Page | Before | First after switch | Median of 3 repeats |
|---|---:|---:|---:|
| Home | 4.377 | 1.271 | 0.177 |
| Glioma | 4.082 | 1.411 | 0.165 |
| Neurodegenerative | 5.476 | 1.558 | 0.188 |
| Neuroimaging | 5.240 | 1.382 | 0.210 |
| Epilepsy | 6.231 | 1.320 | 0.168 |

All 20 after-release probes returned HTTP 200. Probes were sequential and paced
at least 2.1 seconds apart. First-after-switch is not a guaranteed cold-cache
measurement because ordinary production traffic continues. These are HTTP
server-response measurements, not mobile Lighthouse scores. Search, article,
categories, RSS, topic CSS, About and unauthenticated admin protection passed.

During the first two minutes after activation, nginx recorded 142 HTTP 200s,
12 deliberate HTTP 429s on catalogue/RSS routes and one redirect. There were no
500/502/503/504 responses and no application/pool errors in that observation
window. The web process had no restarts and used about 119 MiB. The short window
confirms initial recovery, not a long-term traffic or availability guarantee.

GitHub Actions passed Linux/Windows tests and Chromium/WebKit browser acceptance
for the application commit before activation. All 288 archive files matched
their manifest. The consistent pre-release SQLite snapshot and prior nginx
vhost are protected under `/root/neuroreadout-deploy-20261207-performance/`.
The previous release `/opt/neuroreadout/releases/20261206-navigation` is retained.
Rollback requires restoring that release symlink and saved vhost, testing/reloading
nginx and restarting only the web service; no schema rollback is necessary.

## Earlier release history

Updated 6 December 2026: release `/opt/neuroreadout/releases/20261206-navigation`,
schema **12**. Status separates pending first summaries for new source arrivals,
pending archive first summaries and updates to existing content. These disjoint
counts add up to the former Pending total; each card opens its filtered records.
The production request allowance is now **500 per UTC day**, with **500**
candidates per tick and the application maximum concurrency of **32**. The existing-summary
allowance is **50** within the total. No budget counter was reset. The prior
release remains at `/opt/neuroreadout/releases/20261204-pending`. Status reads one
SQLite snapshot so totals and pending groups remain consistent while generation
and collection continue writing in parallel.

The 6 December interface release keeps the primary reading navigation visible
in a sticky header on all screen sizes. Desktop has Topics/About dropdowns and
a topic sidebar; mobile keeps topics and information pages in its menu. The
home page uses a factual catalogue heading, compact arrival counts and a
collapsible search/filter panel. Back to top respects reduced motion and hides
behind dialogs or notices. The previous release is
`/opt/neuroreadout/releases/20261205-ci-fix`.

Only the web service needs a restart. No database migration, source cursor,
budget, worker concurrency or scheduling change is part of this release.
Local validation: 605 Python tests passed (5 skipped), the complete Chromium
and WebKit acceptance flows passed, and feed pagination passed all 11 scenarios.
Follow-up checks covered both themes and the 1039/1040 px navigation breakpoint.

The earlier Analytics update stores the GA4 Measurement ID and enabled
state. New installations start off with no ID. Once enabled, the tag and analytics
cookies load automatically. “We use cookies and analytics.” / “Got it” is an
informational notice; Cookie settings retains a visitor opt-out. See
[Analytics setup](ANALYTICS.md). This frontend update leaves schema and saved
settings unchanged and restarts only the web service. Its predecessor is retained
at `/opt/neuroreadout/releases/20261204-analytics`. The prior schema-11 snapshot is protected at
`/root/neuroreadout-deploy-20261204/pre-schema12.db` for rollback.

The default-tracking change passed 60 JavaScript tests, 12 Analytics API tests
and eight isolated Chrome scenarios at 390/1440 px. A real Google tag probe
confirmed one page view before any notice click, 180-day cookies, no duplicate
view on acknowledgement and working opt-out.

Deployed on 3 December 2026. Application revision:
`4964fd5977d479fda1de3b3a658ef73bf29715bf`, plus the PubMed Bookshelf handling fix
and deployment files in `deploy/mainserver/`. Each shipped file is hashed in the
release's `release-manifest.json`. The application runtime is Python 3.12.3.

## Placement and isolation

| Resource | Value |
|---|---|
| Server | MainServer / `UkraineDirektServer`, `91.98.167.23` |
| Canonical origin | `https://neuroreadout.com` |
| Service user | `neuroreadout` (system account, no login shell) |
| Release | `/opt/neuroreadout/releases/20261212-pending-linked-8b8f904` |
| Active release | `/opt/neuroreadout/current` |
| Python environment | `/opt/neuroreadout/venv` |
| Private configuration | `/etc/neuroreadout/app.env`, root:neuroreadout 0640 |
| Database | `/var/lib/neuroreadout/articles.db` |
| Sitemaps / uploaded media | `/var/lib/neuroreadout/sitemaps`, `/var/lib/neuroreadout/page-media` |
| HTTP upstream | `127.0.0.1:3300`, one Uvicorn process |
| nginx vhost | `/etc/nginx/sites-available/neuroreadout` |
| nginx proxy snippet | `/etc/nginx/snippets/neuroreadout-proxy.conf` |
| Logs | systemd journal; `/var/log/nginx/neuroreadout.{access,error}.log` |
| Backups | `/var/backups/neuroreadout`, root-only |

No global Python/Node/PostgreSQL, firewall, neighbor credentials, database or vhost
was changed. nginx was tested and gracefully reloaded. Existing service PIDs,
start times and restart counters were compared before/after and matched.

The initial release remains at `/opt/neuroreadout/releases/20261203-4964fd5`.
The second release fixes an existing PubMed collection stall: Bookshelf records
returned alongside articles are explicitly counted as unsupported. Missing or
ambiguous article identifiers still fail completeness validation; no cursor was
manually reset or advanced. Run diagnostics show skipped books separately.

## Services and schedules

`neuroreadout-web.service` and `neuroreadout-worker.service` start at boot.
`neuroreadout-publish.timer` runs one bounded publishing tick every 15 minutes.
The saved production limits are 500 requests per UTC day, at most
50 for existing summaries, 500 candidates per tick, concurrency 32. These are
request limits, not monetary limits. Do not run a second local scheduler against
an independent copy of the same catalogue.

The former 25-candidate batch capped scheduled throughput at 2,400 candidates
per day. The intermediate 125-candidate batch finished in about seven minutes,
so raising thread count alone would only increase idle time before the next
15-minute tick. The current 500-candidate batch lets 32 threads use the existing
daily allowance sooner, including when textless records consume candidate slots
without a model request. Actual throughput still depends on source/provider
latency and failures. First summaries for daily arrivals keep their priority
over archive first summaries; existing-content updates follow both.

The 4 December afternoon review found 5,052 records imported and 2,658 summaries
generated over 28 completed cycles (10:46–17:37 UTC). Archive ingestion was faster
than processing; the provider reported no run-level failures. The request limit
is a ceiling, not guaranteed daily output. Under the earlier 10,000-request
allowance, 38,000 waiting first summaries would conditionally require about four
daily allowances at 10,000 successful summaries/day, before
accounting for continued imports. Source search matches remaining in pinned lists
include known records and overlaps, so they are not an exact future backlog.

This tuning changes saved `automation_config` only; the code release is unchanged.
The pre/post settings are recorded under `/root/neuroreadout-tuning-20261204-32/`.
No request counter, source cursor, timer interval or neighboring service changed.

The first 32-thread/500-candidate cycle, number 130, ran 17:52:16–17:56:20 UTC:
410 summaries saved, 89 `NoUsableSource` failures and one `InvalidSummaryError`.
It reserved 411 model requests; no provider throttling or timeout was observed.
Collection added 120 records, while total Pending fell from 38,007 to 37,658.
Peak memory was 741 MiB within the 1 GiB service limit, with no OOM or restart;
the public health endpoint and neighboring services remained available. Its
`partial` result reflects the individual article failures, not a capacity stop.

The later daily-allowance increase to **20,000** preserves the 32 threads,
500-candidate batch and existing-summary allowance of 10. Already reserved
requests remain counted. No service restart is needed: the saved limit is checked
atomically before each model request. Pre/post settings for this allowance change
are recorded under `/root/neuroreadout-tuning-20261204-20000/`. The cycle above
was measured with the earlier allowance; it is not a 20,000-per-day benchmark or
a completion-date guarantee.

On 5 December the owner raised the daily allowance to **40,000** after the
20,000-request budget had been exhausted. The spent 20,000 remained counted,
leaving another 20,000 available that day. Concurrency 32, batch size 500 and
the existing-summary allowance of 10 were preserved; a normal bounded tick
was started to resume generation. Pre/post settings are recorded under
`/root/neuroreadout-tuning-20261205-40000/`. This is a saved-settings change;
the deployed code release and timer interval are unchanged.

Later on 5 December, after the main archive was processed, the owner returned
the daily allowance to **500**. Concurrency 32, batch size 500 and the existing-
summary allowance of 10 remain unchanged. The check found no eligible pending
first summaries: the single Archive entry was an arXiv version covered by its
ready PubMed counterpart. There were 119 existing-content updates and 190
retryable first-summary failures, all without an abstract. These were not
discarded or marked successful. Already spent requests were retained, so the
500-request allowance becomes available with the next UTC-day reset. Audit:
`/root/neuroreadout-tuning-20261205-500/`.

The owner subsequently raised the existing-summary allowance from **10 to 50**
per UTC day, within the unchanged overall allowance of 500. Concurrency 32,
batch size 500 and spent counters were preserved. The total daily budget must
also have room for updates; this does not add 50 requests on top of 500. Audit:
`/root/neuroreadout-tuning-20261205-updates50/`.

`neuroreadout-backup.timer` runs daily at **04:45 UTC**, with up to two minutes
of random delay. The script briefly pauses only NeuroReadout's writers for a
consistent database/media capture, then resumes previously active services.
Verification and checksums run after the application resumes. During capture,
the site can briefly return 502; this avoids inconsistent page/media backups.

Rotation keeps the **latest 14 successful complete sets**. Old complete sets
are removed only after a new snapshot passes integrity verification. Failed
snapshots remove their own partial set; recognized abandoned partial sets older
than 48 hours are cleaned under the backup lock. Other directories are ignored.
Backups are stored on this server; no off-host copy is configured.

## DNS and HTTPS

Both public A records now point to MainServer (checked through 1.1.1.1 and
8.8.8.8), with no AAAA records. Public HTTPS and administrator authentication
have been verified from the user's computer using Windows certificate trust.

| Type | Name | Value |
|---|---|---|
| A | `@` | `91.98.167.23` |
| A | `www` | `91.98.167.23` |

The activation below has already completed; it is retained for recovery:

```bash
bash /opt/neuroreadout/current/deploy/mainserver/activate-tls.sh
```

The script requires both public resolvers to return the expected A records and
no AAAA records. It obtains a dedicated Let's Encrypt certificate through the
existing HTTP server, replaces only NeuroReadout's vhost, tests nginx, reloads it,
and installs a certificate-specific renewal hook. It enables HTTP→HTTPS and
www→apex redirects. It never restarts nginx or changes the default host.

The certificate expires on **3 March 2027**. The existing `certbot.timer` handles
renewal; its dedicated deploy hook tests and reloads nginx. A renewal simulation
for this certificate passed. For a manual drill without Certbot's random delay:

```bash
certbot renew --cert-name neuroreadout --dry-run --no-random-sleep-on-renew
```

HTTPS `/health`, homepage, administrator login/session/logout, Secure/HttpOnly
cookie and www redirect passed. The public HTTP host redirects to HTTPS.

## Routine operations

```bash
systemctl status neuroreadout-web neuroreadout-worker
systemctl list-timers 'neuroreadout-*'
journalctl -u neuroreadout-publish.service -n 30 --no-pager
systemctl start neuroreadout-backup.service
cd /opt/neuroreadout/current
runuser -u neuroreadout -- /opt/neuroreadout/venv/bin/python tools/check_status.py --automatic
```

Back up before replacing a release. Stop this project's timer, publishing
service, archive worker and web service before schema migration. Deploy source
and bundled static files together; preserve private configuration and data.
Run `init_db.py` without `--seed` or `--admin`, rebuild sitemaps, then start only
these services. Do not reset the existing admin password during a normal deploy.

For a restore drill, use `tools/backup_db.py` to copy a completed backup into a
new isolated location; validate its manifest checksums, `PRAGMA integrity_check`,
counts and media. For a real restore, stop all project writers first, preserve
the current database and WAL sidecars, restore both database and matching media,
set service ownership, rebuild sitemaps, and validate before enabling publishing.

To remove this first deployment from routing, disable this project's timers and
services, unlink only `/etc/nginx/sites-enabled/neuroreadout`, run `nginx -t`,
then reload nginx. Retain its database and backups. Do not restore the complete
saved nginx tree over later changes made by other projects.

## Deployment evidence

- 570 Python tests passed, five optional TCP stress tests skipped; 34 JavaScript
  tests passed; local and server dependency checks passed.
- SQLite snapshot SHA-256 and table counts matched on transfer: 53,106 articles,
  four topics, one administrator, five published pages and 21 historical jobs.
- Public catalogue matched the local database: 33,593 articles before collection.
- Pages, search, article, citation, RSS, robots, all sitemap chunks and static
  resources returned 200 through nginx. Private admin endpoint returned 401;
  oversized request returned 413.
- Existing administrator login/session/logout and Secure/HttpOnly cookie verified
  first over encrypted SSH/loopback, then through the public HTTPS domain.
- The configured model passed a synthetic request; a bounded real publishing
  check generated one new summary. Records without usable source text retain
  `NoUsableSource` diagnostics and stop retrying after three attempts.
- First backup restored to a separate database: full integrity check, counts
  and file checksums passed. No uploaded media existed at deployment.
- OstKompass, Shprohli and Market Radar returned 200 after deployment; Shprohli
  readiness/workers checks passed. Neighbor nginx checksums and all eleven
  recorded application/database service identities remained unchanged.
- Protected first-deploy evidence is under `/root/neuroreadout-deploy-20261203/`.
  This is a fixed migration archive, separate from daily rotating backups.

The authoritative shared server inventory is in the local DevOps directory.
