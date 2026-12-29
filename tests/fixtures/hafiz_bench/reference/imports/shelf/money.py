"""Prices are kept in cents."""


def format_price(cents, currency="EUR"):
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d} {currency}"
