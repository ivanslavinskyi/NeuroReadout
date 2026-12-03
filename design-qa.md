# NeuroReadout implementation review

Date: 2026-11-30

final result: passed

No actionable P0/P1/P2 findings remain in the reviewed implementation. This is the approved Forest & Paper design integrated into the existing FastAPI/Jinja application, including its actual data, forms and administrative workflows.

## Source, environment and evidence

- Source visual truth: local approved atlas, `design/atlas`, `http://localhost:4174/#/feed`.
- Implementation: `http://localhost:8010/`, real application with isolated synthetic SQLite data from `design/preview_site.py`. No production database or external generation service is used by the preview.
- Desktop pair: `design/implementation/reference-feed.png` and `design/implementation/final-feed.png`, both 1242 × 900 pixels, 1242 × 900 CSS viewport, device scale factor 1. The atlas capture removes its surrounding canvas controls and starts at the website header; no rescaling.
- Mobile pair: `design/implementation/reference-mobile-feed.png` and `design/implementation/final-mobile-feed.png`, both 390 × 900 pixels/CSS pixels, device scale factor 1. Atlas mobile canvas cropped at the website header, without its surrounding editor controls.
- Source and implementation pairs were opened together for visual comparison. State: light theme, research feed, no query, eight seeded papers, expanded topics and collapsed advanced filters. Counts in browser-local reading/comparison lists differ; these are state differences, not layout defects.
- Additional rendered evidence: `final-article.png`, `final-library.png`, `final-dark-library.png`, `final-searches.png`, `final-compare.png`, `final-about.png`, `final-contact.png`, `final-404.png`, `final-admin-articles.png`, `final-admin-topics.png`, `final-admin-status.png`, `final-admin-updates.png`, `final-editor.png`, `final-dark-feed.png`, `final-dark-status.png`, `final-mobile-library.png`, `final-mobile-adminstatus.png`, in `design/implementation/`.
- Header, logo, filters and card typography were inspected in the normalized full-resolution pairs; they are readable at this scale, so additional enlarged crops were not necessary. Library icons were also inspected in light/dark captures and checked through computed styles.
- Local screenshots and fixture scripts remain under the ignored `design/` directory. The implementation and licensed static assets do not depend on that directory.

## Findings and iteration history

| Severity | Earlier finding and impact | Correction and post-fix evidence |
| --- | --- | --- |
| P2, resolved | Editor textareas inherited bold label styling; long study fields were cramped in two columns. | Normal-weight textareas and single-column content fields. `final-editor.png`; editor form and keyboard checks pass. |
| P2, resolved | Advanced filters added an unnecessary standalone desktop row and pushed results down. | Three basic filters and the disclosure share one row; expanded fields occupy the full row. `final-feed.png`. |
| P2, resolved | Topic chips used strong solid fills instead of the atlas's quiet tinted labels. | Theme-aware tinted surfaces preserve each stored topic color; fallback keeps readable contrast. Feed and article captures. |
| P2, resolved | Article administration used list rows rather than the designed table hierarchy. | Semantic table with title, topic, status, date and edit action. `final-admin-articles.png`; narrow screens scroll inside the table. |
| P1, resolved | Admin hash navigation did not reliably activate the corresponding section. | Hash handler and four real sections, including Archive updates. Browser navigation and bulk-update flows pass. |
| P2, resolved | Collection icons disappeared against light or dark backgrounds because of generic button inversion. | Collection controls use text-button styling; computed filters and both library captures verify visible icons. |
| P2, resolved | Saved notes were only visible after opening the organization editor. | Notes and collection labels are visible on the card and update immediately after saving. `final-library.png`, `final-dark-library.png`. |
| P2, resolved | Mobile Order and advanced filters occupied separate full-width rows; toolbar labels wrapped. | Two-column basic filter grid and labeled icon controls for display/export. Revised `final-mobile-feed.png` compared again with `reference-mobile-feed.png`; controls checked at six widths. |

## Required fidelity surfaces

1. **Fonts and typography:** Local Manrope, regular Neuro and bold Readout, consistent heading hierarchy, readable field text and restrained metadata. Brand, heading weights, line spacing and card wrapping checked against the atlas. Inputs use 16px text on mobile to avoid browser focus zoom; production controls therefore have somewhat greater height than the prototype. Long comparison titles use a three-line clamp with full title/link available.
2. **Spacing and layout rhythm:** Desktop sidebar/content grid, aligned search controls, one-column research cards, shared page headings and restrained bordered surfaces follow the atlas. Mobile becomes one column with wrapped navigation and two-column filters. Tables scroll within their containers. No document overflow at the tested widths.
3. **Colors and tokens:** Light background `#F7F5EF`, surfaces `#FFFFFF`, text `#25362F`, muted `#5D6B61`, primary `#356451`, copper `#BD7357`. Dark background `#18231E`, surfaces `#23352B`, text `#EEF2E9`, muted `#B3C2B5`, primary `#A7CEB4`. Checked selected controls, topic labels, form states, collection icons and both themes. Existing warning/error semantics remain distinct.
4. **Image quality and asset fidelity:** Approved transparent brain mark reused directly, with copper terminal preserved. No substitute drawing. Local Phosphor icons retain one consistent stroke family. Logo remains sharp at displayed header sizes; light/dark integration inspected. Social preview uses the real mark and matching locally embedded typography. Asset licenses and provenance are recorded in `static/ASSETS.md`.
5. **Copy and content:** Approved editorial headings and navigation are integrated into actual pages. Scientific summaries, original-source links, limitations, dates, versions and legal content remain dynamic or retain their existing meaning. Preview papers are explicitly illustrative. No atlas navigation, design instructions or implementation notes appear as product UI.

## Accepted production differences

- The theme switch is in the actual site header; the atlas placed it in surrounding preview controls.
- Collapsible mobile topics, larger mobile inputs, complete source metadata and export controls add vertical space relative to the compact atlas. These preserve actual functionality and touch usability; the first result remains visible in the reviewed 390 × 900 view after the density fixes.
- Existing topic colors remain editable instead of forcing every topic to the atlas's sample colors.
- Administrative status includes all five existing metrics and complete diagnostics. Detailed coverage is collapsible; operational data is not removed to imitate placeholder content.
- Actual backend wording, date precision, saved counts and legal text take precedence over illustrative atlas records.

## Functional and responsive validation

- Existing Python suite: **297 passed**. Two new design-shell tests: **2 passed**. Total unique passing tests: **299**. Targeted feed/shell checks were repeated after final template changes.
- Existing comprehensive Chromium acceptance runner passed: save/read/RIS, login/logout, article editing and validation, dirty guards, rollback/conflicts, visibility, topic edits, bulk update controls, saved searches/RSS, comparison, library backup/import, storage migration, collections/notes, compact feed, removable filters, and reading without JavaScript. `test-results/review/results.json` records no page errors.
- Responsive acceptance widths: 320, 375, 390, 768 and 1440px.
- Additional visual sweep: 16 routes at 320, 390, 768 and 1240px, **64 route-width checks**, no document overflow, page errors or observed CSP violations. Evidence: `design/implementation/visual-checks.json`.
- Final filter/display/export checks: 320, 375, 390, 500, 768 and 1242px. Expanded filters and export links remain visible; cards/compact switching works; no document overflow or JavaScript errors.
- Editor tab arrow/Home/End keyboard behavior and focusing invalid fields in hidden panes checked. Native dialogs retain browser focus behavior; reduced-motion styling and accessible names retained.
- `git diff --check` and JavaScript syntax checks passed.

## Remaining test boundaries and follow-up polish

- This run used Chromium/Chrome; WebKit and Firefox were not rerun. It is not a full assistive-technology audit.
- Remote harvesting and model generation were stubbed for isolated browser verification; their production services were not invoked.
- P3: an approved vector master of the existing logo could later complement the supplied high-resolution PNG for print use. The current web assets are suitable for their displayed sizes.

## Implementation checklist

- [x] Shared brand, fonts, tokens, navigation and footer.
- [x] Public catalogue, topics, article, library, searches, comparison and information pages.
- [x] Admin authentication, articles/editor, topics, status and archive updates.
- [x] Dialogs, empty/error states, light/dark themes and responsive layouts.
- [x] Existing behavior and real API integration retained and regression checked.
- [x] Local assets, licenses, implementation notes and visual evidence recorded.
