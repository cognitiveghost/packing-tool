"""Numbers as the screen shows them: `1,234` in English, `1234` in Bulgarian.

Bulgarian groups only from five digits (CLDR minimumGroupingDigits = 2), with a
no-break space, and uses a comma for the decimal point. Exports do not use this.
"""

from shared.i18n import language

NBSP = " "


def fmt_number(value: float | int, decimals: int = 0) -> str:
    if language() != "bg":
        return f"{value:,.{decimals}f}"
    sign = "-" if value < 0 else ""
    whole, _sep, frac = f"{abs(value):.{decimals}f}".partition(".")
    if len(whole) >= 5:
        whole = f"{int(whole):,}".replace(",", NBSP)
    return sign + whole + (f",{frac}" if frac else "")
