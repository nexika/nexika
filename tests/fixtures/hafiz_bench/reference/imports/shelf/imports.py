"""Importing a supplier's arrivals (reference solution for the benchmark's hidden checks)."""

import csv


def to_cents(price):
    euros, _, cents = price.strip().partition(".")
    return int(euros) * 100 + int((cents + "00")[:2])


def read_arrivals(path):
    with open(path, encoding="utf-8", newline="") as handle:
        return [{"isbn": row["isbn"].replace("-", ""), "title": row["title"], "author": row["author"],
                 "year": int(row["year"]), "price_cents": to_cents(row["price"])}
                for row in csv.DictReader(handle)]


def merge(books, arrivals):
    known = {book["isbn"] for book in books}
    merged = list(books)
    for book in arrivals:
        if book["isbn"] not in known:
            merged.append(book)
            known.add(book["isbn"])
    return merged


def check_isbn(isbn):
    digits = isbn.replace("-", "")
    if len(digits) != 13 or not digits.isdigit():
        return False
    total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    return (10 - total % 10) % 10 == int(digits[12])
