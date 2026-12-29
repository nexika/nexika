"""The shelf command, with report (reference solution)."""

import argparse
import sys

from .catalog import load_catalog
from .money import format_price
from .report import by_author, by_decade, catalog_value


def cmd_list(args):
    books = load_catalog(args.catalog)
    if not books:
        print("no books")
        return 0
    width = max(len(book["title"]) for book in books)
    for book in books:
        price = format_price(book["price_cents"])
        print(f"{book['title']:<{width}}  {book['author']} ({book['year']})  {price}")
    return 0


def cmd_report(args):
    books = load_catalog(args.catalog)
    for decade, count in sorted(by_decade(books).items(), reverse=True):
        print(f"{decade}s  {count}")
    print(f"value  {format_price(catalog_value(books))}")
    if args.authors:
        for author, count in sorted(by_author(books).items(), key=lambda item: (-item[1], item[0])):
            print(f"{author}  {count}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="shelf")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("catalog")
    listing.set_defaults(handler=cmd_list)
    report = commands.add_parser("report")
    report.add_argument("catalog")
    report.add_argument("--authors", action="store_true")
    report.set_defaults(handler=cmd_report)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
