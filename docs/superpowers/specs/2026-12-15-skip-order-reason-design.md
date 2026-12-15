# Skip order needs a reason — design

Task: "Block partial packs in Packer unless the packer gives a reason" (dev-runner run 141, branch
`dr/59-block-partial-packs-in-packer-unless-the`). No mockup covers this; the dialog reuses the Force confirm
dialog's frame (frame 6f) and kit components, as listed below.

## What the code does today (premise check)

- **Nothing completes an order with unscanned items.** `state = "partial"` in `gui/packer_bridge.py:65` and `:197`
  is the badge on one item row or one SKU roll-up row, never an order state. An order completes only when every
  line is packed (`packer_logic.py:1170-1190`). Scanning another order while one is open is refused ("Finish or
  skip {order} first", `main_window.py:1881`).
- The packer's only way to leave a part-scanned order and move on is **Skip order**: the Qt button
  `packer_mode_widget.py:172-176` → `MainWindow._on_skip_order` (`main_window.py:2003`) →
  `PackerLogic.skip_order()` (`packer_logic.py:1247`). It parks the order with no confirmation and no reason:
  the number goes into `skipped_orders`, the time into `skipped_orders_timing`, and the scanned lines stay in
  `in_progress`, so a later scan of that order resumes it. A skipped order leaves `skipped_orders` only when it is
  completed (`_unskip_current_order_if_needed`, `:1262`).
- **Force confirm** (lines of 6+ units) counts the rest of one line as packed. Leaving Packer Mode or ending the
  session also parks the open order, but it stays in progress and is not a skip.

## Owner decisions (run 141, question 103)

1. **Every Skip order needs a reason.** That applies even when nothing was scanned, because "Cancelled order" and
   "Reprioritised" apply to untouched orders too. If no reason is given, the order is not skipped.
2. **Force confirm stays as it is.**
3. The extra reasons below are proposed here. The owner approves the list in the PR.
4. No supervisor PIN.

## Goals

- Skip order opens an in-page dialog that asks for a reason. The scanner is off while it is open. The skip happens
  only after a valid reason is picked.
- `PackerLogic.skip_order` itself refuses a skip without a valid reason, so no caller can get around the rule.
- The reason (code, plus free text for "Other") is saved with the session and shown on the skipped order's row in
  Session details.
- Old sessions still load and display. A skipped order with no saved reason is a **legacy skip** and shows exactly
  as it does today.

## Non-goals

- Force confirm, Exit packing and End session are unchanged (the owner's decision, and they do not skip).
- Fulfilment is unchanged. It reads only `session_info.json → packing_progress` (status, timestamps and a list of
  order-number strings, `shopify_tool/packed_orders.py:44-139`, `session_lifecycle.py`). It never reads
  `packing_state.json` or `session_summary.json`, so it neither sees nor breaks on the reason. Report this in the
  PR. Showing the reasons in Fulfilment would be a separate task.
- Reasons cannot be edited after the skip. Skipping the same order again replaces its reason.
- No keyboard number shortcuts for the reasons (YAGNI; the Skip button is already a mouse action).
- No change to `shared/`.

## The reasons

The list is fixed and ordered. The stored **code** is a stable English identifier; the label is translated when
shown.

| code | English | Bulgarian | note |
|---|---|---|---|
| `missing_sku` | Missing SKU | Липсващ SKU | owner's |
| `cancelled` | Cancelled order | Отказана поръчка | owner's |
| `reprioritised` | Reprioritised | Преприоритизирана | owner's |
| `out_of_stock` | Out of stock | Няма наличност | proposed extra |
| `damaged` | Damaged item | Повреден артикул | proposed extra |
| `other` | Other | Друго | proposed extra; free text required |

"Other" requires text. The text is stripped, must be non-empty, and is capped at 200 characters: the text prompt sets
`maxLength`, and the logic truncates after stripping.

These live in one new module, **`packing_tool/skip_reasons.py`** (its users are the logic, the widget and
`gui/sessions_payload.py`, which must not import `packer_logic` and its pandas). Its contents:

- `SKIP_REASONS`: an ordered tuple of `(code, N_(label))`.
- `OTHER = "other"`, `MAX_TEXT = 200`.
- `clean_reason(code, text) -> dict`: returns `{"code": code, "text": text}`, where `text` is the stripped,
  truncated text for `other` and `""` for every other code. It raises `ValueError` for an unknown code, or for
  `other` with blank text.
- `reason_options() -> list[dict]`: `[{"code", "label"}]` with `_()`-translated labels, for the page.
- `reason_label(reason) -> str`: the display text for a stored reason dict. `_(label)`; for `other`,
  `_("Other: {text}", text=...)`; for an unknown code (data from a future version), the raw code; for `None` or a
  non-dict, `""`.

## Data (backwards-compatible, no version bump)

The `"version": "1.3.0"` strings stay as they are: `shared/metadata_utils.load_session_summary` rejects any other
version. Every addition is a new key, and every reader uses `.get` with a default.

- **`packing_state.json`** (`_build_state_dict`, `packer_logic.py:583-651`) gets a new top-level key
  `"skipped_orders_reasons": {order_number: {"code": str, "text": str}}`, which the logic keeps in
  `session_packing_state['skipped_orders_reasons']`. Wherever `skipped_orders_timing` is initialised or loaded
  (`:230-231`, `:392`, `:526-527`, `:560`), add it with a default of `{}`. `skip_order` sets the entry and
  `_unskip_current_order_if_needed` pops it. When the session's list is refreshed (`:1680`), filter it to orders
  still in `skipped_orders`.
- **`session_summary.json`** (`generate_session_summary`, `:1824-1828`): each `skipped_orders` entry gains
  `"reason": {"code", "text"}`, or `None` when none is recorded (a legacy skip).
- **`packing_tool/session_details.py` `partial_summary`** (`:59-134`) builds `skipped_orders` entries the same way
  from `packing_state.get("skipped_orders_reasons", {})`, in both of its branches (`:81-82` and `:130-132`).
- **`gui/sessions_payload.py` `_order_rows`** state fallback (`:678-684`) carries `"reason"` the same way.

## Logic

`PackerLogic.skip_order(reason: str, text: str = "") -> None`

- No open order: return, as today.
- Otherwise call `clean_reason(reason, text)` **before any state change**. A `ValueError` propagates, so the order
  stays open and nothing is saved.
- On success, do today's work and also store the cleaned reason under `skipped_orders_reasons[order]`.

Every existing call site passes a reason. The test callers to update are `tests/test_packer_logic_scanning.py`
(`:288, 306, 314, 324, 352, 414`), `tests/audit/test_01_data_metrics.py` (`:90, 113`), and
`tests/test_packer_mainwindow_seam.py:150` and `tests/audit/test_02_concurrency_sweep.py:293`, which call
`window._on_skip_order()`.

## Packer Mode flow

1. **Skip order** (Qt button) no longer emits the skip directly. It calls `PackerModeWidget._on_skip_clicked`,
   which, while an order is open, sets `self._skip = {"order": order_label(current order), "reasons":
   reason_options()}`, pushes it with `bridge.set_skip(...)`, and calls `_sync_scanner()`.
   - `_sync_scanner` counts an open skip dialog as "off", like `self._question`. The scanner field and the Skip
     button are disabled while the dialog is open.
   - The order number: the widget has no attribute for it today. `show_order` already derives `order_number`
     from `items[0]` (`gui/packer_mode_widget.py:404-408`). Store it as `self._order_number` there and reset it to
     `""` in `clear_screen`. (My call: the widget owns what the dialog shows.)
2. **`PackerBridge`** gains:
   - the property `skip` (`QVariantMap`, notify `skipChanged`), which is `{}` when closed;
   - `set_skip(payload)`, the Python-facing setter;
   - the slots `answerSkip(str code, str text)`, which emits `skipAnswered(str, str)`, and `cancelSkip()`, which
     emits `skipCancelled()`.

   These mirror `question`, `set_question` and `answerQuestion` (`packer_bridge.py:406-410, 456-458, 501-503`).
3. **The widget handles the answer.** On `skipAnswered(code, text)`: run `clean_reason`. If it raises, keep the
   dialog open; the page never sends an invalid answer, so this is a guard only. On success: clear `_skip`, call
   `bridge.set_skip({})`, call `_sync_scanner()`, and emit `skip_order_requested(code, cleaned_text)`. On
   `skipCancelled`: clear `_skip`, re-sync, and do not skip.
   - **Signal change:** `skip_order_requested = Signal(str, str)`.
4. **`MainWindow._on_skip_order(code: str, text: str)`** passes the reason to `logic.skip_order(code, text)` and
   otherwise behaves as today (history `[SKIPPED]`, `clear_screen`, publish progress). If a `ValueError` reaches
   it, it shows a `status_error` notification and does not skip. That path is unreachable from the page and is
   covered by a test only.
5. **Dropping the dialog.** A helper `_drop_skip()` clears `_skip` and calls `bridge.set_skip({})`. Call it
   everywhere `_question` is reset: `show_order` (`:397`), `clear_screen` (`:513`; note that `clear_screen`
   returns early when `_session_over` is set), `show_session_complete` (`:524`, which does not reset `_question`
   today) and `show_takeover` (`:561`). A dropped dialog never skips. `_on_skip_answered` and
   `_on_skip_cancelled` do nothing when `_skip` is empty, so a late answer after a takeover cannot reach
   `skip_order`.

## The dialog (`gui/web/packer.html`, `packer.js`, `floor.css`)

Reused: the `.scrim` and `.dialog` frame of `#question` (`packer.html:91-100`, `floor.css:48-86`), kit
`.radio-card`, `.radio-mark` and `.radio-card-title` (`shared/web/kit.css:518-559`), kit `.field` for the text,
and kit `.btn.secondary` / `.btn.primary`. The only new CSS is a gap-8 vertical stack for the reasons
(`.skip-reasons`), written with existing tokens only.

**Built differently from this section (owner decision, run 144).** An `<input id="skip-text">` on the page broke
the scanner invariant guard (ADR 0001: the Packer view never takes the keyboard). The page dialog has no text
field. Picking Other and pressing Skip order opens `OtherReasonDialog` (`gui/packer_mode_widget.py`), a Qt
`QInputDialog` with `maxLength` 200 where only the OK button accepts: Return and Enter do nothing, so a stray
wedge scan types into the field but never submits (ADR 0004's hazard). Cancel, or OK with blank text, leaves the
page dialog open. Because the view never has the keyboard, the page's Escape listener and first-reason focus only
matter if that changes; Cancel is a click.

```
┌ Skip order #1234? ─────────────────────────────┐
│ Pick a reason. The order stays open to finish   │
│ later.                                          │
│ ( ) Missing SKU                                 │
│ ( ) Cancelled order                             │
│ ( ) Reprioritised                               │
│ ( ) Out of stock                                │
│ ( ) Damaged item                                │
│ (•) Other                                       │
│ [ What happened?                          ]     │  ← only when Other is picked
│                       [Cancel] [Skip order]     │  ← Skip order disabled until valid
└─────────────────────────────────────────────────┘
```

- Markup: `<div class="scrim" id="skip" hidden><section class="dialog" role="dialog" aria-modal="true"
  aria-labelledby="skip-title">`. The title is `t("Skip order {order}?", {order})`, rendered in JS. The body text
  is a `data-i18n` span. `<div class="skip-reasons" id="skip-reasons" role="radiogroup">` is filled in JS: one
  `<button type="button" class="radio-card" role="radio" aria-checked data-action="skipReason"
  data-code="...">` per reason, each holding a `.radio-mark` and a `.radio-card-title` with the bridge's label (it
  arrives already translated, so no `t()`). Then `<input class="field" id="skip-text" maxlength="200"
  data-i18n-attr="placeholder" placeholder="What happened?">` (the kit translates it: `shared/web/page.js:50-54`),
  hidden unless `other` is picked. Then `.dialog-actions` with `Cancel`
  (`data-action="skipCancel"`) and `Skip order` (`data-action="skipYes"`, `.btn.primary`). Skip order is
  `.primary`, not `.critical`, because a skip can be undone by scanning the order again.
- JS state: `view.skipCode` and `view.skipText`. Both reset whenever the dialog opens, meaning when
  `bridge.skip.order` changes from empty to set. `skipValid()` is true when a code is picked and, if that code is
  `other`, the trimmed text is non-empty. `skipYes` calls `bridge.answerSkip(code, code === "other" ? text : "")`
  only when valid. `skipCancel` and Escape (while the dialog is open) call `bridge.cancelSkip()`. `packer.js` has
  no key handling today, so Escape needs a new `document` `keydown` listener that acts only while `#skip` is
  visible.
- **Enter in the text field does nothing.** The real scanner is a keyboard wedge, and a stray scan ending in
  Enter must not submit a skip.
- Focus: when the dialog opens, focus goes to the first reason. Picking `other` focuses the text field. Picking
  any other reason leaves focus on it.
- Wiring: render in a new `renderSkip()` connected to `bridge.skipChanged`, the same way as `renderQuestion`
  (`packer.js:247-258, 327`). New `ACTIONS` entries: `skipReason`, `skipYes`, `skipCancel`. New `IDS` entries.
  The text field's `input` event re-renders the Skip button's disabled state.
- Theme: tokens only. Both themes come from the existing scrim and kit classes.

## Session details (`gui/sessions_payload.py` `_skipped_order`, `:646-658`)

A skipped row's `flags` becomes `[Skipped (warning)]`, plus `_flag(reason_label(reason), "neutral")` when
`reason_label` is non-empty. A legacy skip keeps exactly today's single flag. `gui/web/app.js` needs no change:
`flagBadges` already renders every flag. A long "Other" text in the badge is the builder's call: truncate with
CSS ellipsis and put the full text in `title`, only if the render shows it overflowing.

## Strings (`locales/bg.json`, keys sorted, `indent=2`)

`Missing SKU` / `Липсващ SKU`; `Cancelled order` / `Отказана поръчка`; `Reprioritised` / `Преприоритизирана`;
`Out of stock` / `Няма наличност`; `Damaged item` / `Повреден артикул`; `Other` / `Друго`; `Other: {text}` /
`Друго: {text}`; `Skip order {order}?` / `Да се пропусне ли поръчка {order}?`; `Pick a reason. The order stays
open to finish later.` / `Изберете причина. Поръчката остава отворена и може да се довърши по-късно.`;
`What happened?` / `Какво се случи?`. `Skip order` and `Cancel` already exist (`locales/bg.json:28, :304`). Python labels
use `N_()` in `SKIP_REASONS` and `_()` at display. JS strings use `t("...")` literals so that the catalogue guard
finds them.

## Tests (the pinned seams)

- **Logic** (`tests/test_skip_order_reason.py`, new): `skip_order` without a valid reason raises, and the order stays
  current, is not in `skipped_orders`, and nothing changes on disk. This covers an unknown code, `other` with blank
  text, and a missing argument. With a reason, the skip persists to `packing_state.json`
  (`skipped_orders_reasons`), survives a reload into a new `PackerLogic`, and appears in
  `generate_session_summary()['skipped_orders'][i]['reason']`. `other` text is stripped and capped at 200
  characters. A reload of a legacy state file without the key gives `{}`, and its summary entry has
  `reason: None`. Completing a previously skipped order drops its reason. Plus `clean_reason` and `reason_label`
  unit cases.
- **Bridge and page** (`tests/test_packer_bridge.py`, with the existing `page` fixture and `_eval`/`_until_js`
  helpers): `set_skip(...)` shows `#skip` with one radio per reason. Skip order is disabled until a reason is
  picked. Picking `other` shows the text field, and Skip order stays disabled until text is typed. Pressing Enter
  in the field does not answer. Skip order emits `skipAnswered(code, text)`. Cancel and Escape emit
  `skipCancelled`. `set_skip({})` hides the dialog. These keep `gui/web/packer.js` at 80% or more under
  `scripts/coverage_check.py`.
- **Widget** (`tests/test_packer_mode_widget.py`): Skip order opens the dialog (the bridge `skip` is non-empty)
  and turns the scanner off. An answer emits `skip_order_requested(code, text)` and turns the scanner back on. A
  cancel emits nothing. An invalid answer keeps the dialog open.
- **MainWindow seam** (`tests/test_packer_mainwindow_seam.py`): `_on_skip_order("cancelled", "")` skips with the
  reason. A bad reason does not skip.
- **Session details** (`tests/test_session_details.py`, `tests/test_session_details_payload.py`):
  `partial_summary` carries `reason`; a skipped row shows the reason flag; a legacy skip shows only "Skipped".
- `tests/test_i18n_catalogue.py` passes.
- Gate: `python scripts/coverage_check.py` (app ≥ 85%, each `gui/web/*.js` ≥ 80%).

## Windows-only checks (flag in the PR)

With a real scanner: (a) a scan while the dialog is open does not reach the scanner field and does not skip;
(b) a scan while the "Other" field has focus types into the field but does not submit, and the packer can clear
it; (c) after the skip or a cancel, the scanner field has focus again.

## Left to the builder

- Whether the order label for the dialog comes from the widget or is passed in by `MainWindow`.
- The exact `.skip-reasons` CSS and any badge truncation, decided after rendering both themes offscreen at
  1366×768.
