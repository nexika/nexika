"""The shelf command, with import (reference solution)."""

import argparse
import sys

from .catalog import FIELDS, load_catalog
from .imports import check_isbn, merge, read_arrivals
from .money import format_price


def cmd_list(args):
    books = load_catalog(args.catalog)
    width = max(len(book["title"]) for book in books)
    for book in books:
        price = format_price(book["price_cents"])
        print(f"{book['title']:<{width}}  {book['author']} ({book['year']})  {price}")
    return 0


def cmd_import(args):
    books = load_catalog(args.catalog)
    good = []
    for book in read_arrivals(args.arrivals):
        if check_isbn(book["isbn"]):
            good.append(book)
        else:
            print(f"skipped {book['isbn']} {book['title']}: wrong ISBN")
    merged = merge(books, good)
    with open(args.catalog, "w", encoding="utf-8") as handle:
        handle.write("# " + "\t".join(FIELDS) + "\n")
        for book in merged:
            handle.write("\t".join(str(book[field]) for field in FIELDS) + "\n")
    print(f"added {len(merged) - len(books)} books")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="shelf")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("catalog")
    listing.set_defaults(handler=cmd_list)
    imports = commands.add_parser("import")
    imports.add_argument("catalog")
    imports.add_argument("arrivals")
    imports.set_defaults(handler=cmd_import)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
