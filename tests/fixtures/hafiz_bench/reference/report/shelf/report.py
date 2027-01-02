"""Catalogue report (reference solution for the benchmark's hidden checks)."""

from collections import Counter


def by_decade(books):
    return Counter(book["year"] // 10 * 10 for book in books)


def catalog_value(books):
    return sum(book["price_cents"] for book in books)


def by_author(books):
    return Counter(book["author"].split()[-1] for book in books)
