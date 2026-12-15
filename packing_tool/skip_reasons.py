"""The fixed list of reasons an order can be skipped for. No Qt, no pandas.

Spec: docs/superpowers/specs/2026-12-15-skip-order-reason-design.md
"""

from shared.i18n import N_, _

OTHER = "other"
MAX_TEXT = 200

# (code, label). The codes are stored in session files: never rename one.
SKIP_REASONS: tuple[tuple[str, str], ...] = (
    ("missing_sku", N_("Missing SKU")),
    ("cancelled", N_("Cancelled order")),
    ("reprioritised", N_("Reprioritised")),
    ("out_of_stock", N_("Out of stock")),
    ("damaged", N_("Damaged item")),
    (OTHER, N_("Other")),
)

_LABELS = dict(SKIP_REASONS)


def clean_reason(code: str, text: str = "") -> dict[str, str]:
    """Validate a skip reason and return what gets stored. Raises ValueError."""
    if code not in _LABELS:
        raise ValueError(f"unknown skip reason: {code!r}")
    if code != OTHER:
        return {"code": code, "text": ""}
    cleaned = (text or "").strip()[:MAX_TEXT]
    if not cleaned:
        raise ValueError("skip reason 'other' needs text")
    return {"code": code, "text": cleaned}


def reason_options() -> list[dict[str, str]]:
    return [{"code": code, "label": _(label)} for code, label in SKIP_REASONS]


def reason_label(reason: object) -> str:
    """The text to show for a stored reason. Empty for a legacy skip."""
    if not isinstance(reason, dict) or "code" not in reason:
        return ""
    code = reason["code"]
    if code == OTHER:
        # .format, not _(..., text=): _ takes its message as "text" too.
        return _("Other: {text}").format(text=reason.get("text", ""))
    if isinstance(code, str) and code in _LABELS:  # a hand-edited file may hold anything
        return _(_LABELS[code])
    return str(code)
