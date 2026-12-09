"""Human-readable number formatting shared by insights, chat answers and reports."""


def fmt_number(v, fmt: str = "number") -> str:
    if v is None:
        return "n/a"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return str(v)
    if fmt == "percent":
        return f"{x:,.1f}%"
    if fmt == "ratio":
        return f"{x * 100:,.1f}%"
    if fmt == "integer":
        return f"{x:,.0f}"
    if fmt == "currency":
        return f"{x:,.2f}" if abs(x) < 1000 else f"{x:,.0f}"
    if abs(x) >= 1000:
        return f"{x:,.0f}"
    if x == int(x):
        return f"{int(x)}"
    return f"{x:,.2f}"
