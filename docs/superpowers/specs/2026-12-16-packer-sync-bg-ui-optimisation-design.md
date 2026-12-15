# Packer: shared sync, Bulgarian fixes, UI revision, optimisation

dev-runner run 147, task dr-61, branch `dr/61-packer-sync-shared-bulgarian-localisatio`.

## Intent

Packers on the floor run the app in Bulgarian on small screens. This task brings `shared/` up to date with
Fulfilment, finds every place the Bulgarian UI still reads as English or gets cut off, fixes the keyboard and
small-window gaps on the same pages, and starts measuring speed where it matters: on the floor PCs, against the
real file share.

It is a checklist, not an open brief. Each item below was found by a measurement or a render in Stage A. Stage B
fixes these items and nothing else.

## Goals

1. `shared/` synced from Fulfilment `main`, with nothing broken.
2. No English left on screen in Bulgarian, except raw OS error text (allowed by `shared/i18n.py`) and names
   that don't get translated (SKU, Excel, key names such as Enter).
3. No Bulgarian label cut off without an ellipsis and a tooltip, at 1366×768 and at **1366×697** (a maximised
   window on a 1366×768 screen once the Windows taskbar and title bar are subtracted). A test keeps it so.
4. The keyboard and focus gaps listed in §UI checklist are fixed.
5. The app logs how long its slow-by-nature steps take, so floor-PC numbers can decide the next optimisation.

## Non-goals and anti-goals

- No speculative speed work. Nothing measured on Linux at production sizes is slow (see §Measurements).
  Share latency can only be measured on a floor PC, and fixes for it wait for those numbers.
- No spacing sweep. Raw `px` spacing in `gui/web/*.css` becomes a token only on lines this task edits anyway
  (owner, 2026-12-16).
- No shortening of Bulgarian text to make it fit. Layout fixes only: width, wrapping, or elide + tooltip.
- No changes to Excel/CSV export contents or headers. Exports stay untranslated and keep `.` decimals.
- Never hand-edit `shared/`.

## Measurements (Stage A, 2026-12-16)

**Prerequisites.** Packer P1 (#216) is merged. Fulfilment `main` has no open PRs. Between our pin `e070d6b` and
Fulfilment `origin/main` (`bf18bd4`), `shared/` differs in one file only: `atomic_write.py`. It adds
`replace_with_retry` (`os.replace`, retrying `PermissionError` for up to 5 s) and changes the temp suffix to `.tmp`.

**Renders.** All five render scripts were run with `--lang bg` at 1366×768 and 1366×697. A throwaway probe compared
every text node's box against every clipping ancestor:
- The web pages have no hard clipping at either size. Every cut is a designed `app-cut` ellipsis with a `title`.
- The Qt sidebar (`gui/components/sidebar.py`, 200 px wide) elides three Bulgarian labels: "Съпоставяне на SKU"
  (needs 164 px, has 160), "Смени работника…" (needs 124 px, has ~100) and "Свързан със сървъра" (elided to
  `_PATH_WIDTH` 140).
- At 1366×697 the Sessions preview pane (frame 7f) squashes `.app-p-body` to a ~10 px scroll strip, and its foot
  hint is cut off at the bottom.

**i18n audit.** `locales/bg.json` is clean: 0 keys missing, 0 stale, 0 left untranslated (478 keys used). The gaps
are all in places the guard cannot see; see §Localisation.

**Production sizes** (counted only, from the read-only snapshot; nothing quoted): at most 110 session folders per
client, and the largest `packing_state.json` is about 250 KB.

**Scan path.** Each scan deep-copies the whole state twice (`packer_logic.py:614` and
`async_state_writer.py:74`). On this VM that takes 4 ms with 200 completed orders and 24 ms with 1000. At
production size (≤250 KB) it is 1–2 ms. **Not a hotspot; left alone.** On the last scan of an order, the save
writes to the share on the UI thread (`packer_logic.py:711`, called at `:1212`). It now also sits behind the 5 s
`replace_with_retry`. This is a Windows-only risk: it gets timed (§Optimisation) but is not changed.

**Sessions refresh.** This runs on a worker thread (`gui/workers.py:104`). It makes roughly 3 share round trips
per session folder (scandir and `exists()` calls, `session_registry_manager.py:756-780`), on page show, on client
change and every 120 s while the page shows. That is about 330 round trips at 110 folders, all off the UI thread.
It gets timed, not changed.

**Startup.** Several share reads run before `window.show()`: the reachability probe and log setup
(`profile_manager.py:111-141`), the client list (`main_window.py:290`, defined at `:728`) and `workers.json`
(`packing_tool/worker_manager.py:104-148`, reached from `main_window.py:295`). No timing exists anywhere in the app today.

## Decisions

Owner, 2026-12-16 (runner question 108):
- **Sidebar:** widen the expanded sidebar from 200 to **232 px** in both languages. This is a 32 px departure from
  the approved mockup width.
- **Numbers:** show on-screen numbers the Bulgarian way in BG (decimal comma `11,8`, and grouping with a no-break
  space `12 345`). Exports are unchanged.
- **Speed:** log timings, delete the unused `json_cache.py`, and leave share-latency fixes until floor numbers
  come in.
- **Spacing:** use tokens only on lines this task touches.

My calls (the owner can overrule any of them at spec approval):
- **Registry read once per refresh: dropped.** The owner's option included it. On a closer read, the second read
  is one small JSON file per refresh on a worker thread. Saving it would change `refresh_available_lists`'
  return contract for one round trip out of ~330. Not worth it.
- **BG grouping follows CLDR**, which is what Chromium's `toLocaleString("bg")` does: no grouping below 10 000
  (`1234`, `12 345`). Python and JS must agree.
- **Unit abbreviations in BG:** `ч` (hours), `мин` (minutes), `с` (seconds), `д` (days), with a space between
  number and unit (`3 ч 12 мин`, `25 мин`, `31,7 с`). EN stays as it is today (`3h 12m`, `25m`, `31.7s`).
- Split sentences become whole sentences with a `{query}` slot, so word order can be translated. The query keeps
  its mono styling.
- Setup dialogs get initial focus and return focus, but no focus trap.
- The Sessions pane hint "Or double-click the row" stays. The keyboard route is Enter on a row (it selects the
  row) and then the pane's button. A keyboard twin of the double-click would be new behaviour, not a fix.
- Timings log at INFO. `LogLevel` defaults to INFO (`profile_manager.py:109`, repo `config.ini:11`). The floor
  PCs' `config.ini` is not in the repo, so the PR asks the owner to confirm it is not WARNING.
- The stray-scan buffer in Setup (`setup.js:553-558`) swallows typed letters followed by Enter on a focused
  button. That is the ADR 0004 scanner path. **Not touched here**; listed as a follow-up.

## Localisation

Each item: where, what is wrong, and the fix.

- **L1 Durations and ages.** `gui/sessions_payload.py` `fmt_age` (`:98-108`), `fmt_duration` (`:111-124`) and the
  per-item seconds at `:526` build `m/h/d/s` in f-strings. Route each shape through `_()`: `"{n}m"`, `"{n}h"`,
  `"{n}d"`, `"{h}h {m}m"`, `"{m}m {s}s"`, `"{s}s"`. The BG entries are `"{n} мин"`, `"{n} ч"`, `"{n} д"`,
  `"{h} ч {m} мин"`, `"{m} мин {s} с"` and `"{s} с"`. Decimal seconds go through the number helper (L2).
- **L2 Numbers.** The rule: every on-screen decimal goes through the helper, and so does every on-screen
  integer that can reach 10 000. Below 10 000 an integer reads the same in both languages, so per-session counts
  (e.g. `sessions_payload.py:863`, `:869`, `:877`) stay as they are. The sites below are the complete list.
  Add one Python helper, `fmt_number(value, decimals=0) -> str`, in a new `gui/numbers.py`. It
  reads `shared.i18n.language()`. EN gives `1,234` / `11.8`. BG gives `1234`, `12 345` (U+00A0) and `11,8`. Use it
  at `sessions_payload.py:526`, `:865`, `:867` and `:878`, and at `setup_payload.py:89-90`. In JS, add a
  `num(n)` helper to `gui/web/app.js` that returns
  `Number(n).toLocaleString(document.documentElement.lang)`, and use it for the Statistics KPI numbers
  (`app.js:323-332`) and the Packing totals line (`app.js:210`). `shared/web/page.js:46` already sets
  `<html lang>` from the bridge.
- **L3 Plurals.** `gui/main_window.py:121-126`: `"{n} … order(s) …"` becomes `_n()` with one/other forms.
- **L4 Messages built in English in `packing_tool/` and shown in pages:**
  - `session_lock_manager.py`: `LOCK_UNREADABLE_MSG` and `LOCK_RACE_MSG` (`:21-22`) become `N_()` and get
    translated where they are raised. `_format_active_lock_message` and `_format_stale_lock_message`
    (`:494-512`) become `_()` with `{user}`, `{pc}` and `{minutes}`.
  - `session_details.py`: `UNREADABLE_SHAPE` (`:30`) is module-level, so it becomes `N_()`, and its consumers
    (`gui/workers.py:157`, `gui/sessions_page.py:432`, and wherever `session_details.py` uses it) wrap it in
    `_()` at the point of use. The JSON cause at `:36` and `"it has no work folder"` /
    `"it holds no session files"` (`:150`, `:157`) go through `_()` where they are built. `strerror` text stays
    raw.
  - `profile_manager.py:133` (`NetworkError` message) and `packer_logic.py:1645` go through `_()`.
  - Add these four files to the key scan in `tests/test_i18n_catalogue.py::_app_keys`, next to
    `skip_reasons.py`.
- **L5 Split sentences** (word order can't be translated today):
  - `app.html:117`, `app.html:338`, `setup.html:131`: three `<span data-i18n>` fragments around a query span.
  - `app.js:214`: `"{hits} of {total} orders contain "`.

  Replace each with one key that holds `{query}` (e.g. `"Nothing in this packing list contains “{query}”."`).
  Render it with a small helper in the page script: split the translated text on `{query}` and
  `replaceChildren(before, querySpan, after)`. `app.js` and `setup.js` each get their own copy, since `shared/`
  is off limits. Remove the old fragment keys from `bg.json`; the orphan test enforces this.
- **Not gaps, left as they are:** `title="Enter"` (`setup.html:117`), because the key name is the same in BG;
  `packer.js:84` `t(badge.text)`, which works because `app.js:115-117` holds the literal keys; raw `strerror`
  text; export headers.

## UI checklist

Fix exactly these:

- **U1 Sidebar width.** In `gui/components/sidebar.py`, `SIDEBAR_WIDTH` goes 200 → 232, and `_PATH_WIDTH` and
  `_NAME_WIDTH` each grow by 32. Whatever lines up with the sidebar in the command bar must follow (check by
  render). The rail width (collapsed) is unchanged.
- **U2 Sessions preview pane at short heights.** In `gui/web/app.css`, `.app-s-pane` gets `overflow-y: auto`, and
  `.app-p-body` stops shrinking: `flex: 1 0 auto`, `overflow: visible`. A tall window looks as it does today. A
  short window scrolls the whole pane.
- **U3 Esc closes Skip in Packer Mode.** The web view never has focus (ADR 0001), so the page's Esc handler
  (`packer.js:393-396`) cannot fire. Add a `QShortcut(Qt.Key_Escape)` on `PackerModeWidget` with window context,
  enabled only while `self._skip` is set (toggle it in `_sync_scanner`), that calls `_on_skip_cancelled()`.
- **U4 Focus survives re-renders.** Toggling a Packing row already refocuses it (`app.js:244`); a bridge push
  does not. Packing rows (`app.js:234`), Details rows (`app.js:662`), Setup worker cards
  (`setup.js:107-108`) and mapping row buttons (`setup.js:256`) are rebuilt on every push, so focus drops to
  `<body>`. Before rebuilding, remember the focused element's row key (`data-*`) and action. After rebuilding,
  focus the matching element if it still exists. Copy the Sessions list pattern at `app.js:516-522`.
- **U5 Dialog focus.**
  - Setup's delete, reload and leave dialogs (`setup.js:300-324`): on open, focus the safe button (Cancel). On
    close, return focus to the element that opened the dialog.
  - Setup `closeForm` (`setup.js:129`): return focus to `#w-new`.
  - App's confirm dialog (`app.js:537-546`): return focus on close.
  - No focus trap.
- **U6 Statistics empty sections.** Couriers and SKU summary (`app.html:137-156`, filled at `app.js:338` and
  `:354`) render blank when there are none. Show one caption line instead: `"No couriers yet"` / `"No SKUs yet"`,
  with BG entries.
- **Both themes:** every change uses tokens. Renders in both themes are part of the final check.

## Optimisation

- **P1 Timing helper.** New `packing_tool/timing.py` with a `timed(label, over_ms=0)` context manager. It measures
  with `time.perf_counter()` and logs `"%s took %d ms"`: at INFO when the time is at or above `over_ms`, at DEBUG
  otherwise. The seams:
  - `main.py`: the `MainWindow(...)` construction (`"startup: main window"`) and process start to `window.show()`
    returning (`"startup: to first show"`; take a `perf_counter()` at the top of the `__main__` block).
  - `gui/workers.py` `RegistryRefreshWorker.run`: `"sessions refresh"`, with the entry count in the label.
  - `packer_logic.process_sku_scan`: `over_ms=100`, because every scan logging at INFO would flood the log.
  - `packer_logic._save_session_state_sync`: `"order save"`.

  These lines go to the app log on the share. Those numbers decide the next task.
- **P2 Delete `packing_tool/json_cache.py`.** It has no production reader; `packer_logic.py:24,679` only
  invalidates it. Delete its test file (`tests/test_json_cache.py`) and
  `test_json_cache_is_not_mutated_by_in_memory_migration` in `tests/test_packer_logic_state_persistence.py`. If
  that test also asserts something about migration that holds without the cache, keep that part.

## Shared sync

Run `scripts/sync_shared.py <fresh clone of github.com/cognitiveghost/shopify-fulfillment-tool main>`. Clone it into
the job tmp directory, not the local Fulfilment checkout, which can lag behind. The pinned commit `e070d6b` is an
ancestor of `main`, so `--force` is not needed. Then run `graphify update` (repo CLAUDE.md allows it after a sync).

Expected breakage: `tests/test_atomic_write.py` monkeypatches `Path.replace` (`:48-72`, `:95`). The new code calls
`os.replace` through `replace_with_retry`, so those tests must patch `shared.atomic_write.os.replace`. Any
"always fails" double must raise something other than `PermissionError`, or the test sleeps for 5 s. Patching
`shared.atomic_write.REPLACE_BUDGET` to 0 also works.

## Tests

- **Clip test (pinned).** `tests/clip_probe.py` holds the probe's JS and a `cut_text(qtbot, view)` helper. A text
  node fails when its box leaves the nearest clipping ancestor (overflow not `visible`), horizontally, or
  vertically when no scrollable ancestor exists, unless that element has `text-overflow: ellipsis` and a `title`
  on it or an ancestor. Text inside a horizontally scrollable container is skipped.
  `tests/test_bg_clipping.py` sets BG and the window or view to 1366×697, and asserts nothing is cut for:
  - the Sessions list with the preview pane open (fixtures from `tests/test_app_sessions_page.py`). Text
    scrolled below the fold of a scrollable pane is reachable, so it does not count as cut. U2 therefore needs
    its own assertion: at 1366×697, `.app-p-body` is not scrolling internally
    (`scrollHeight <= clientHeight + 1`) and is at least as tall as its content;
  - Session details (`test_session_details_payload` fixtures);
  - Packer Mode with an order (`test_packer_scanner_focus._showing`, `ITEMS`, `STATE`);
  - Worker selection and SKU mapping (`tests/test_setup_page_web.py` helpers);
  - the Qt sidebar: for the SKU footer item, worker link and connection label, the displayed text equals the
    full translated text (not elided).

  Language is restored afterwards, as `tests/test_packer_row_layout.py` does.
- Unit tests: `fmt_number` (EN and BG, below and above 10 000, decimals), `fmt_age` and `fmt_duration` in BG,
  `timed()` (via caplog, both levels), and the U3 shortcut (Esc with Skip open emits the cancel; with Skip closed
  it does nothing).
- Gate: `python -m pytest` and `python scripts/coverage_check.py` (app ≥85%, each `gui/web/*.js` ≥80%), and
  `tests/test_i18n_catalogue.py` green.
- Final renders: `scripts/render_all.py` at both sizes, plus `--lang bg --size 1366x697` for the five scripts,
  looked at before the PR.

## Windows-only checks (flag in the PR)

- Esc closing Skip with a real wedge scanner attached.
- That the floor PCs' `config.ini` `LogLevel` is INFO (or unset), so the timings reach the log.
- The `"order save"` and `"sessions refresh"` timings on a floor PC against the real share. Read them from the
  app log after a shift.
- The sidebar at 232 px under Windows font rendering (Segoe fallbacks can be wider than this VM's fonts).

## Left to the builder

Exact BG wording of the new strings (matching the existing catalogue's tone); the test fixture data; whether the
command bar's brand block reads `SIDEBAR_WIDTH` or has its own constant.

## Follow-ups (not this task)

- The stray-scan buffer in Setup swallows typed letters + Enter (ADR 0004 path).
- Share-latency fixes (an mtime skip in the Sessions refresh, the order-complete save off the UI thread), once
  floor timings show a need.
