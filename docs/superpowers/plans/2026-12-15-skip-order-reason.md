# Skip Order Reason Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Skip order in Packer Mode is refused until the packer picks a reason; the reason is saved with the
session and shown in Session details.

**Architecture:** A small pure module (`packing_tool/skip_reasons.py`) owns the reason list, validation and display
text. `PackerLogic.skip_order` validates and persists the reason. The Qt Skip button opens an in-page dialog
(`#skip` in `gui/web/packer.html`) through a new `PackerBridge.skip` property. The answer goes widget →
`MainWindow._on_skip_order(code, text)` → logic. Session details adds a reason badge to skipped rows.

**Tech Stack:** Python 3, PySide6 (QtWebEngine bridge), vanilla JS, pytest + pytest-qt.

**Spec:** `docs/superpowers/specs/2026-12-15-skip-order-reason-design.md`. Read it first. It holds the dialog
sketch, the file:line map of today's code, and the reasons table.

## Global Constraints

- Never edit anything under `shared/`.
- Every user-facing string goes through `_()`/`N_()` (Python) or `t("...")`/`data-i18n` (web). Add the Bulgarian to
  `locales/bg.json` (keys sorted, `indent=2`, `ensure_ascii=False`, as the file is now). `tests/test_i18n_catalogue.py`
  must pass after every task that adds strings.
- Colours and spacing use theme tokens and kit classes only, with no hex literals
  (`tests/test_style_literals_guard.py`).
- The `"version": "1.3.0"` strings in `packing_tool/packer_logic.py` stay unchanged: `shared/metadata_utils` rejects
  any other version.
- Every new data key is optional on read (`.get(key, default)`). A session written before this change must load and
  display. A skipped order with no reason is a **legacy skip**.
- Reason codes, in this order: `missing_sku`, `cancelled`, `reprioritised`, `out_of_stock`, `damaged`, `other`.
  `other` needs non-blank text. The text is stripped and capped at 200 characters.
- Dev VM tooling: use `/usr/bin/git`, one git command per Bash call, and `git commit -F <absolute msg file>`. Write
  test files with Write/Edit. Run tests as `python -m pytest <file>`. If `.venv` is missing, run
  `ln -s /home/gloopy/Desktop/Projects/packing-tool/.venv .venv`.
- Gate at the end: `python scripts/coverage_check.py` (app ≥ 85%, each `gui/web/*.js` ≥ 80%).

## Review Focus

1. **Takeover or session end while the skip dialog is open.** The dialog closes and nothing is skipped, even if a
   late answer arrives (Task 5 test).
2. **A barcode scanned into the "Other" field ends with Enter.** Nothing is submitted (Task 4 test).
3. **An old session file with no `skipped_orders_reasons`.** It loads, its summary entries have `reason: None`, and
   Session details shows only "Skipped" (Tasks 2 and 3 tests).
4. **The same order is skipped twice, or resumed and completed.** The latest reason wins. Completing the order drops
   its reason (Task 2 tests).
5. **The dialog reopens after a cancel.** It starts with nothing picked and the text empty (Task 4 test).

---

### Task 1: The reason list (`packing_tool/skip_reasons.py`)

**Files:**
- Create: `packing_tool/skip_reasons.py`
- Create: `tests/test_skip_reasons.py`
- Modify: `locales/bg.json`

**Interfaces:**
- Produces:
  - `SKIP_REASONS: tuple[tuple[str, str], ...]` holds `(code, N_(label))` pairs, in the order of the Global
    Constraints, with these labels: `"Missing SKU"`, `"Cancelled order"`, `"Reprioritised"`, `"Out of stock"`,
    `"Damaged item"` and `"Other"`.
  - `OTHER = "other"`; `MAX_TEXT = 200`.
  - `clean_reason(code: str, text: str = "") -> dict[str, str]` returns `{"code": code, "text": cleaned}`. For
    `other`, `cleaned` is `text.strip()[:200]`; for every other code it is `""`. It raises `ValueError` for an
    unknown or empty code, or for `other` whose stripped text is empty. A `None` text counts as `""`.
  - `reason_options() -> list[dict[str, str]]` returns `[{"code": c, "label": _(label)} ...]` in order.
  - `reason_label(reason: object) -> str` returns `""` for anything that is not a dict, or a dict with no `code`.
    For a known code that is not `other`, it returns `_(label)`. For `other`, it returns
    `_("Other: {text}", text=reason.get("text", ""))`. For an unknown code, it returns the code as a string.

- [ ] **Step 1: Write the failing tests** in `tests/test_skip_reasons.py`:
  - `test_codes_in_order`: `[c for c, _ in SKIP_REASONS] == ["missing_sku", "cancelled", "reprioritised",
    "out_of_stock", "damaged", "other"]`.
  - `test_clean_reason_drops_text_for_a_fixed_reason`: `clean_reason("cancelled", "x") == {"code": "cancelled",
    "text": ""}`.
  - `test_other_needs_text`: `clean_reason("other", "   ")` and `clean_reason("other")` raise `ValueError`.
  - `test_other_text_is_stripped_and_capped`: `clean_reason("other", "  " + "a"*250 + " ")["text"] == "a"*200`.
  - `test_unknown_code_is_refused`: `clean_reason("nope")` and `clean_reason("")` raise `ValueError`.
  - `test_options_carry_labels`: `reason_options()[0] == {"code": "missing_sku", "label": "Missing SKU"}`, and
    `len(...) == 6`.
  - `test_reason_label`: `reason_label({"code": "damaged", "text": ""}) == "Damaged item"`;
    `reason_label({"code": "other", "text": "Box crushed"}) == "Other: Box crushed"`;
    `reason_label({"code": "future_code"}) == "future_code"`; `reason_label(None) == ""`;
    `reason_label("cancelled") == ""`.
- [ ] **Step 2: Run** `python -m pytest tests/test_skip_reasons.py`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the module with the signatures above. Import `_` and `N_` from `shared.i18n`. Use no
  Qt and no pandas.
- [ ] **Step 4: Add to `locales/bg.json`:** `"Missing SKU": "Липсващ SKU"`, `"Cancelled order": "Отказана поръчка"`,
  `"Reprioritised": "Преприоритизирана"`, `"Out of stock": "Няма наличност"`, `"Damaged item": "Повреден артикул"`,
  `"Other": "Друго"`, `"Other: {text}": "Друго: {text}"`. Skip any key that already exists, and keep the file sorted.
- [ ] **Step 5: Run** `python -m pytest tests/test_skip_reasons.py tests/test_i18n_catalogue.py`. Expected: PASS.
- [ ] **Step 6: Commit** with the message `feat(skip): fixed list of skip reasons`.

### Task 2: `PackerLogic.skip_order` needs and saves a reason

**Files:**
- Modify: `packing_tool/packer_logic.py`. That means `skip_order` (`:1247-1260`),
  `_unskip_current_order_if_needed` (`:1262-1266`), state init and load wherever `skipped_orders_timing` appears
  (`:230-231`, `:392`, `:526-527`, `:560`), `_build_state_dict` (`:647-648`), the list refresh (`:1680`) and
  `generate_session_summary`'s skipped list (`:1828-1832`).
- Modify (callers now pass a reason, e.g. `skip_order("cancelled")`): `tests/test_packer_logic_scanning.py`
  (`:288, 306, 314, 324, 352, 414`) and `tests/audit/test_01_data_metrics.py` (`:90, 113`).
- Create: `tests/test_skip_order_reason.py`

**Interfaces:**
- Consumes: `clean_reason` (Task 1).
- Produces:
  - `PackerLogic.skip_order(reason: str, text: str = "") -> None`. It raises `ValueError` (from `clean_reason`)
    before any state change.
  - `session_packing_state["skipped_orders_reasons"]: dict[str, dict]`, which `packing_state.json` saves under the
    same top-level key.
  - Each entry of `generate_session_summary()["skipped_orders"]` gains `"reason": dict | None`.

- [ ] **Step 1: Write the failing tests** in `tests/test_skip_order_reason.py`. Use the `loaded_logic` fixture
  from `tests/conftest.py`, the same way `tests/test_packer_logic_scanning.py:286` does, and orders `ORDER-001` and
  SKU `SKU-AAA` as there.
  - `test_skip_without_a_valid_reason_is_refused`: open `ORDER-001` and scan once. Each of `skip_order()` (a
    `TypeError` is acceptable here), `skip_order("nope")` and `skip_order("other", " ")` raises. After each,
    `current_order_number == "ORDER-001"`, `"ORDER-001" not in skipped_orders`, and
    `"ORDER-001" not in session_packing_state.get("skipped_orders_reasons", {})`.
  - `test_a_skip_saves_its_reason`: `skip_order("other", "  Box crushed ")`. Then
    `session_packing_state["skipped_orders_reasons"]["ORDER-001"] == {"code": "other", "text": "Box crushed"}`.
  - `test_the_reason_survives_a_reload`: skip with `"missing_sku"` and wait for the async save. Find how the
    existing persistence tests in `tests/test_packer_logic_state_persistence.py` wait or flush, and do the same.
    Then build a new `PackerLogic` on the same work dir (the same factory pattern as that file) and assert that
    the reason is restored. Also assert that `packing_state.json` on disk has
    `skipped_orders_reasons == {"ORDER-001": {"code": "missing_sku", "text": ""}}`.
  - `test_the_summary_carries_the_reason`: after a skip with `"cancelled"`, the `generate_session_summary()`
    entry for `ORDER-001` has `reason == {"code": "cancelled", "text": ""}`.
  - `test_a_legacy_state_has_no_reasons`: write a `packing_state.json` without the key (copy the shape the
    persistence tests use) with `skipped_orders: ["ORDER-001"]`, then load it. Assert
    `session_packing_state["skipped_orders_reasons"] == {}` and summary entry `reason is None`.
  - `test_a_second_skip_replaces_the_reason`: skip with `"cancelled"`, reopen, skip with `"damaged"`. The
    reason's code is `"damaged"`.
  - `test_completing_a_skipped_order_drops_its_reason`: skip with a reason, reopen, and scan until the order
    completes. The order is gone from `skipped_orders_reasons`.
- [ ] **Step 2: Run** `python -m pytest tests/test_skip_order_reason.py`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `skip_order` calls `clean_reason` first, then does today's work, and stores the reason under
    `setdefault('skipped_orders_reasons', {})[order_num]`.
  - `_unskip_current_order_if_needed` also pops the reason.
  - Init and load default to `{}`.
  - `_build_state_dict` writes `dict(...)`.
  - The list refresh (`:1680`) keeps only reasons whose order is still in `skipped_orders`.
  - The summary entry gets `"reason": reasons.get(num)`.
- [ ] **Step 4: Update the existing callers** listed under Files to pass `"cancelled"`.
- [ ] **Step 5: Run** `python -m pytest tests/test_skip_order_reason.py tests/test_packer_logic_scanning.py
  tests/audit tests/test_packer_logic_state_persistence.py`. Expected: PASS.
- [ ] **Step 6: Commit** with the message `feat(skip): skip_order requires and saves a reason`.

### Task 3: Session details shows the reason

**Files:**
- Modify: `packing_tool/session_details.py`. In `partial_summary`, both `skipped_orders` builders (`:81-82` and
  `:130-132`) add `"reason": packing_state.get("skipped_orders_reasons", {}).get(n)`.
- Modify: `gui/sessions_payload.py`. The `_order_rows` state fallback (`:678-684`) adds
  `"reason": (state.get("skipped_orders_reasons") or {}).get(number)`. `_skipped_order` (`:646-658`) builds
  `flags` as `[_flag(_("Skipped"), "warning")]`, plus `_flag(label, "neutral")` when
  `label := reason_label(skip.get("reason"))` is non-empty.
- Test: `tests/test_session_details.py`, `tests/test_session_details_payload.py`

**Interfaces:**
- Consumes: `reason_label` (Task 1). The summary and state shapes come from Task 2.

- [ ] **Step 1: Write the failing tests.**
  - In `tests/test_session_details.py`: `test_a_partial_summary_carries_skip_reasons`. Call `partial_summary` on a
    packing state with `skipped_orders: ["A", "B"]` and `skipped_orders_reasons: {"A": {"code": "cancelled",
    "text": ""}}`. Its `skipped_orders` reasons are `[{"code": "cancelled", "text": ""}, None]`. Cover the
    no-completed-orders branch (`:66-84`) as well, if it is reachable with skipped orders; read the function first.
  - In `tests/test_session_details_payload.py`, next to `test_a_skipped_order_has_no_items` (`:288`) and using the
    same `ready()`/`details()` helpers:
    - `test_a_skipped_order_shows_its_reason`: a summary skipped entry with
      `reason={"code": "other", "text": "Box crushed"}`. The row's `flags` labels are
      `["Skipped", "Other: Box crushed"]` and the tones are `["warning", "neutral"]`.
    - `test_a_legacy_skip_shows_only_skipped`: no `reason` key. The flags labels are `["Skipped"]`.
    - `test_the_state_fallback_carries_the_reason`: no summary skipped list, and the state has
      `skipped_orders_reasons`. The flag appears.
- [ ] **Step 2: Run** `python -m pytest tests/test_session_details.py tests/test_session_details_payload.py`.
  Expected: the new tests FAIL.
- [ ] **Step 3: Implement** as listed under Files.
- [ ] **Step 4: Run** the same command, plus `tests/test_sessions_payload.py`. Expected: PASS.
- [ ] **Step 5: Commit** with the message `feat(sessions): show the skip reason on skipped orders`.

### Task 4: The bridge and the in-page dialog

**Files:**
- Modify: `gui/packer_bridge.py`. Add the `skip` property, signals and slots beside `question` (`:323-339`,
  `:352`, `:406-410`, `:456-458`, `:501-503`).
- Modify: `gui/web/packer.html`. Add `#skip` after `#question` (`:91-100`).
- Modify: `gui/web/packer.js`. Add `renderSkip`, view state, `ACTIONS` (`:268-280`), `IDS` (`:293-303`), the
  signal hookup (`:327`), and an Escape listener.
- Modify: `gui/web/floor.css`. Add only `.skip-reasons`.
- Modify: `locales/bg.json`
- Test: `tests/test_packer_bridge.py`

**Interfaces:**
- Produces (on `PackerBridge`):
  - `skipChanged = Signal()`, `skipAnswered = Signal(str, str)`, `skipCancelled = Signal()`.
  - `skip = Property("QVariantMap", ..., notify=skipChanged)`. It is `{}` when the dialog is closed, otherwise
    `{"order": str, "reasons": [{"code", "label"}]}`.
  - `set_skip(payload: dict) -> None`, Python-facing, like `set_question`.
  - `@Slot(str, str) answerSkip(code, text)` emits `skipAnswered`. `@Slot() cancelSkip()` emits `skipCancelled`.
- Page contract:
  - `#skip.scrim[hidden]` > `section.dialog[role=dialog][aria-modal=true][aria-labelledby=skip-title]`.
  - `p.dialog-title#skip-title` holds `t("Skip order {order}?", {order})`.
  - A `p.dialog-text` span with `data-i18n` holds "Pick a reason. The order stays open to finish later."
  - `div.skip-reasons#skip-reasons[role=radiogroup]` holds one `button.radio-card[role=radio][type=button]
    [data-action=skipReason][data-code]` per reason, each containing `span.radio-mark` and
    `span.radio-card-title` (the label as sent).
  - `input.field#skip-text[maxlength=200][data-i18n-attr=placeholder][placeholder="What happened?"]` is hidden
    unless `other` is picked.
  - `.dialog-actions` holds `button.btn.secondary[data-action=skipCancel]` "Cancel" and
    `button.btn.primary#skip-yes[data-action=skipYes]` "Skip order", which is disabled until valid.

- [ ] **Step 1: Write the failing tests** in `tests/test_packer_bridge.py`, using the `page` fixture and the
  `_eval`/`_until_js` helpers and following `test_6f_the_question_shows_and_each_button_answers` (`:895`).
  `REASONS` is the six `{"code", "label"}` dicts in English.
  - `test_skip_dialog_shows_the_order_and_every_reason`: `bridge.set_skip({"order": "#1234", "reasons":
    REASONS})`. Then `#skip` is visible, the title is `"Skip order #1234?"`, the six `.radio-card` titles equal
    the labels, and `#skip-yes` is disabled.
  - `test_picking_a_reason_enables_skip_and_answers`: click `[data-code=cancelled]`. Its `aria-checked` is
    `"true"` and `#skip-yes` is enabled. Clicking it gives `skipAnswered` args `["cancelled", ""]`.
  - `test_other_needs_text`: click `[data-code=other]`. Then `#skip-text` is visible and `#skip-yes` is
    disabled. Set the value to `"  "` and dispatch `input`: still disabled. Set it to `"Box crushed"` and dispatch
    `input`: enabled. Clicking gives args `["other", "Box crushed"]`.
  - `test_enter_in_the_text_does_not_answer`: pick `other` and type text. Dispatch a `keydown` `Enter` on
    `#skip-text`. Use `qtbot.assertNotEmitted(bridge.skipAnswered, wait=300)`.
  - `test_cancel_and_escape_cancel`: clicking `skipCancel` emits `skipCancelled`. Dispatching a `keydown`
    `Escape` on `document` while it is open emits `skipCancelled`. After `set_skip({})`, `#skip` is hidden.
  - `test_reopening_starts_empty`: pick `other`, type text, `set_skip({})`, then `set_skip({...})` again. No card
    is checked, `#skip-text` is hidden with an empty value, and `#skip-yes` is disabled.
- [ ] **Step 2: Run** `python -m pytest tests/test_packer_bridge.py`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement the bridge.**
- [ ] **Step 4: Implement the page.**
  - JS state: `view.skipCode = ""`, `view.skipText = ""`, `view.skipOrder = ""`. In `renderSkip`, when
    `bridge.skip.order` differs from `view.skipOrder`, reset code and text and rebuild the cards. When the dialog
    opens, focus the first card.
  - Picking `other` shows and focuses `#skip-text`.
  - `skipYes` answers only if `code && (code !== "other" || text.trim())`, sending `code === "other" ? text : ""`.
  - The Escape listener on `document` calls `bridge.cancelSkip()` only when `!els.skip.hidden`.
  - Enter is handled nowhere.
  - CSS: `.skip-reasons { display: flex; flex-direction: column; gap: 8px; }`.
- [ ] **Step 5: Add to `locales/bg.json`:** `"Skip order {order}?": "Да се пропусне ли поръчка {order}?"`,
  `"Pick a reason. The order stays open to finish later.": "Изберете причина. Поръчката остава отворена и може да
  се довърши по-късно."`, `"What happened?": "Какво се случи?"`. `Skip order` and `Cancel` already exist.
- [ ] **Step 6: Run** `python -m pytest tests/test_packer_bridge.py tests/test_i18n_catalogue.py
  tests/test_style_literals_guard.py`. Expected: PASS.
- [ ] **Step 7: Commit** with the message `feat(packer): in-page skip reason dialog`.

### Task 5: The widget and MainWindow route the skip through the dialog

**Files:**
- Modify: `gui/packer_mode_widget.py`. This covers `skip_order_requested` (`:68`), the docstring (`:51`), the
  Skip button hookup (`:175`), `show_order` (`:396-408`), `clear_screen` (`:503-515`), `show_session_complete`
  (`:524-532`), `show_takeover` (`:554-564`), `_sync_scanner` (`:254-267`), and the bridge signal hookups
  (wherever `questionAnswered` is connected).
- Modify: `gui/main_window.py:2003-2012` (`_on_skip_order`).
- Modify: `tests/test_packer_mainwindow_seam.py:144-151` and `tests/audit/test_02_concurrency_sweep.py:293`, which
  now call `_on_skip_order("cancelled", "")`. The stub `skip_order` takes `(reason, text="")`.
- Test: `tests/test_packer_mode_widget.py`, `tests/test_packer_mainwindow_seam.py`
- Modify: `locales/bg.json`

**Interfaces:**
- Consumes: `reason_options`, `clean_reason` (Task 1); `PackerBridge.set_skip`, `skipAnswered`, `skipCancelled`
  (Task 4); `PackerLogic.skip_order(reason, text)` (Task 2).
- Produces: `PackerModeWidget.skip_order_requested = Signal(str, str)` with `(code, text)`, and
  `MainWindow._on_skip_order(code: str, text: str = "")`.

- [ ] **Step 1: Write the failing tests.**
  - In `tests/test_packer_mode_widget.py`, using the `widget` fixture, `ORDER` and `_off` as in `:187-215`:
    - `test_skip_asks_for_a_reason_and_turns_the_scanner_off`: `display_order(ORDER, [])` and connect a list to
      `skip_order_requested`. After `skip_order_button.click()`, nothing is emitted, `widget.bridge.skip["order"]`
      equals the order label shown for `ORDER`, `len(widget.bridge.skip["reasons"]) == 6`, and `_off(widget)` is
      true.
    - `test_a_reason_skips_and_gives_the_scanner_back`: after the click,
      `widget.bridge.answerSkip("other", "  Box crushed ")`. The emitted list is `[("other", "Box crushed")]`,
      `bridge.skip == {}`, and the scanner is enabled.
    - `test_cancelling_the_skip_sends_nothing`: `bridge.cancelSkip()`. Nothing is emitted, `skip == {}`, and the
      scanner is enabled.
    - `test_an_invalid_reason_keeps_the_dialog_open`: `answerSkip("other", " ")`. Nothing is emitted, and
      `skip` is still open.
    - `test_a_takeover_drops_the_skip_dialog`: open the dialog, `show_takeover("PC-2", "List 1")`, then
      `answerSkip("cancelled", "")`. Nothing is emitted and `skip == {}`. Do the same with
      `show_session_complete({"title": "t", "body": "b"})`.
  - In `tests/test_packer_mainwindow_seam.py`:
    - Update `test_a_skipped_order_is_published` to the new signature.
    - Add `test_a_skip_passes_its_reason`: the stub records `(reason, text)`, and
      `window._on_skip_order("cancelled", "")` records `("cancelled", "")`.
    - Add `test_a_refused_skip_skips_nothing`: the stub `skip_order` raises `ValueError`. `_on_skip_order("x",
      "")` does not raise and publishes nothing.
- [ ] **Step 2: Run** `python -m pytest tests/test_packer_mode_widget.py tests/test_packer_mainwindow_seam.py`.
  Expected: the new tests FAIL.
- [ ] **Step 3: Implement the widget.**
  - `self._order_number` is set in `show_order` and set to `""` in `clear_screen`. `self._skip: dict = {}`.
  - `_drop_skip()` clears `_skip` and calls `bridge.set_skip({})`. Call it in `show_order`, in `clear_screen`
    before the `_session_over` early return, in `show_session_complete` and in `show_takeover`.
  - `_on_skip_clicked` does nothing unless an order is open. Otherwise it sets `_skip = {"order":
    order_label(self._order_number), "reasons": reason_options()}`, then calls `set_skip` and `_sync_scanner`.
  - `_on_skip_answered(code, text)` does nothing if `_skip` is empty. It runs `clean_reason`; on `ValueError` it
    returns with the dialog left open. On success it calls `_drop_skip()` and `_sync_scanner()`, then emits
    `(cleaned["code"], cleaned["text"])`.
  - `_on_skip_cancelled` does nothing if `_skip` is empty; otherwise it drops the dialog and re-syncs.
  - `_sync_scanner`'s `off` also includes `bool(self._skip)`.
- [ ] **Step 4: Implement MainWindow.** `_on_skip_order(self, code: str, text: str = "")` calls
  `self.logic.skip_order(code, text)` inside `try`. On `ValueError`, call `self.packer_mode_widget.show_notification(
  _("Pick a reason to skip this order."), "status_error")` and return. The rest is unchanged. Add `"Pick a reason to
  skip this order.": "Изберете причина, за да пропуснете поръчката."` to `locales/bg.json`.
- [ ] **Step 5: Run** `python -m pytest tests/test_packer_mode_widget.py tests/test_packer_mainwindow_seam.py tests/audit
  tests/test_packer_bridge.py tests/test_i18n_catalogue.py`. Expected: PASS.
- [ ] **Step 6: Commit** with the message `feat(packer): Skip order asks for a reason first`.

### Task 6: Full gate and renders

**Files:**
- Create (do not commit): offscreen renders under `$CLAUDE_JOB_DIR/tmp` or `/tmp/<unique>`.

- [ ] **Step 1: Run** `python scripts/coverage_check.py`. Expected: the full suite passes, app ≥ 85%, and
  `gui/web/packer.js` ≥ 80%. If `packer.js` drops below 80%, add page tests in `tests/test_packer_bridge.py` for
  the uncovered `renderSkip` branches.
- [ ] **Step 2: Render the dialog** in both themes at 1366×768. Use `QT_QPA_PLATFORM=offscreen` and the
  `page` fixture's setup (mount the packer page and `bridge.set_skip(...)` with `other` picked), then grab the view
  to a PNG. Look at it. Check that all six cards and the text field fit without scrolling, that both themes are
  readable, and that a long "Other" badge in Session details does not break the row. Only if it does, add an
  ellipsis with the full text in `title` in `gui/web/app.js` `flagBadges` and a test for it.
- [ ] **Step 3:** Run `/usr/bin/git status`. Commit any fix from Step 2 with the message
  `fix(packer): skip dialog render fixes`.
- [ ] **Step 4: Note for the PR** (Stage C writes the body):
  - The extra reasons (Out of stock, Damaged item, Other) are for the owner to approve.
  - Fulfilment reads only `session_info.json → packing_progress`, so it is unchanged and does not show the reasons.
  - Windows-only checks with a real scanner: (a) a scan while the dialog is open neither skips nor reaches the
    scanner field; (b) a scan into the Other field types text but does not submit; (c) after a skip or cancel, the
    scanner field has focus again.
