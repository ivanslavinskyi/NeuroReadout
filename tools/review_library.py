"""Offline acceptance of personal-library flows with an isolated catalogue/profile.

Run from the app directory: python tools/review_library.py
Uses installed headless Chrome by default (BROWSER_CHANNEL=chromium for a bundled
binary). No real browser profile, production database, workers or model calls.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "test-results" / "library"


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    # Bind before application import and keep the socket: no free-port race and
    # no possible connection to an unrelated local service.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    os.environ.update(
        DATABASE_PATH=str(OUTPUT / f"fixture-{run_id}.db"),
        SITE_URL=base,
        SITEMAP_DIR=str(OUTPUT / f"sitemaps-{run_id}"),
        OPENAI_API_KEY="",
        ADMIN_PASSWORD="",
    )
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from config import Settings
    from content import ArticleContent, CONTENT_VERSION
    from database import Database, Article, Category
    from main import create_app

    store = Database(Path(os.environ["DATABASE_PATH"]))
    store.migrate()
    titles = [
        "Imaging and memory in adults",
        "Sleep timing and brain connectivity",
        "Exercise and attention during follow-up",
    ]
    ids = []
    with store.session() as db:
        topic = Category(name="imaging", display_name="Brain imaging", search_queries="imaging")
        db.add(topic)
        db.flush()
        for index, title in enumerate(titles, 1):
            summary = f"Synthetic study {index} followed 40 adults and found an association. The design does not establish causality."
            content = ArticleContent.model_validate(dict(
                topic_status="matched", primary_topic="imaging", topic_ids=["imaging"],
                topic_reason="Brain imaging is central to this synthetic fixture.",
                title=title, summary=summary, seo_title=title,
                seo_description="Synthetic local acceptance-test study of brain imaging.",
                keywords=["brain imaging", "cognition"], study_type="Observational study",
                population="Adults", sample_size="40 adults", limitations="Synthetic test data.",
            )).model_dump()
            row = Article(
                title=title, abstract=summary, summary=summary,
                ai_content=json.dumps(content), content_version=CONTENT_VERSION,
                ai_status="ready", source="PubMed", source_id=f"library-fixture-{index}",
                url=f"https://example.org/paper-{index}", doi=f"10.1234/fixture{index}",
                slug=f"library-fixture-{index}", category_id=topic.id,
                publication_date=date(2026, 11, index), date_precision="day",
                authors="Synthetic Study Team", journal="Fixture Research",
                source_record=json.dumps({"source_text_type": "abstract", "abstract": summary}),
            )
            db.add(row)
            db.flush()
            ids.append(str(row.id))
        db.commit()

    server = uvicorn.Server(uvicorn.Config(create_app(Settings.from_env(), store), log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started, "Disposable fixture server did not start"
    results, errors = [], []
    screens = []
    page = None

    def passed(name):
        results.append(name)
        print(f"PASS {name}", flush=True)

    @contextmanager
    def browser_session():
        # Capture the failing state before Playwright tears down its connection.
        with sync_playwright() as playwright:
            try:
                yield playwright
            except Exception:
                if page is not None:
                    try:
                        failure = OUTPUT / "failure.png"
                        page.screenshot(path=str(failure), full_page=False)
                        screens.append(str(failure.relative_to(ROOT)))
                    except Exception:
                        pass
                raise

    try:
        with browser_session() as p:
            channel = os.getenv("BROWSER_CHANNEL", "chrome")
            browser = p.chromium.launch(headless=True, **({} if channel == "chromium" else {"channel": channel}))

            def context_with_seed(seed=None):
                context = browser.new_context(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
                # Fixtures link to original sources for realism, but this harness
                # cannot send data or load resources from them.
                context.route("**/*", lambda route: route.continue_() if urlsplit(route.request.url).netloc == urlsplit(base).netloc else route.abort())
                if seed:
                    context.add_init_script("if (!sessionStorage.getItem('fixture-seeded')) {" +
                        "for (const [key,value] of Object.entries(" + json.dumps(seed) + ")) localStorage.setItem(key,value);" +
                        "sessionStorage.setItem('fixture-seeded','1');}")
                return context

            context = context_with_seed()
            page = context.new_page()
            page.set_default_timeout(10000)
            page.on("pageerror", lambda error: errors.append(str(error)))

            def goto(path):
                response = page.goto(base + path, wait_until="networkidle")
                assert response and response.status == 200, (path, response.status if response else None)

            def state():
                return page.evaluate("window.neuroStore.read()")

            def card(paper_id):
                return page.locator(f'#library-grid [data-article="{paper_id}"]')

            def close_dialog(selector):
                dialog = page.locator(selector)
                if dialog.is_visible():
                    dialog.locator("[data-dialog-close]").click()

            def choose(paper_id, collection, selected=True):
                page.locator(f'.collection-button[data-id="{paper_id}"]').click()
                # Attribute selectors are safe here: these names are test-owned constants.
                box = page.locator(f'#paper-collections-dialog .collection-choice[value="{collection}"]')
                box.set_checked(selected)
                close_dialog("#paper-collections-dialog")

            def screenshot(name):
                path = OUTPUT / f"{name}.png"
                page.screenshot(path=str(path), full_page=False)
                screens.append(str(path.relative_to(ROOT)))

            def fits():
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Horizontal page overflow"
                for dialog in page.locator("dialog[open]").all():
                    assert dialog.evaluate("e => {const r=e.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && e.scrollWidth<=e.clientWidth;}"), "Dialog overflow"

            def upload(data):
                page.locator("#import-library").set_input_files({
                    "name": "library.json", "mimeType": "application/json",
                    "buffer": json.dumps(data).encode(),
                })

            a, b, c = ids
            goto("/")
            expect(page.locator(".article-card")).to_have_count(3)
            expect(page.locator("#compare-link")).to_be_visible()
            screenshot("01-feed")
            page.locator(f'[data-article="{a}"] .paper-more-actions summary').click()
            page.locator(f'.read-button[data-id="{a}"]').click()
            entry = state()["library"][a]
            assert entry["read"] and not entry.get("saved")
            goto("/library/")
            expect(page.locator("#library-grid .article-card")).to_have_count(0)
            page.locator("#library-history").click()
            expect(card(a)).to_be_visible()
            expect(page.locator("#library-grid .article-card")).to_have_count(1)
            screenshot("02-read-without-save")
            page.reload(wait_until="networkidle")
            expect(card(a)).to_be_visible()
            passed("Read is independent of Save and survives in Read history")

            card(a).locator(".save-button").click()
            assert state()["library"][a]["saved"]
            page.locator("#library-all").click()
            expect(card(a)).to_be_visible()
            expect(page.locator("#library-filter")).to_have_value("all")
            passed("Save from history adds to Saved without changing Read")

            goto(f"/articles/{b}")
            page.locator(f'.collection-button[data-id="{b}"]').click()
            page.locator("#paper-create-collection [name=name]").fill("Thesis review")
            page.locator("#paper-create-collection button[type=submit]").click()
            assert state()["library"][b]["saved"]
            assert state()["library"][b]["collections"] == ["Thesis review"]
            screenshot("03-create-and-add")
            close_dialog("#paper-collections-dialog")
            page.locator(f'.note-button[data-id="{b}"]').click()
            page.locator("#paper-note-form [name=note]").fill("Use the study design in the thesis methods discussion.")
            page.locator("#paper-note-form button[type=submit]").click()
            expect(page.locator("#paper-note-dialog")).not_to_be_visible()
            assert state()["library"][b]["note"].startswith("Use the study")
            passed("Create and add saves atomically; notes have a separate editor")

            goto(f"/articles/{c}")
            choose(c, "Thesis review")
            page.locator(f'.collection-button[data-id="{c}"]').click()
            page.locator("#paper-create-collection [name=name]").fill("Methods")
            page.locator("#paper-create-collection button[type=submit]").click()
            close_dialog("#paper-collections-dialog")
            assert set(state()["library"][c]["collections"]) == {"Thesis review", "Methods"}
            passed("Existing and multiple collection membership from article detail")

            goto("/library/")
            expect(page.locator("#library-grid .article-card")).to_have_count(3)
            page.locator("#library-filter").select_option("read")
            expect(card(a)).to_be_visible()
            expect(page.locator("#library-grid .article-card")).to_have_count(1)
            page.locator("#library-collection").select_option("Thesis review")
            expect(page.locator("#library-grid .article-card")).to_have_count(0)
            page.locator("#library-all").click()
            expect(page.locator("#library-filter")).to_have_value("all")
            expect(page.locator("#library-collection")).to_have_value("")
            expect(page.locator("#library-grid .article-card")).to_have_count(3)
            passed("All saved papers resets collection and reading filters")

            page.locator("#library-collection").select_option("Thesis review")
            expect(page.locator("#library-grid .article-card")).to_have_count(2)
            choose(c, "Thesis review", False)
            expect(card(c)).to_have_count(0)
            expect(card(b)).to_be_visible()
            assert state()["library"][c]["saved"] and state()["library"][c]["collections"] == ["Methods"]
            screenshot("04-filtered-collection")
            with page.expect_download() as download:
                page.locator("#export-library").click()
            ris = Path(download.value.path()).read_text(encoding="utf-8")
            assert titles[1] in ris and titles[0] not in ris and titles[2] not in ris
            assert ris.count("TY  -") == 1
            passed("Removing membership updates active view; RIS exports only current view")

            card(b).locator(".read-button").click()
            card(b).locator(".save-button").click()
            page.locator("#remove-paper").click()
            expect(page.locator("#library-confirm")).to_be_visible()
            page.locator("#confirm-action").click()
            expect(card(b)).to_have_count(0)
            entry = state()["library"][b]
            assert not entry["saved"] and entry["read"] and not entry["note"] and not entry["collections"]
            page.locator("[data-undo]:visible").click()
            expect(card(b)).to_be_visible()
            entry = state()["library"][b]
            assert entry["saved"] and entry["read"] and entry["note"] and entry["collections"] == ["Thesis review"]
            passed("Explicit removal explains annotations and Undo restores them with read mark")

            page.locator("#library-all").click()
            card(a).locator(".compare-button").click()
            card(c).locator(".compare-button").click()
            saved_before_compare = state()["library"]
            expect(page.locator("#compare-count")).to_have_text("2")
            page.locator("#compare-link").click()
            expect(page.locator(".comparison-paper")).to_have_count(2)
            expect(page.locator(".comparison-table")).to_contain_text(titles[0])
            expect(page.locator(".comparison-table")).to_contain_text(titles[2])
            assert state()["library"] == saved_before_compare
            screenshot("05-comparison-preserved")
            page.locator(f'.compare-button[data-id="{c}"]').click()
            expect(page.locator(".comparison-paper")).to_have_count(1)
            assert state()["library"] == saved_before_compare
            passed("Comparison navigation and independent two-paper selection remain functional")

            goto("/library/")
            for width in (320, 390, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                fits()
                card(b).locator(".collection-button").click()
                fits()
                screenshot(f"06-collections-{width}")
                page.keyboard.press("Escape")
                expect(page.locator("#paper-collections-dialog")).not_to_be_visible()
                expect(card(b).locator(".collection-button")).to_be_focused()
                card(b).locator(".note-button").click()
                fits()
                screenshot(f"07-note-{width}")
                page.keyboard.press("Escape")
                expect(page.locator("#paper-note-dialog")).not_to_be_visible()
                expect(card(b).locator(".note-button")).to_be_focused()
            page.set_viewport_size({"width": 1440, "height": 1000})
            passed("Library, collection picker and note editor fit 320/390/1440 px")

            # Keep editing on the first tab while another tab updates the note.
            card(b).locator(".note-button").click()
            page.locator("#paper-note-form [name=note]").fill("Unsaved work from tab one")
            second = context.new_page()
            second.on("pageerror", lambda error: errors.append(str(error)))
            second.goto(base + f"/articles/{b}", wait_until="networkidle")
            second.locator(f'.note-button[data-id="{b}"]').click()
            second.locator("#paper-note-form [name=note]").fill("Saved work from tab two")
            second.locator("#paper-note-form button[type=submit]").click()
            page.locator("#paper-note-form button[type=submit]").click()
            expect(page.locator("#note-conflict")).to_be_visible()
            expect(page.locator("#paper-note-form [name=note]")).to_have_value("Unsaved work from tab one")
            assert state()["library"][b]["note"] == "Saved work from tab two"
            screenshot("08-note-conflict")
            page.locator("#reload-note").click()
            expect(page.locator("#library-confirm")).to_be_visible()
            page.locator("#confirm-action").click()
            expect(page.locator("#paper-note-form [name=note]")).to_have_value("Saved work from tab two")
            close_dialog("#paper-note-dialog")
            second.close()
            passed("Concurrent note change is detected without losing the draft")

            page.route(f"**/api/articles/{b}", lambda route: route.fulfill(status=404, content_type="application/json", body='{"detail":"Not found"}'))
            goto("/library/")
            expect(card(b)).to_contain_text(titles[1])
            expect(card(b)).to_contain_text("Saved work from tab two")
            screenshot("09-unavailable-saved-paper")
            page.unroute(f"**/api/articles/{b}")
            passed("Unavailable paper retains saved identity and private note")

            # Backup is portable data, not a copy of article text or comparison.
            page.locator('[data-dialog-open="backup-dialog"]').first.click()
            with page.expect_download() as download:
                page.locator("#backup-library").click()
            backup = json.loads(Path(download.value.path()).read_text(encoding="utf-8"))
            assert backup["version"] == 2 and backup["library"][b]["note"] == "Saved work from tab two"
            assert "comparison" not in backup
            close_dialog("#backup-dialog")
            passed("JSON backup includes library annotations and excludes comparison")

            legacy = {
                "format": "neuroreadout-workspace", "version": 1,
                "library": {a: {"saved": False, "read": False, "note": "Recovered legacy note", "collections": ["Legacy collection"]}},
                "collections": ["Legacy collection"], "searches": [],
            }
            context.close()
            context = context_with_seed({"neuro-workspace-v1": json.dumps(legacy)})
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            goto("/library/")
            expect(card(a)).to_be_visible()
            expect(page.locator("#library-recovered")).to_be_visible()
            assert state()["library"][a]["saved"]
            assert page.evaluate("localStorage.getItem('neuro-workspace-v1')") == json.dumps(legacy)
            screenshot("10-recovered-legacy-annotations")
            passed("Legacy unsaved annotations reappear in Saved without deleting old storage")

            context.close()
            context = context_with_seed()
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            goto("/library/")
            page.locator('[data-dialog-open="backup-dialog"]').first.click()
            upload(legacy)
            expect(page.locator("#confirm-import")).to_be_visible()
            expect(page.locator("#import-preview")).to_contain_text("1")
            page.locator("#confirm-import").click()
            assert state()["library"][a]["saved"] and state()["library"][a]["note"] == "Recovered legacy note"
            upload(legacy)
            page.locator("#confirm-import").click()
            assert len(state()["library"]) == 1
            close_dialog("#backup-dialog")
            expect(card(a)).to_be_visible()
            passed("Old backup import normalizes hidden annotations and is idempotent")

            context.close()
            context = context_with_seed({"neuro-workspace-v2": "{broken"})
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            goto("/library/")
            expect(page.locator("#library-storage-error")).to_be_visible()
            expect(page.locator("#library-grid")).not_to_contain_text("No saved papers")
            with page.expect_download() as download:
                page.locator("#download-raw-library").click()
            assert "{broken" in Path(download.value.path()).read_text(encoding="utf-8")
            page.locator('[data-dialog-open="backup-dialog"]').first.click()
            upload(backup)
            expect(page.locator("#recover-library")).to_be_visible()
            page.locator("#recover-library").click()
            if page.locator("#library-confirm").is_visible():
                page.locator("#confirm-action").click()
            expect(page.locator("#library-storage-error")).not_to_be_visible()
            assert state()["library"][b]["note"] == "Saved work from tab two"
            assert page.evaluate("Object.keys(localStorage).some(k => k.includes('recovery') && localStorage.getItem(k).includes('{broken'))")
            close_dialog("#backup-dialog")
            screenshot("11-restored-library")
            passed("Corrupt data has an explicit recovery path with retained raw backup")

            # A failed storage write must not turn an unsaved button into success.
            context.close()
            context = context_with_seed()
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            goto("/")
            page.evaluate("() => { Storage.prototype.setItem = function() {throw new DOMException('Quota exceeded', 'QuotaExceededError');}; }")
            page.locator(f'.save-button[data-id="{a}"]').click()
            expect(page.locator(f'.save-button[data-id="{a}"]')).to_have_attribute("aria-pressed", "false")
            assert not state()["library"].get(a, {}).get("saved")
            expect(page.locator("#notice")).to_be_visible()
            screenshot("12-storage-write-failure")
            passed("Storage quota failure does not report a successful save")

            assert not errors, errors
            context.close()
            browser.close()
        report = {"passed": len(results), "checks": results, "page_errors": errors, "screenshots": screens,
                  "fixture_only": True, "widths": [320, 390, 1440]}
        (OUTPUT / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report), flush=True)
    except Exception as error:
        # Preserve partial evidence without turning a failed run into success.
        if page is not None:
            try:
                failure = OUTPUT / "failure.png"
                page.screenshot(path=str(failure), full_page=False)
                screens.append(str(failure.relative_to(ROOT)))
            except Exception:
                pass  # The Playwright context may already have been disposed.
        (OUTPUT / "results.json").write_text(json.dumps({
            "passed": len(results), "checks": results, "page_errors": errors,
            "error": str(error), "screenshots": screens, "fixture_only": True,
        }, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        store.engine.dispose()


if __name__ == "__main__":
    main()
