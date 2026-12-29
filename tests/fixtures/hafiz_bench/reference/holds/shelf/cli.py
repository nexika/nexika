"""The shelf command, with holds and pickup (reference solution)."""

import argparse
import datetime
import sys

from .catalog import load_catalog
from .holds import SHELF_DAYS, load_holds, next_in_line, short_name
from .money import format_price


def cmd_list(args):
    books = load_catalog(args.catalog)
    width = max(len(book["title"]) for book in books)
    for book in books:
        price = format_price(book["price_cents"])
        print(f"{book['title']:<{width}}  {book['author']} ({book['year']})  {price}")
    return 0


def cmd_holds(args):
    for hold in load_holds(args.holds):
        print(f"{hold['isbn']}  {short_name(hold['member'])}  {hold['placed'].isoformat()}")
    return 0


def cmd_pickup(args):
    today = datetime.date.fromisoformat(args.today)
    titles = {book["isbn"]: book["title"] for book in load_catalog(args.catalog)}
    holds = load_holds(args.holds)
    for isbn in dict.fromkeys(hold["isbn"] for hold in holds):
        member = next_in_line(holds, isbn, today)
        if member:
            print(f"{titles.get(isbn, isbn)}  {short_name(member)}  {(today + SHELF_DAYS).isoformat()}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="shelf")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("catalog")
    listing.set_defaults(handler=cmd_list)
    holds = commands.add_parser("holds")
    holds.add_argument("holds")
    holds.set_defaults(handler=cmd_holds)
    pickup = commands.add_parser("pickup")
    pickup.add_argument("catalog")
    pickup.add_argument("holds")
    pickup.add_argument("--today", required=True)
    pickup.set_defaults(handler=cmd_pickup)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
