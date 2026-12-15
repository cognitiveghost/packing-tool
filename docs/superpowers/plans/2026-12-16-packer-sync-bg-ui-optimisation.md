# Packer: shared sync, BG fixes, UI revision, timing — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sync `shared/`, remove the remaining English and clipping from the Bulgarian UI, fix the listed keyboard/focus/small-window gaps, and log timings for the slow-by-nature steps.

**Architecture:** Mostly small edits in place. There are three new files: `gui/numbers.py` (locale-aware number text), `packing_tool/timing.py` (a `timed()` context manager) and `tests/clip_probe.py` (a JS probe that finds cut-off text in a QtWebEngine page). Bulgarian strings go in `locales/bg.json`.

**Tech Stack:** Python 3, PySide6 + QtWebEngine, pytest + pytest-qt, plain JS page scripts.

**Spec:** `docs/superpowers/specs/2026-12-16-packer-sync-bg-ui-optimisation-design.md`. Read it first. Each task cites its spec item (L1–L5, U1–U6, P1–P2).

## Global Constraints

- Never edit anything under `shared/`. It changes only through `scripts/sync_shared.py` (Task 1).
- Every user-visible string goes through `_()` / `_n()` / `N_()` (Python, from `shared.i18n`) or `t()` / `tn()` (page JS), with a Bulgarian entry in `locales/bg.json`. `tests/test_i18n_catalogue.py` must stay green. It also fails on orphan keys and on an unsorted or misformatted `bg.json`, so add new keys in sorted position and delete keys nothing uses any more.
- `shared.i18n._(text, **values)` names its message `text`, so never use a `{text}` placeholder.
- Colours, spacing and type come from tokens: CSS `var(--spacing-xs|sm|md|lg|xl|2xl)` (4/8/12/16/24/32 px), `var(--type-caption-size)`, `var(--text-secondary)` and so on. Python uses `shared/theme.py`. Any CSS line you add or edit uses tokens, not raw px or hex.
- No shortening of Bulgarian text to make it fit.
- Exports (Excel/CSV) are untouched: no translation, `.` decimals.
- Git: use `/usr/bin/git`, one plain command per Bash call, and commit with `git commit -F <absolute path to message file>`. End every commit message with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests: `.venv/bin/python -m pytest <path> -q` (`QT_QPA_PLATFORM=offscreen` is set by `tests/conftest.py`; set it in the env if a run complains). Write test files with Write/Edit, not with shell heredocs (a hook blocks Bash text containing "pytest" in other forms).
- To switch language in a test, copy `tests/test_packer_row_layout.py:39-45`:
  `i18n.set_language("bg", i18n.catalogue_files(APP_ROOT, "bg"))` with `from main import APP_ROOT`. `tests/conftest.py:132` resets it to `en` after each test.

## Review Focus

1. **Bulgarian numbers between 1 000 and 9 999.** They must read `1234` with no separator, and the same in Python and in JS. Task 4's tests pin `fmt_number(1234)` and `fmt_number(12345)`.
2. **Esc pressed while the "Other reason" Qt dialog is open over Skip.** It must close that dialog only, not also cancel Skip. Task 7 adds this test.
3. **A bridge push arriving while a row button has keyboard focus** (Packing, Details, Setup). Focus must stay on the same row. Task 8 tests each page.
4. **The Sessions pane at 1366×697 with a long "why" line and a warning note.** It scrolls as a whole and nothing is squashed. Task 2's U2 assertion uses a pane with both filled.
5. **Error messages from `packing_tool/` reaching a page in BG** (lock busy, session files unreadable). They appear in Bulgarian, while raw OS error text stays as the OS gave it. Task 6 pins one lock message and one session-details cause in BG.

---

### Task 1: Sync `shared/` from Fulfilment `main`

**Files:**
- Modify (by script only): `shared/**`, `scripts/shared_synced_from.txt`
- Modify: `tests/test_atomic_write.py`

- [ ] **Step 1: Clone Fulfilment fresh into the job tmp dir**

Run: `/usr/bin/git clone https://github.com/cognitiveghost/shopify-fulfillment-tool /home/gloopy/.claude/jobs/<job>/tmp/fulfilment` (any temp dir outside the repo works).

Expected: the clone's `main` head is `bf18bd4` or later.

- [ ] **Step 2: Sync**

Run: `.venv/bin/python scripts/sync_shared.py <that clone path>` (no `--force`: our pin `e070d6b` is an ancestor of `main`).

Expected: only `shared/atomic_write.py` and `scripts/shared_synced_from.txt` change (check with `/usr/bin/git status --short`). If anything else changes, stop and report BLOCKED.

- [ ] **Step 3: Refresh the graph:** `graphify update .`

- [ ] **Step 4: Run** `.venv/bin/python -m pytest tests/test_atomic_write.py -q`

Expected: FAIL. The tests monkeypatch `Path.replace`, but the new code calls `os.replace` through `shared.atomic_write.replace_with_retry`.

- [ ] **Step 5: Fix the tests.** Patch `shared.atomic_write.os.replace` (via `monkeypatch.setattr(atomic_write.os, "replace", fake)`) instead of `Path.replace`, keeping each test's meaning. An "always fails" double must raise `OSError`, not `PermissionError`; otherwise set `monkeypatch.setattr(atomic_write, "REPLACE_BUDGET", 0)` so it doesn't sleep for 5 s. Temp files now end in `.tmp`, but the `.*_tmp_*` globs still match.

- [ ] **Step 6: Run the whole suite:** `.venv/bin/python -m pytest -q`. Expected: all pass.

- [ ] **Step 7: Commit:** `chore(shared): sync from Fulfilment main (atomic_write retry)`.

---

### Task 2: Clip probe, BG clipping tests, Sessions pane at short heights (U2)

**Files:**
- Create: `tests/clip_probe.py`, `tests/test_bg_clipping.py`
- Modify: `gui/web/app.css:403` (`.app-s-pane`), `gui/web/app.css:423-430` (`.app-p-body`)

**Interfaces:**
- Produces: `tests/clip_probe.py::cut_text(qtbot, view) -> list[dict]`, where each dict is `{"text", "cls", "right", "limit"}`, and the empty list means nothing is cut. Task 3 does not use it (the sidebar is Qt).

- [ ] **Step 1: Write `tests/clip_probe.py`.** The module holds `PROBE_JS` (below) and `cut_text()`, which runs it with `view.page().runJavaScript(PROBE_JS, 0, box.append)`, waits with `qtbot.waitUntil(lambda: bool(box), timeout=5000)` and returns `json.loads(box[0])`. The probe was verified in Stage A against every render:

```js
JSON.stringify((function () {
  const out = [], vw = innerWidth, vh = innerHeight, seen = new Set();
  const scrolls = (el, axis) => { for (let a = el; a; a = a.parentElement) {
    const o = getComputedStyle(a)[axis]; if (o === "auto" || o === "scroll") return true; } return false; };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const n = walker.currentNode; if (!n.textContent.trim()) continue;
    const el = n.parentElement; if (seen.has(el) || el.closest("[hidden]")) continue; seen.add(el);
    const r = document.createRange(); r.selectNodeContents(n);
    const box = r.getBoundingClientRect(); if (!box.width) continue;
    const clip = {l: 0, r: vw, b: vh};
    for (let a = el; a && a !== document.body; a = a.parentElement) {
      const cs = getComputedStyle(a), b = a.getBoundingClientRect();
      if (cs.overflowX !== "visible") { clip.r = Math.min(clip.r, b.right); clip.l = Math.max(clip.l, b.left); }
      if (cs.overflowY !== "visible") clip.b = Math.min(clip.b, b.bottom);
    }
    const cs = getComputedStyle(el);
    const elided = cs.textOverflow === "ellipsis" && !!el.closest("[title]");
    const xcut = (box.right > clip.r + 1 || box.left < clip.l - 1) && !scrolls(el, "overflowX");
    const ycut = box.bottom > clip.b + 1 && !scrolls(el, "overflowY");
    if ((xcut || ycut) && !elided)
      out.push({text: n.textContent.trim().slice(0, 60), cls: String(el.className).slice(0, 60),
                right: Math.round(box.right), limit: Math.round(clip.r)});
  }
  return out;
})())
```

- [ ] **Step 2: Write `tests/test_bg_clipping.py`.** Every test switches to BG first (see Global Constraints), sizes the widget or view to **1366×697** (`resize(1366, 697)` and then wait for paint), and asserts `cut_text(...) == []`, with the returned list in the assertion message. Reuse the existing fixtures rather than building new ones:
  - `test_bg_sessions_list_with_pane_open`: use `tests/test_app_sessions_page.py`'s `page`/`payload`/`_select` helpers (import them) to list the sessions and select one with a long `why` line and a pane note (Review Focus 4). Also assert U2: `eval` of `(function(){const b=document.querySelector('.app-p-body');return b.scrollHeight<=b.clientHeight+1;})()` is `true`.
  - `test_bg_session_details`: Session details filled from `tests/test_session_details_payload.py` fixtures (see how `test_app_sessions_page.py` imports it as `dp`).
  - `test_bg_packer_mode_order`: `test_packer_scanner_focus._showing(qtbot)` plus `display_order(ITEMS, STATE)`, as in `tests/test_packer_row_layout.py:31-36`. Run the probe on `widget.document_view`.
  - `test_bg_worker_selection` and `test_bg_sku_mapping`: `tests/test_setup_page_web.py`'s `page`, `show_workers` and `show_mapping`.

- [ ] **Step 3: Run** `.venv/bin/python -m pytest tests/test_bg_clipping.py -q`

Expected: only `test_bg_sessions_list_with_pane_open` fails, on the U2 assertion and/or a ycut in `.app-p-hint`. If another test fails, report the list it printed (it may be a real cut the spec missed: fix it by layout in the same style as U2 and say so in the report).

- [ ] **Step 4: Fix U2 in `gui/web/app.css`.** `.app-s-pane` gets `overflow-y: auto` (in place of `overflow: hidden`). `.app-p-body` gets `flex: 1 0 auto; overflow: visible;` (in place of `flex: 1; min-height: 0; … overflow: auto`). Leave the other properties alone.

- [ ] **Step 5: Run the test file again.** Expected: PASS. Then run `.venv/bin/python -m pytest tests/test_app_sessions_page.py -q`. Expected: PASS.

- [ ] **Step 6: Commit:** `test: BG clipping probe at 1366x697; Sessions pane scrolls as a whole (U2)`.

---

### Task 3: Sidebar 232 px (U1)

**Files:**
- Modify: `gui/components/sidebar.py:36,46,48` (`SIDEBAR_WIDTH`, `_PATH_WIDTH`, `_NAME_WIDTH`), and whatever in `gui/command_bar.py` lines up with the sidebar (check by render).
- Test: `tests/test_bg_clipping.py` (append)

- [ ] **Step 1: Write the failing test** `test_bg_sidebar_labels_are_not_elided`. Build the sidebar the way `tests/test_i18n_wiring.py:90-102` does, in BG and expanded. Set a worker (any name of 15 characters or fewer) and a connected status. Then assert:
  - `bar.sku_button.text() == _("SKU mapping…")`
  - `QFontMetrics(bar.worker_link.font()).horizontalAdvance(bar.worker_link.text()) <= bar.worker_link.contentsRect().width()`
  - `bar.connection_label.text() == _("Server connected")`

  Use the attribute names in `gui/components/sidebar.py:137-163` and `:340-350`. If a name differs, use the real one.

- [ ] **Step 2: Run it.** Expected: FAIL (the text is elided).

- [ ] **Step 3: Change `SIDEBAR_WIDTH` 200 → 232, `_PATH_WIDTH` 140 → 172 and `_NAME_WIDTH` 122 → 154.** Leave `RAIL_WIDTH` alone.

- [ ] **Step 4: Run** `tests/test_bg_clipping.py`, `tests/test_sidebar.py`, `tests/test_i18n_wiring.py` and `tests/test_shell.py`. Expected: PASS. If a test pins 200, update it to the constant, not to a new literal.

- [ ] **Step 5: Render check.** Run `QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/render_shell.py <tmp dir> --lang bg` and open `2a-light.png` and `2a-dark.png`. Check that the brand block ("Packer Assistant" + collapse button) in the command bar lines up with the wider sidebar's edge. If it doesn't, find the constant in `gui/command_bar.py` and derive it from `SIDEBAR_WIDTH`.

- [ ] **Step 6: Commit:** `fix(ui): widen the sidebar to 232px so Bulgarian labels fit (U1)`.

---

### Task 4: Durations, ages and numbers in Bulgarian, Python side (L1, L2)

**Files:**
- Create: `gui/numbers.py`, `tests/test_numbers.py`
- Modify: `gui/sessions_payload.py:98-124,526,865,867,878`, `gui/setup_payload.py:89-90`, `locales/bg.json`
- Test: `tests/test_numbers.py`, plus existing `tests/test_sessions_payload.py` / `tests/test_session_details_payload.py` / `tests/test_setup_payload.py`

**Interfaces:**
- Produces: `gui.numbers.fmt_number(value: float | int, decimals: int = 0) -> str`

- [ ] **Step 1: Write `tests/test_numbers.py`:**

```python
NBSP = " "

def test_en(): # language en (default)
    assert fmt_number(1234) == "1,234"
    assert fmt_number(11.84, 1) == "11.8"
    assert fmt_number(0.034, 2) == "0.03"

def test_bg(bg):  # bg: a fixture that sets Bulgarian
    assert fmt_number(1234) == "1234"
    assert fmt_number(12345) == f"12{NBSP}345"
    assert fmt_number(1234567) == f"1{NBSP}234{NBSP}567"
    assert fmt_number(11.84, 1) == "11,8"
    assert fmt_number(12345.5, 1) == f"12{NBSP}345,5"

def test_bg_durations_and_ages(bg):
    assert fmt_duration(3 * 3600 + 12 * 60) == "3 ч 12 мин"
    assert fmt_duration(129) == "2 мин 9 с"
    assert fmt_duration(9) == "9 с"
    # fmt_age(stamp, now) for 25 minutes / 3 hours / 13 days earlier:
    # "25 мин", "3 ч", "13 д"

def test_en_durations_unchanged():
    assert fmt_duration(3 * 3600 + 12 * 60) == "3h 12m"
    assert fmt_duration(129) == "2m 9s"
```

Write the `fmt_age` cases as real asserts, with `now` and stamps built the way `tests/test_sessions_payload.py` builds them.

- [ ] **Step 2: Run it.** Expected: FAIL (no `gui.numbers`).

- [ ] **Step 3: Implement `fmt_number`.** Format with `f"{value:,.{decimals}f}"`. Under `i18n.language() == "bg"`, map `,` → U+00A0 and `.` → `,`, then remove the grouping when the integer part has fewer than 5 digits (CLDR `minimumGroupingDigits` = 2 for bg, which is what Chromium does).

- [ ] **Step 4: L1.** In `fmt_age` / `fmt_duration`, replace each f-string shape with `_()`: `_("{n}m", n=…)`, `_("{n}h", n=…)`, `_("{n}d", n=…)`, `_("{h}h {m}m", h=…, m=…)`, `_("{m}m {s}s", m=…, s=…)`, `_("{s}s", s=…)`. At `:526`, render the seconds as `_("{s}s", s=fmt_number(round(float(seconds), 1), 1))` while keeping today's `:g` behaviour of dropping a trailing `.0` (whole seconds show no decimal). Add the BG entries: `"{n} мин"`, `"{n} ч"`, `"{n} д"`, `"{h} ч {m} мин"`, `"{m} мин {s} с"`, `"{s} с"`.

- [ ] **Step 5: L2 Python sites.** `:865` → `fmt_number(per_hour, 1)`, `:867` → `fmt_number(round(items_hour))`, `:878` → `fmt_number(corrections / len(packed), 2)`, and `setup_payload.py:89-90` `count=fmt_number(sessions)` / `fmt_number(orders)`. Don't touch other integer displays (spec L2 rule).

- [ ] **Step 6: Run** `tests/test_numbers.py`, the three payload test files and `tests/test_i18n_catalogue.py`. Expected: PASS. If an existing test pinned an English string that is still English, it should pass unchanged. Investigate any that don't.

- [ ] **Step 7: Commit:** `fix(i18n): Bulgarian units and number format on screen (L1, L2)`.

---

### Task 5: Numbers in page JS and whole sentences with a query slot (L2 JS, L5)

**Files:**
- Modify: `gui/web/app.js` (around `:210`, `:214`, `:323-332`, and the no-match fills near `:216` and `:664`), `gui/web/app.html:117,338`, `gui/web/setup.html:131`, `gui/web/setup.js` (the `m-nohits-q` fill), `locales/bg.json`
- Test: `tests/test_app_bridge.py` or the existing web test closest to each page (`tests/test_app_sessions_page.py` for Details, `tests/test_setup_page_web.py` for mapping)

**Interfaces:**
- Produces (page-local, in both `app.js` and `setup.js`): `function slotted(node, text, slot)`. It splits `text` on `"{query}"` and calls `node.replaceChildren(before, slot, after)`. In `app.js` only: `function num(n) { return Number(n).toLocaleString(document.documentElement.lang); }`.

- [ ] **Step 1: Write failing web tests (BG).**
  - Packing filter with no hits: `#no-match` contains the whole BG sentence for `"Nothing in this packing list contains “{query}”."`, with the query text inside the mono span `#no-match-query`.
  - Same for Details (`#d-no-match-query`, key `"No order number in this session contains “{query}”."`), for the mapping no-hits (`#m-nohits-q`, key `"No mappings match “{query}”."`), and for the filter line (key `"{hits} of {total} orders contain {query}"`, with `#filter-query` as the slot; check the element ids in `app.html`).
  - Statistics in BG with `items: 12345`: `#kpi-items` text is `"12 345"` (with U+00A0).

- [ ] **Step 2: Run them.** Expected: FAIL.

- [ ] **Step 3: Implement.** In the HTML, replace each `<span data-i18n>…</span><span id=…></span><span data-i18n>…</span>` with one container (keep its class) that holds only the query span. The JS fills it with `slotted(container, t(KEY), querySpan)` after setting `querySpan.textContent`. Apply `num()` to the KPI numbers at `app.js:323-332` and to the `{done}` / `{total}` / `{n}` values passed to `t()` there and at `:210`. Add the four new keys with BG. Delete the old fragment keys (`"Nothing in this packing list contains “"`, `"No order number in this session contains “"`, `"No mappings match “"`, `"”."`, `"{hits} of {total} orders contain "`) from `bg.json` if nothing else uses them.

- [ ] **Step 4: Run** the touched web test files, `tests/test_i18n_catalogue.py` and `tests/test_js_coverage.py`. Expected: PASS.

- [ ] **Step 5: Commit:** `fix(i18n): whole sentences around the query; locale numbers in pages (L2, L5)`.

---

### Task 6: Plurals and messages built in `packing_tool/` (L3, L4)

**Files:**
- Modify: `gui/main_window.py:121-126`, `packing_tool/session_lock_manager.py:21-22,494-512` (and the raise sites of the two constants), `packing_tool/session_details.py:30,36,150,157`, `gui/workers.py:157`, `gui/sessions_page.py:432`, `packing_tool/profile_manager.py:133-140`, `packing_tool/packer_logic.py:1645`, `tests/test_i18n_catalogue.py:39`, `locales/bg.json`
- Test: `tests/test_session_lock_manager.py`, `tests/test_session_details.py` (append)

- [ ] **Step 1: Write failing BG tests:**
  - `test_active_lock_message_in_bulgarian`: with BG set, the message from `_format_active_lock_message({"locked_by": "PC-1", "user_name": "Ivan"})` contains `"PC-1"` and `"Ivan"` and does not contain `"Session is currently active"`.
  - `test_missing_work_folder_cause_in_bulgarian`: with BG set, the cause raised for an entry with no `work_dir` is the BG entry for `"it has no work folder"`.

- [ ] **Step 2: Run them.** Expected: FAIL.

- [ ] **Step 3: Implement.**
  - L3: the three `"{n} … order(s) …"` strings become `_n(one, other, n)` pairs (singular/plural English, a two-element list in `bg.json`, following the existing `_n` entries).
  - L4: module-level strings (`LOCK_UNREADABLE_MSG`, `LOCK_RACE_MSG`, `UNREADABLE_SHAPE`) become `N_("…")`, and every place that shows them wraps them in `_()`.
  - The two lock-message formatters return `_("Session is currently active on another PC:\n{user} on {pc}\nPlease wait or choose another session.", user=…, pc=…)` and the stale one with `{minutes}`. Keep the English text identical so existing EN tests still pass.
  - `session_details.py`'s built causes and `profile_manager.py:133`'s message use `_()` with named placeholders. `packer_logic.py:1645` becomes `_("Error generating barcodes from packing list: {error}", error=e)`.
  - Add `session_lock_manager.py`, `session_details.py`, `profile_manager.py` and `packer_logic.py` to the `python_keys([...])` list in `tests/test_i18n_catalogue.py::_app_keys`.
  - Add all the BG entries.

- [ ] **Step 4: Run** the two test files, `tests/test_i18n_catalogue.py` and the whole suite. Expected: PASS.

- [ ] **Step 5: Commit:** `fix(i18n): plurals and packing_tool messages shown in pages (L3, L4)`.

---

### Task 7: Esc closes Skip in Packer Mode (U3)

**Files:**
- Modify: `gui/packer_mode_widget.py` (`PackerModeWidget.__init__`, `_sync_scanner` at `:296-310`)
- Test: `tests/test_skip_order_reason.py` (append)

- [ ] **Step 1: Write failing tests:**
  - `test_escape_cancels_an_open_skip`: open Skip the way the existing tests in this file do, then `qtbot.keyClick(widget.window(), Qt.Key_Escape)`. Assert the skip is dropped (the same observable that the page-Cancel test checks) and the scanner is enabled again.
  - `test_escape_without_skip_does_nothing`: with no skip open, Esc emits no cancel and changes no state.
  - `test_escape_in_other_reason_dialog_keeps_skip_open` (Review Focus 2): monkeypatch `ask_other_reason` to return `("", False)` (a cancelled dialog). Answer Skip with the Other code. Assert Skip is still open. Then press Esc and assert it is now dropped.

- [ ] **Step 2: Run them.** Expected: the first fails.

- [ ] **Step 3: Implement.** In `__init__`, create `self._skip_escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self, context=Qt.ShortcutContext.WindowShortcut)`, connected to `self._on_skip_cancelled` and disabled at first. In `_sync_scanner`, add `self._skip_escape.setEnabled(bool(self._skip))`.

- [ ] **Step 4: Run** `tests/test_skip_order_reason.py`, `tests/test_packer_mode_widget.py` and `tests/test_packer_scanner_focus.py`. Expected: PASS.

- [ ] **Step 5: Commit:** `fix(packer): Esc cancels the Skip dialog (U3)`.

---

### Task 8: Focus survives re-renders and dialogs (U4, U5)

**Files:**
- Modify: `gui/web/app.js` (`renderPacking` ~`:220-235`, Details render ~`:650-665`, `renderConfirm` `:538-546`), `gui/web/setup.js` (`renderWorkers` ~`:95-112`, `closeForm` `:129-133`, `renderRows` `:250+`, `renderAsk` `:300-324`, and the handlers that open the ask at `:401`, `:471`, `:477`, `:656`)
- Test: `tests/test_app_sessions_page.py` / `tests/test_app_bridge.py` (Packing, Details), `tests/test_setup_page_web.py` (Setup)

- [ ] **Step 1: Write failing web tests** (Review Focus 3). Each one focuses a row element, triggers a bridge push of the same data, and asserts `document.activeElement` is the matching new element (same `data-order` / `data-worker` / mapping row id and same action):
  - Packing: an order row.
  - Details: an order row.
  - Setup: a worker card.
  - Setup: a mapping row's Edit button.
  - Setup ask: opening delete focuses `#m-ask-no` (Cancel). Answering No returns focus to the Delete button that opened it.
  - Setup: `closeForm` focuses `#w-new`.
  - App confirm: after it closes, focus is back on the element that had it before it opened.

- [ ] **Step 2: Run them.** Expected: FAIL.

- [ ] **Step 3: Implement.** Copy the pattern at `app.js:459-462` and `:516-522`: read `document.activeElement.dataset` before the rebuild, and after the rebuild find the node with the same key (and the same `data-action` for buttons) and `.focus()` it. For the dialogs, store `view.askReturn = document.activeElement` (setup) or `view.confirmReturn` (app) when the dialog goes from closed to open. When it goes from open to closed, call `.focus()` on that stored element if it is still in the document. Setup's ask focuses `els.mAskNo` on open. Add no focus trap.

- [ ] **Step 4: Run** the touched test files and `tests/test_js_coverage.py`. Expected: PASS.

- [ ] **Step 5: Commit:** `fix(ui): keep focus across page redraws and dialogs (U4, U5)`.

---

### Task 9: Statistics empty sections (U6)

**Files:**
- Modify: `gui/web/app.js:338` (couriers) and `:354` (SKU rows), `gui/web/app.css` (one new rule), `locales/bg.json`
- Test: the Statistics test file (`grep -l "couriers" tests/*.py`)

- [ ] **Step 1: Write failing tests:** with statistics showing an open session that has no couriers and no SKUs, `#couriers` text is `"No couriers yet"` and `#sku-rows` text is `"No SKUs yet"`. With one courier, the empty line is gone.

- [ ] **Step 2: Run them.** Expected: FAIL.

- [ ] **Step 3: Implement.** When the list is empty, render one `<div class="app-empty-line">` with `t("No couriers yet")` / `t("No SKUs yet")`. CSS: `.app-empty-line { padding: var(--spacing-md) 0; font-size: var(--type-caption-size); color: var(--text-secondary); }`. Add the BG entries.

- [ ] **Step 4: Run** the test file, `tests/test_i18n_catalogue.py` and `tests/test_js_coverage.py`. Expected: PASS.

- [ ] **Step 5: Commit:** `fix(ui): say so when Statistics has no couriers or SKUs (U6)`.

---

### Task 10: Timing logs and the dead JSON cache (P1, P2)

**Files:**
- Create: `packing_tool/timing.py`, `tests/test_timing.py`
- Modify: `main.py`, `gui/workers.py:123-135`, `packing_tool/packer_logic.py:24,679,711,1012`
- Delete: `packing_tool/json_cache.py`, `tests/test_json_cache.py`; remove `test_json_cache_is_not_mutated_by_in_memory_migration` and its import from `tests/test_packer_logic_state_persistence.py:14,231+`

**Interfaces:**
- Produces: `packing_tool.timing.timed(label: str, over_ms: int = 0)`, a context manager. On exit it logs `"%s took %d ms"` with logger `packing_tool.timing`: at INFO when elapsed ≥ `over_ms`, at DEBUG otherwise. It logs even if the block raises, and never swallows the exception.

- [ ] **Step 1: Write `tests/test_timing.py`** (use `caplog`):
  - `with timed("x"): pass` → one INFO record matching `"x took \d+ ms"`.
  - `with timed("y", over_ms=10_000): pass` → that record is DEBUG.
  - `with pytest.raises(ValueError): with timed("z"): raise ValueError` → the record is still logged.

- [ ] **Step 2: Run it.** Expected: FAIL. Then implement it with `time.perf_counter()` and `contextlib.contextmanager`. Run it again. Expected: PASS.

- [ ] **Step 3: Wire the seams:**
  - `main.py`: `t0 = time.perf_counter()` at the top of the `__main__` block, `with timed("startup: main window"):` around `MainWindow(...)`, and after `window.show()` log `"startup: to first show took %d ms"` from `t0`.
  - `gui/workers.py` `RegistryRefreshWorker.run`: wrap the three registry calls in `with timed("sessions refresh"):`, and log the entry count in the same line or right after it.
  - `packer_logic.process_sku_scan`: wrap the body with `timed("scan", over_ms=100)`.
  - `_save_session_state_sync`: wrap the body with `timed("order save")`.

- [ ] **Step 4: P2.** Delete the files and the test listed above. Remove the import at `packer_logic.py:24` and the call at `:679`. Confirm with `rg -n json_cache` (expected: no hits outside `docs/`).

- [ ] **Step 5: Run the whole suite.** Expected: PASS.

- [ ] **Step 6: Commit:** `perf: log startup, refresh, scan and order-save timings; drop unused json_cache (P1, P2)`.

---

### Task 11: Gate and final renders

- [ ] **Step 1: Run** `.venv/bin/python scripts/coverage_check.py`. Expected: all tests pass, app ≥ 85%, each `gui/web/*.js` ≥ 80%.
- [ ] **Step 2: Render.** Run `scripts/render_all.py`, then the five render scripts with `--lang bg --size 1366x697` into a temp dir. Open the 2a, 3d, 5a, 6a, 7a, 7f, 8a, w-* and m-* frames in both themes, and check them against the spec's goals (nothing cut, no English, focus rings intact).
- [ ] **Step 3: Commit** any render outputs that `render_all.py` writes into `docs/design/ui-refresh/renders/final/` (the repo keeps those), using the message `docs: refresh renders after dr-61`.
- [ ] **Step 4: Write the PR's "Windows-only checks" list** from the spec section of that name into the run's handoff note.
