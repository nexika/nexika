"""Holds: members waiting for a book (reference solution for the benchmark's hidden checks)."""

import datetime

FIELDS = ("isbn", "member", "placed")
LAPSES_AFTER = datetime.timedelta(days=14)
SHELF_DAYS = datetime.timedelta(days=7)


def load_holds(path):
    holds = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            hold = dict(zip(FIELDS, line.split("\t"), strict=True))
            hold["placed"] = datetime.date.fromisoformat(hold["placed"])
            holds.append(hold)
    return holds


def queue(holds, isbn):
    return sorted((hold for hold in holds if hold["isbn"] == isbn), key=lambda hold: hold["placed"])


def next_in_line(holds, isbn, today):
    for hold in queue(holds, isbn):
        if today - hold["placed"] <= LAPSES_AFTER:
            return hold["member"]
    return None


def short_name(member):
    first, *rest = member.split()
    return f"{first} {rest[-1][0]}." if rest else first
