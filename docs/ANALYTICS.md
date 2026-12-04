# Google Analytics

Admin → Analytics connects a GA4 web data stream. Paste its Measurement ID
(`G-…`), select Enable Google Analytics and save. A Google password, API key,
Tag Manager container or pasted JavaScript is not needed. Settings are disabled
by default and stored in SQLite, so they survive restarts and backups. Stale
admin tabs cannot overwrite newer settings; reload explicitly after a conflict.

Find the ID in Google Analytics → Admin → Data streams → Web. For page-view-only
tracking, turn off **Enhanced measurement** in that stream. If it remains enabled,
Google can collect additional events (including site-search queries) independently
of the site's explicit page views.

When configured and enabled, Google Analytics starts automatically on public
pages, with analytics cookies enabled. The compact notice reads “We use cookies
and analytics.” with a “Got it” button. This is an informational acknowledgement;
closing it does not start, stop or send another page view. The footer's Cookie
settings control offers Disable analytics. A saved opt-out prevents the tag from
loading. Acknowledgement and opt-out are remembered for at most 180 days for this
measurement ID; after expiry the notice and default tracking return.
Administration and browser-private Library, Saved searches and Compare pages
never load the tag. Advertising consent stays denied and ad signals are disabled.
Explicit page views omit query strings/fragments and use a neutral title/referrer.
Global and per-tag `send_page_view:false` prevent an automatic initial page view
from duplicating the explicit one, including newer Google-tag container behavior.

To check the connection, open a public page and inspect GA4 Realtime. No click on
Got it is needed. An ad blocker or a saved opt-out can prevent events. Saving an ID
confirms configuration, not receipt of an event by Google.

The privacy page adds an analytics section while tracking is enabled. User-edited
CMS page content is preserved. Disabling analytics removes its bootstrap and
external CSP sources from newly served pages. Existing open pages should reload.

Schema 12 adds only the `analytics_settings` table. Deploy source/static files
together, back up database/media, stop this project's writers, run `init_db.py`,
then restart. Do not use `--admin` or `--seed`. A rollback to schema-11 code needs
the matching pre-upgrade database snapshot; preserve post-upgrade data first.

Official references: [GA4 web setup](https://developers.google.com/analytics/devguides/collection/ga4/),
[page views](https://developers.google.com/analytics/devguides/collection/ga4/views),
[consent implementation](https://developers.google.com/tag-platform/security/guides/consent),
[Content Security Policy](https://developers.google.com/tag-platform/security/guides/csp).
