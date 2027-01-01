"""Tests for frontend code integrity: catch empty patterns, signal conflicts, XSS."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

INDEX_HTML = Path(__file__).parent.parent / "index.html"


@pytest.fixture
def html_source():
    return INDEX_HTML.read_text()


@pytest.fixture
def js_source(html_source):
    """Extract JavaScript from the <script> block."""
    match = re.search(r"<script>(.*?)</script>", html_source, re.DOTALL)
    assert match, "No <script> block found in index.html"
    return match.group(1)


class TestEmptyCatchBlocks:
    """Empty catch blocks silently swallow errors — flag them."""

    def test_no_empty_catch_blocks(self, js_source):
        # Pattern: catch {} or catch (e) {} with no meaningful body
        pattern = re.compile(r"catch\s*(?:\([^)]*\))?\s*\{\s*\}")
        matches = pattern.findall(js_source)
        assert len(matches) == 0, (
            f"Found {len(matches)} empty catch block(s) that silently swallow errors. "
            "Each should at least log: console.debug(err) or show a toast."
        )


class TestAbortControllerSignals:
    """The api() function should not create a timer when an external signal is passed."""

    def test_api_function_respects_external_signal(self, js_source):
        # Find the api function
        api_match = re.search(
            r"async function api\(path.*?\n\s*\}", js_source, re.DOTALL
        )
        assert api_match, "Cannot find api() function"
        api_body = api_match.group(0)

        # If an external signal is provided, we should skip creating our own timer
        # or at least clear it immediately. Check that the function handles this.
        # The fix: if opts.signal is provided, don't create a competing controller.
        assert "opts.signal" in api_body, "api() should check for opts.signal"


class TestXssPrevention:
    """User-controlled strings should be escaped before injection into HTML."""

    def test_esc_escapes_quotes(self, js_source):
        # esc() feeds alt, aria-label and href attributes with AI-written
        # titles, so it must escape quotes as well as markup.
        fn = re.search(r"function esc\(s\)\s*\{(.*?)\}\n", js_source, re.DOTALL)
        assert fn, "Cannot find esc()"
        assert "&quot;" in js_source and "&#39;" in js_source, "esc() must escape double and single quotes"
        assert re.search(r'replace\(/\[&<>"\'\]/g', js_source), "esc() must cover & < > \" '"

    def test_atmosphere_text_is_escaped(self, js_source):
        # Titles and curator notes come from the AI, the weather from an
        # external API: picks go through esc(), the head through textContent.
        fn = re.search(r"function renderAtmosphereReveal\(data\)\s*\{(.*?)\n    \}\n", js_source, re.DOTALL)
        assert fn, "Cannot find renderAtmosphereReveal()"
        body = fn.group(1)
        for expr in ("esc(title)", "esc(rec.curator_note)", "esc(by)"):
            assert expr in body, f"{expr} missing from Atmosphere picks"
        head = re.search(r"function atmosphereHead\(.*?\)\s*\{(.*?)\n    \}", js_source, re.DOTALL)
        assert head and "innerHTML" not in head.group(1), "Atmosphere head must use textContent"

    def test_group_labels_are_escaped(self, js_source):
        # Group labels are AI-written (medium, movement, mood), and the jump
        # chips and section headers put them into HTML.
        nav = js_source.split("function renderGroupNav(grouped)", 1)[1].split("\n    }\n", 1)[0]
        assert "${h.label}" not in nav and ": h.label;" not in nav
        assert nav.count("esc(h.label)") == 3
        wiki = js_source.split("function wikiHeaderLabel(label, sortType)", 1)[1].split("\n    }\n", 1)[0]
        assert "${label}" not in wiki
        assert "default: return esc(label);" in wiki


class TestObserverCleanup:
    """setupThumbObserver() must clear pending batch timer to prevent stale fetches."""

    def test_observer_clears_batch_timer_in_setup(self, js_source):
        # Find setupThumbObserver function and check the SETUP portion
        # (before IntersectionObserver constructor) clears the timer
        fn_match = re.search(
            r"function setupThumbObserver\(\)\s*\{(.*?)new IntersectionObserver",
            js_source,
            re.DOTALL,
        )
        assert fn_match, "Cannot find setupThumbObserver() setup portion"
        setup_portion = fn_match.group(1)

        assert "clearTimeout(_observeBatchTimer)" in setup_portion, (
            "setupThumbObserver() must clear _observeBatchTimer in its setup "
            "(before creating the new observer) to prevent stale batch fetches "
            "from a previous grid render"
        )


class TestArtworkGrouping:
    """Grouping fallbacks should distinguish unanalyzed art from missing fields."""

    def test_missing_group_labels_are_sort_specific(self, js_source):
        fn_match = re.search(
            r"function missingGroupLabel\(item, sortField\)\s*\{(.*?)\n\s*\}",
            js_source,
            re.DOTALL,
        )
        assert fn_match, "Cannot find missingGroupLabel()"
        fn_body = fn_match.group(1)

        assert "case 'date_added': return 'Date Unknown'" in fn_body
        assert "hasAiMeta ? 'Artist Unknown' : 'Not Yet Analyzed'" in fn_body
        assert "hasAiMeta ? 'Year Unknown' : 'Not Yet Analyzed'" in fn_body
        assert "hasAiMeta ? 'School Unknown' : 'Not Yet Analyzed'" in fn_body
        assert "hasAiMeta ? 'Medium Unknown' : 'Not Yet Analyzed'" in fn_body

    def test_grouping_uses_distinct_missing_bucket_keys(self, js_source):
        fn_match = re.search(
            r"function getSortedGroupedItems\(items\)\s*\{(.*?)\n\s*// --- Init ---",
            js_source,
            re.DOTALL,
        )
        assert fn_match, "Cannot find getSortedGroupedItems()"
        fn_body = fn_match.group(1)

        assert "const MISSING_PREFIX" in fn_body
        assert "MISSING_PREFIX + missingGroupLabel(item, currentSort)" in fn_body
        assert "key.slice(MISSING_PREFIX.length)" in fn_body
        assert "key === SENTINEL ? 'Not Yet Analyzed'" not in fn_body


def test_collection_menu_stacks_above_group_nav():
    """The 'Add to Collection' menu opens over the sticky group nav strip,
    so it must stack above it or the first entry can't be clicked.

    In v2 the menu opens upward from the floating selection bar, which sets
    the stacking level for everything inside it."""
    html = (Path(__file__).resolve().parent.parent / "index.html").read_text()

    def z_index(selector):
        block = re.search(rf"\n  {re.escape(selector)} \{{(.*?)\}}", html, re.S).group(1)
        return int(re.search(r"z-index:\s*(\d+)", block).group(1))

    assert z_index(".selection-bar") > z_index(".group-nav")


class TestV2Completion:
    """Backlog items finished for v2."""

    def test_storage_goes_through_safe_helpers(self, js_source):
        # #32: only the three helpers touch localStorage directly.
        direct = re.findall(r"localStorage\.(?:getItem|setItem|removeItem)\(", js_source)
        assert len(direct) == 3

    def test_skip_link_reaches_the_collection(self, html_source):
        # #29
        assert '<a class="sg-skip" href="#collection">' in html_source
        assert 'id="collection" tabindex="-1"' in html_source

    def test_manifest_is_linked_and_valid(self, html_source):
        # #33
        import json

        assert '<link rel="manifest" href="/assets/manifest.json">' in html_source
        assert '<meta name="theme-color"' in html_source
        manifest = json.loads((INDEX_HTML.parent / "assets" / "manifest.json").read_text())
        assert manifest["start_url"] == "/" and manifest["scope"] == "/"
        for icon in manifest["icons"]:
            assert (INDEX_HTML.parent / icon["src"].lstrip("/")).exists()

    def test_uploads_default_to_no_matte(self, html_source, js_source):
        # #91
        assert '<input type="hidden" id="uploadMatte" value="none">' in html_source
        assert ": 'none';" in js_source.split("let uploadMatteType", 1)[1].split("\n", 1)[0]

    def test_selection_can_be_looked_up(self, html_source, js_source):
        # #88
        assert 'onclick="lookUpSelected()"' in html_source
        fn = js_source.split("async function lookUpSelected()", 1)[1].split("\n    }\n", 1)[0]
        assert "body: { content_ids: ids, force: true }" in fn

    def test_arrow_keys_move_between_tiles(self, js_source):
        # #30
        assert "moveCardFocus(e.target, e.key)" in js_source
        assert "function moveCardFocus(" in js_source

    def test_active_collection_can_be_renamed_and_deleted(self, js_source):
        menu = js_source.split("function renderCollectionFilter()", 1)[1].split("\n    }\n", 1)[0]
        assert "renameActiveCollection()" in menu
        assert "deleteActiveCollection()" in menu
        rename = js_source.split("async function renameActiveCollection()", 1)[1].split("\n    }\n", 1)[0]
        assert "method: 'PUT'" in rename
        delete = js_source.split("async function deleteActiveCollection()", 1)[1].split("\n    }\n", 1)[0]
        assert "method: 'DELETE'" in delete
        assert "tone: 'danger'" in delete
        # The confirm says the works themselves are kept.
        assert "on the Frame and in Docent" in delete

    def test_new_collection_from_a_selection_holds_it(self, js_source):
        # "Add to collection → + New collection" puts the selected works in it.
        menu = js_source.split("function toggleCollectionDropdown(e)", 1)[1].split("\n    }\n", 1)[0]
        assert "createCollection(true)" in menu
        create = js_source.split("async function createCollection(withSelection = false)", 1)[1].split("\n    }\n", 1)[0]
        assert "await addSelectedToCollection(col.id)" in create

    def test_escape_works_from_a_text_field(self, js_source):
        # Atmosphere opens with its city field focused; Escape must still close it.
        handler = js_source.split("// --- Keyboard shortcuts ---", 1)[1].split("if (e.key === 'Escape') {", 1)[0]
        assert "if (e.key !== 'Escape' || e.target.id === 'askInput') return;" in handler
        assert "cancelEditDetails()" in handler

    def test_a_title_renamed_in_v1_wins_over_the_analysis(self, js_source):
        # 1.5.x kept a rename only in the plain title; the analysis must not hide it.
        info = js_source.split("function artInfo(id)", 1)[1].split("\n    }\n", 1)[0]
        assert "m.title !== fromAnalysis" in info
        assert "u.title || (renamed ? '' : known(ai.title))" in info

    def test_grouping_uses_hand_edited_details(self, js_source):
        # A corrected artist, year or medium regroups the work, as the tile shows it.
        grouped = js_source.split("function getSortedGroupedItems(items)", 1)[1].split("\n    }\n", 1)[0]
        assert "?.ai_meta" not in grouped
        assert grouped.count("effectiveMeta(item.content_id)") == 3
        years = js_source.split("function computeYearBuckets(items)", 1)[1].split("\n    }\n", 1)[0]
        assert "effectiveMeta(item.content_id).year" in years

    def test_thumbnails_still_queued_on_the_server_are_waited_for(self, js_source):
        # A 600-work library takes minutes; giving up after ~24s left tiles
        # broken even after the server had cached them.
        batch = js_source.split("async function loadThumbnailBatch(ids, attempt = 0, waits = 0)", 1)[1].split("\n    }\n", 1)[0]
        assert "new Set(data.pending || [])" in batch
        assert "loadThumbnailBatch(waiting, attempt, waits + 1)" in batch
        assert "const stillMissing = missing.filter(id => !queued.has(id));" in batch

    def test_a_failed_thumbnail_does_not_swallow_the_tap(self, js_source):
        # The failed picture fills the card; tapping it must still open the work.
        error = js_source.split("function showThumbError(cid)", 1)[1].split("\n    }\n", 1)[0]
        assert "stopPropagation" not in error

    def test_enter_in_the_title_saves_the_details(self, html_source):
        # The title box is a textarea (long titles wrap) but takes no line
        # breaks: Enter saves, as it does in the other fields and did in v1.
        title = html_source.split('id="editTitle"', 1)[1].split("</textarea>", 1)[0]
        # saveDetailEdits() calls preventDefault() first, so no line break
        # goes in; requestSubmit() would need Safari 16.
        assert "if (event.key === 'Enter') saveDetailEdits(event)" in title
        assert 'onsubmit="saveDetailEdits(event)"' in html_source

    def test_tiles_shrink_on_a_tablet(self, html_source):
        # A portrait tablet keeps more than one column at the default size.
        assert html_source.count("calc(var(--thumb-size) * var(--thumb-scale, 1))") == 2
        assert "@media (max-width: 900px) { :root { --thumb-scale: .7; } }" in html_source


class TestLookHarder:
    """Look harder (#112): hidden without Claude, and the ways out wait for a search."""

    def test_only_offered_with_claude(self, js_source):
        assert "lookAllowed = !!cfg && (cfg.provider || 'claude') === 'claude' && !!cfg.claude?.api_key;" in js_source
        controls = js_source.split("function lookControls(", 1)[1].split("\n    }\n", 1)[0]
        assert "if (lookAllowed && (mode === 'idle' || mode === 'open'))" in controls

    def test_names_and_links_are_escaped(self, js_source):
        line = js_source.split("function uploadLookLineInner(", 1)[1].split("\n    }\n", 1)[0]
        assert "`<strong>${esc(u.name)}</strong>`" in line
        controls = js_source.split("function lookControls(", 1)[1].split("\n    }\n", 1)[0]
        assert 'value="${esc(ui.link)}"' in controls
        assert "${esc(ui.err)}" in controls

    def test_exits_wait_while_a_search_runs(self, html_source, js_source):
        assert 'onclick="requestCloseDetail()" aria-label="Close details"' in html_source
        assert 'id="overlay" onclick="requestCloseDetail()"' in html_source
        nav = js_source.split("function navigateDetail(direction) {", 1)[1].split("\n    }\n", 1)[0]
        assert "if (lookDetailBusy()) { lookNudge('d'); return; }" in nav
        toggle = js_source.split("function toggleUploadDrawer() {", 1)[1].split("\n    }\n", 1)[0]
        assert "if (lookUploadBusy()) { lookNudge('u'); return; }" in toggle
        assert 'id="upDoneBtn" onclick="uploadDoneClick()"' in js_source

    def test_stop_keeps_focus_on_the_button(self, js_source):
        # A disabled button drops focus, which then can't move on to the form.
        stop = js_source.split("async function lookStop(btn) {", 1)[1].split("\n    }\n", 1)[0]
        assert "btn.disabled" not in stop

    def test_a_running_search_shows_for_a_work_with_no_lookup(self, js_source):
        # Otherwise Close waits for a search the panel gives no way to stop.
        render = js_source.split("function renderAiMeta(contentId) {", 1)[1].split("\n    }\n", 1)[0]
        running = render.index("lookRunning(contentId)")
        assert running < render.index("if (meta?.ai_failed)") and running < render.index("if (!ai) {")

    def test_opening_details_marks_the_exits_for_a_running_search(self, js_source):
        opener = js_source.split("function openDetail(id) {", 1)[1].split("\n    }\n", 1)[0]
        assert opener.index("lookPaintExits()") > opener.index("panel.classList.add('active')")

    def test_a_result_clears_an_old_lookup_failure(self, js_source):
        take = js_source.split("function lookTakeResult(job, onlyIfNewer = false) {", 1)[1].split("\n    }\n", 1)[0]
        assert "m.ai_meta = job.ai_meta; delete m.ai_failed; delete m.ai_error;" in take
        assert "lookTakeResult(job);" in js_source.split("function lookFinished(job) {", 1)[1]

    def test_a_search_that_finished_during_load_is_applied(self, js_source):
        init = js_source.split("async function lookInit() {", 1)[1].split("\n    }\n", 1)[0]
        assert "if (j.state !== 'running') changed = lookTakeResult(j, true) || changed;" in init
        # ...but never over a later lookup (Look it up again after the search).
        take = js_source.split("function lookTakeResult(job, onlyIfNewer = false) {", 1)[1].split("\n    }\n", 1)[0]
        assert "if (!at || at <= have) return false;" in take

    def test_an_error_keeps_the_tray_for_a_work_with_no_lookup(self, js_source):
        render = js_source.split("function renderAiMeta(contentId) {", 1)[1].split("\n    }\n", 1)[0]
        assert "lookState?.err || lookState?.open" in render


def test_folder_names_never_reach_inline_script(js_source):
    """esc() is undone before an onclick is parsed, so disk names use data attributes."""
    assert "openPutOnFrame(this.dataset.name)" in js_source
    assert "button.onclick = () => openLbCollection(name)" in js_source
    assert "browseFolder(this.dataset.path)" in js_source
