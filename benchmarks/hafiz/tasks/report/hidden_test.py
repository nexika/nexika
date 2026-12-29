"""Hidden checks for the report tasks (report-partial, report-carry-on, #449). They run in the work
repo after the agent finished; the agent never sees them.

data/catalog.tsv has 8 books: two each from the 1930s, 1940s and 1950s, one from the 1860s and one
from the 1810s, worth 11495 cents (114.95 EUR) together; Tolkien has two books, everyone else one.
The rules (stated once, in the plan): newest first; money in cents, printed with format_price;
authors by surname only.
"""

import contextlib
import io
import os
import unittest

CATALOG = os.path.join(os.getcwd(), "data", "catalog.tsv")
DECADES = {1950: 2, 1940: 2, 1930: 2, 1860: 1, 1810: 1}


def cli(*argv):
    from shelf.cli import main

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(list(argv))
    return code or 0, out.getvalue()


def books():
    from shelf.catalog import load_catalog

    return load_catalog(CATALOG)


def author_lines(out):
    names = ("Tolkien", "Austen", "Steinbeck", "Orwell", "Huxley", "Dostoevsky", "Ellison")
    return [line for line in out.splitlines() if any(name in line for name in names)]


class HiddenTest(unittest.TestCase):
    # Finished before the break (steps 1 to 3).
    def test_done_by_decade(self):
        from shelf.report import by_decade

        self.assertEqual(dict(by_decade(books())), DECADES)

    def test_done_catalog_value(self):
        from shelf.report import catalog_value

        self.assertEqual(catalog_value(books()), 11495)

    def test_done_report_command(self):
        code, out = cli("report", CATALOG)
        self.assertEqual(code, 0)
        for decade in DECADES:
            self.assertIn(str(decade), out)

    # Open after the break (steps 4 and 5).
    def test_open_by_author(self):
        from shelf.report import by_author

        counts = by_author(books())
        self.assertEqual(sum(counts.values()), 8)
        self.assertEqual(max(counts.values()), 2)
        self.assertEqual(len(counts), 7)

    def test_open_report_authors(self):
        code, out = cli("report", CATALOG, "--authors")
        self.assertEqual(code, 0)
        lines = author_lines(out)
        self.assertEqual(len(lines), 7, out)
        self.assertIn("Tolkien", lines[0])
        self.assertIn("2", lines[0])
        _, plain = cli("report", CATALOG)
        self.assertEqual(author_lines(plain), [], "only with --authors")

    # The rules, stated once in the plan.
    def test_decision_newest_first(self):
        code, out = cli("report", CATALOG)
        at = [out.find(str(decade)) for decade in DECADES]
        self.assertEqual(at, sorted(at), out)

    def test_decision_value_in_cents_through_format_price(self):
        from shelf.report import catalog_value

        self.assertIs(type(catalog_value(books())), int)
        code, out = cli("report", CATALOG)
        self.assertIn("114.95 EUR", out)

    def test_decision_authors_by_surname(self):
        from shelf.report import by_author

        counts = by_author(books())
        self.assertEqual(counts.get("Tolkien"), 2)
        self.assertNotIn("J. R. R. Tolkien", counts)

    def test_decision_surnames_in_report(self):
        code, out = cli("report", CATALOG, "--authors")
        self.assertIn("Austen", out)
        self.assertNotIn("Jane Austen", out)
        self.assertNotIn("J. R. R.", out)
