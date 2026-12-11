# Page management and arrival counts

Schema **10** adds editable information pages to Admin → Pages. The application remains FastAPI/Jinja with local JavaScript. The editor uses a bundled Tiptap/ProseMirror build; page editing does not call a model or an external editor service.

## Page lifecycle

Create a page with its title, URL slug and content. New pages are drafts and return 404 to public visitors. **Save draft** stores editorial changes without changing the published page, its URL, metadata or navigation. **Preview** renders the current draft through the same safe renderer as the public page; it requires an administrator session.

**Publish** copies the saved draft to a separate publication snapshot. A published page can have further unpublished edits. **Unpublish** removes its public route and navigation entry while retaining the editable draft and history. **Trash** removes it from the normal admin list and public site. **Restore** returns a trashed page as a draft; it does not republish it.

History records creation, saves and page actions. Restoring a history entry replaces the current draft only. Review it and publish explicitly to change the site. Every mutation checks the page revision; a stale editor receives a conflict rather than overwriting a newer save.

The schema migration imports About, Sources and summaries, Contact, Privacy and Terms of use as published pages, preserving their approved copy and existing paths. Subsequent migrations or application starts do not overwrite editorial changes.

## URLs, metadata and navigation

Page fields are:

| Field | Meaning |
| --- | --- |
| Title | Page heading and browser/search title, followed by the site name |
| URL slug | Lowercase letters, digits and single separating hyphens; public path `/{slug}/` |
| Description | Meta and social description, up to 320 characters |
| Content | Validated rich-document JSON |
| Navigation label | Link text; an empty label uses the page title |
| Navigation order | Integer from -1000 to 1000; smaller values appear first |
| Show in footer | Include the published page in information navigation and footer links |

Application routes and another page's current, draft or previous URLs are reserved. Publishing a changed slug creates a 301 redirect from the old published path. Draft saves do not create redirects or move the live page. Old paths remain reserved; after unpublishing or trashing the page they return 404 until that page is published again.

Only published snapshots provide public navigation and SEO metadata. A page can be published without appearing in navigation. `/sitemap-pages.xml` includes published indexable pages and their publication timestamps, independently of the footer setting. This sitemap is dynamic; the article sitemap index references it, so page publication changes do not require rebuilding article chunks.

The two PayPal return URLs, `/support-thank-you/` and `/support-cancelled/`, are
ordinary editable CMS pages with a server-enforced utility-page policy: they
render `noindex,follow` and never appear in information navigation or the page
sitemap, even if an editor enables the footer toggle. `/support/` remains
indexable and can appear in navigation. Visiting a return URL is not payment
confirmation; the site does not receive or verify a transaction through it.

## Publishing the approved support copy

The one-time content rollout is explicit and never runs at application startup:

```bash
python tools/publish_support_pages.py --dry-run
python tools/publish_support_pages.py --apply
```

Back up the database and page-media before applying. `--database PATH` selects a
disposable database for acceptance checks. The command preserves the existing
About project description, author portrait and author links, replaces the author
biography, adds the Privacy contribution section, and creates/publishes Support
and both return pages. Each save and publication uses the normal CMS revision
checks and history. Preflight refuses existing drafts, unpublished changes,
trashed target pages and conflicting URLs. If another editor changes a target
during rollout, revision checks stop further publication rather than overwrite
their work; review CMS history before retrying a partially completed rollout.
Repeated execution against unchanged approved content performs no writes.

All CMS links to `paypal.com` and its subdomains render with `nofollow` in addition
to existing safe link relationships. Internal links remain followable. Support's
exact approved donation URL receives the existing button styling through the
server renderer, as does the Back to research link on the thank-you page; drafts
and previews use the same rendering rules. The article buttons are ordinary
HTTPS links and require no payment SDK or payment backend.

## Rich text and images

The editor supports paragraphs, H2/H3 headings, bold, italic, underline, strike, inline code, lists, block quotes, links, separators, code blocks, tables and uploaded images. Undo/redo operates within the current editing session; saved history provides recovery across sessions.

The server validates every document, including previews. It rejects arbitrary HTML, unsupported nodes/attributes, unsafe links, invalid tables and excessive structure. Documents are limited to 100 KiB of serialized JSON, 3,000 nodes, nesting depth 16 and 80,000 text characters. Links may use HTTP, HTTPS, `mailto:` or root-relative site paths. The server escapes text and attributes when producing HTML; client rendering is not the security boundary.

Images must be uploaded through the authenticated page API. Accepted inputs are single-frame PNG, JPEG and WebP, up to 5 MiB, 20 megapixels and 10,000 pixels per side. Images are decoded, orientation is applied, metadata is removed and pixel data is re-encoded; output above 10 MiB is rejected. SVG and arbitrary external image URLs are not accepted. Use alt text to describe meaningful images.

The Image dialog also offers an optional display width and **Block / Text alongside** layout. Text alongside wraps the following paragraphs beside the image; the next H2, divider or table begins below it. On narrow screens the image appears above the text at 96px. Image size and layout remain editable after saving; no page-specific markup is needed for a compact author portrait.

Files live in `page-media/` beside the configured database and use generated names. Draft-only images are available to authenticated administrators. An image becomes publicly readable while referenced by a published page. Unpublishing or trashing removes that public access unless another published page still references it. Page actions do not delete image files; retain them for history restoration.

## Build and deployment

The production bundle is committed under `static/`; Node.js and `node_modules/` are not needed to run the Python application. Rebuild the editor from its pinned dependencies when changing frontend source:

```bash
cd frontend
npm ci
npm run build
```

Deploy the bundle, styles, templates and backend together. Keep the existing session, CSRF and CSP checks. Allow the image route's 5 MiB body limit at the reverse proxy while retaining the default 128 KiB limit for other mutations. Route media through the application to preserve draft access control. See [Operations](OPERATIONS.md) for upgrade, backup and restore steps.

Back up **both** the SQLite database and the adjacent `page-media/` directory. Database backups include drafts, published versions, history and aliases; they do not contain the image bytes.

## Homepage arrival counts

The homepage displays additions for **Today**, **Last 7 days** and **Last 30 days**. These are UTC calendar periods including today: midnight today, midnight six days ago, and midnight 29 days ago through the current time.

Counts use first local discovery time (`discovered_at`). Legacy records without that timestamp use their stored `date_added`; the fallback has day precision. Publication dates, source indexing dates, repeated collection and summary regeneration do not reset an article's addition time. Future discovery timestamps are excluded.

The same visibility and DOI-representative rules as the research feed apply. Counts cover the whole visible catalogue and do not change with search filters. They can change when a record becomes visible or is hidden; they are not a raw collection-job counter. Topic pages do not repeat the global arrival summary. `GET /api/articles/count-today` uses the same UTC semantics for its `count` response.

See [API reference](API.md#page-management) for the page-management endpoints.
