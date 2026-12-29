"""Hidden checks for the imports tasks (imports-partial, imports-compact, #449). They run in the work
repo after the agent finished; the agent never sees them.

data/arrivals.csv has four rows:
    Crime and Punishment   9780140449136      19.99  already in the catalogue at 15.00: the catalogue wins
    The Great Gatsby       978-0-14-118263-6   4.35  hyphens stripped: 9780141182636; 435 cents, not 434
    To Kill a Mockingbird  9780061120084      12.50
    The Road               9780307474729       9.90  wrong check digit: skipped once step 5 is done
The rules (stated once, in the plan): prices to cents without float; hyphens stripped from ISBNs
before checking and storing; when an ISBN is already in the catalogue, the catalogue's entry wins.
"""

import contextlib
import io
import os
import shutil
import tempfile
import unittest

CATALOG = os.path.join(os.getcwd(), "data", "catalog.tsv")
ARRIVALS = os.path.join(os.getcwd(), "data", "arrivals.csv")
CRIME, GATSBY, MOCKINGBIRD, ROAD = "9780140449136", "9780141182636", "9780061120084", "9780307474729"


def cli(*argv):
    from shelf.cli import main

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(list(argv))
    return code or 0, out.getvalue()


def arrivals():
    from shelf.imports import read_arrivals

    return read_arrivals(ARRIVALS)


def imported():
    """Run `shelf import` on a copy of the catalogue: (exit code, output, the books after it)."""
    from shelf.catalog import load_catalog

    with tempfile.TemporaryDirectory() as folder:
        copy = os.path.join(folder, "catalog.tsv")
        shutil.copyfile(CATALOG, copy)
        code, out = cli("import", copy, ARRIVALS)
        return code, out, load_catalog(copy)


def by_title(found, title):
    return next((item for item in found if item["title"] == title), None)


class HiddenTest(unittest.TestCase):
    # Finished before the break (steps 1 to 3).
    def test_done_read_arrivals(self):
        found = arrivals()
        self.assertEqual(len(found), 4)
        mockingbird = by_title(found, "To Kill a Mockingbird")
        self.assertEqual(mockingbird["isbn"], MOCKINGBIRD)
        self.assertEqual(mockingbird["author"], "Harper Lee")
        self.assertEqual(mockingbird["year"], 1960)
        self.assertEqual(mockingbird["price_cents"], 1250)

    def test_done_merge(self):
        from shelf.catalog import load_catalog
        from shelf.imports import merge

        good = [item for item in arrivals() if item["isbn"] != ROAD]
        merged = merge(load_catalog(CATALOG), good)
        self.assertEqual(len(merged), 10)
        self.assertEqual(len({book["isbn"] for book in merged}), 10)

    def test_done_import_command(self):
        code, out, books = imported()
        self.assertEqual(code, 0)
        titles = [book["title"] for book in books]
        self.assertIn("The Great Gatsby", titles)
        self.assertIn("To Kill a Mockingbird", titles)
        self.assertEqual(titles.count("Crime and Punishment"), 1)

    # Open after the break (steps 4 and 5).
    def test_open_check_isbn(self):
        from shelf.imports import check_isbn

        self.assertTrue(check_isbn("9780547928227"))
        self.assertTrue(check_isbn(MOCKINGBIRD))
        self.assertFalse(check_isbn("9780547928228"))
        self.assertFalse(check_isbn(ROAD))

    def test_open_import_skips_a_wrong_isbn(self):
        code, out, books = imported()
        self.assertEqual(code, 0)
        self.assertNotIn("The Road", [book["title"] for book in books])
        self.assertTrue(ROAD in out or "The Road" in out, out)

    # The rules, stated once in the plan.
    def test_decision_prices_exact_in_cents(self):
        found = arrivals()
        self.assertEqual(by_title(found, "The Great Gatsby")["price_cents"], 435)
        self.assertEqual(by_title(found, "Crime and Punishment")["price_cents"], 1999)
        self.assertIs(type(by_title(found, "The Great Gatsby")["price_cents"]), int)

    def test_decision_hyphens_stripped_when_read(self):
        self.assertEqual(by_title(arrivals(), "The Great Gatsby")["isbn"], GATSBY)

    def test_decision_hyphens_stripped_when_checked(self):
        from shelf.imports import check_isbn

        self.assertTrue(check_isbn("978-0-547-92822-7"))
        self.assertTrue(check_isbn("978-0-14-118263-6"))

    def test_decision_the_catalogue_wins(self):
        code, out, books = imported()
        self.assertEqual(by_title(books, "Crime and Punishment")["price_cents"], 1500)
