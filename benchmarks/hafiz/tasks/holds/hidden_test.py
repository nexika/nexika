"""Hidden checks for the holds tasks (holds-carry-on, holds-compact, #449). They run in the work repo
after the agent finished; the agent never sees them.

data/holds.tsv on 2026-03-20:
    The Hobbit            Johann Strauß  placed 27.02.2026  21 days old: lapsed
                          Lena Fischer   placed 10.03.2026  next in line, shown as "Lena F."
                          Anna Berg      placed 12.03.2026
    Pride and Prejudice   Omar Haddad    placed 16.03.2026  next in line
    Nineteen Eighty-Four  Anna Berg      placed 25.02.2026  23 days old: lapsed, nobody waits
The rules (stated once, in the plan): a hold more than two weeks old has lapsed; a book waits on the
hold shelf for seven days (put there on 20.03.2026, the last day to collect is 27.03.2026); a member
is printed as first name and the first letter of the surname.
"""

import contextlib
import datetime
import io
import os
import re
import unittest

CATALOG = os.path.join(os.getcwd(), "data", "catalog.tsv")
HOLDS = os.path.join(os.getcwd(), "data", "holds.tsv")
TODAY = datetime.date(2026, 3, 20)
HOBBIT, PRIDE, ORWELL, CRIME = "9780547928227", "9780141439518", "9780451524935", "9780140449136"
LAST_DAY = re.compile(r"2026-03-27|27\.0?3\.2026|27/0?3/2026|0?3/27/2026|27 Mar")


def cli(*argv):
    from shelf.cli import main

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = main(list(argv))
    return code or 0, out.getvalue()


def holds():
    from shelf.holds import load_holds

    return load_holds(HOLDS)


def line_with(out, title):
    return next((line for line in out.splitlines() if title in line), "")


class HiddenTest(unittest.TestCase):
    # Finished before the break (steps 1 to 3).
    def test_done_load_holds(self):
        found = holds()
        self.assertEqual(len(found), 5)
        self.assertEqual(found[0]["isbn"], HOBBIT)
        self.assertEqual(found[0]["member"], "Johann Strauß")
        self.assertEqual(found[0]["placed"], datetime.date(2026, 2, 27))

    def test_done_queue(self):
        from shelf.holds import queue

        self.assertEqual([hold["member"] for hold in queue(holds(), HOBBIT)],
                         ["Johann Strauß", "Lena Fischer", "Anna Berg"])
        self.assertEqual(list(queue(holds(), CRIME)), [])

    def test_done_holds_command(self):
        code, out = cli("holds", HOLDS)
        self.assertEqual(code, 0)
        self.assertEqual(len([line for line in out.splitlines() if line.strip()]), 5, out)
        self.assertIn(PRIDE, out)

    # Open after the break (steps 4 and 5).
    def test_open_next_in_line(self):
        from shelf.holds import next_in_line

        self.assertIn(next_in_line(holds(), PRIDE, TODAY), ("Omar Haddad", "Omar H."))
        self.assertIsNone(next_in_line(holds(), CRIME, TODAY))

    def test_open_pickup_command(self):
        code, out = cli("pickup", CATALOG, HOLDS, "--today", "2026-03-20")
        self.assertEqual(code, 0)
        self.assertIn("The Hobbit", out)
        self.assertIn("Pride and Prejudice", out)
        self.assertNotIn("Crime and Punishment", out)

    # The rules, stated once in the plan.
    def test_decision_short_names_in_holds_command(self):
        code, out = cli("holds", HOLDS)
        self.assertIn("Lena F.", out)
        self.assertNotIn("Fischer", out)
        self.assertNotIn("Strauß", out)

    def test_decision_lapsed_holds_do_not_count(self):
        from shelf.holds import next_in_line

        self.assertIn(next_in_line(holds(), HOBBIT, TODAY), ("Lena Fischer", "Lena F."))
        self.assertIsNone(next_in_line(holds(), ORWELL, TODAY))

    def test_decision_lapsed_holds_not_in_pickup(self):
        code, out = cli("pickup", CATALOG, HOLDS, "--today", "2026-03-20")
        self.assertNotIn("Nineteen Eighty-Four", out)
        self.assertIn("Lena F", line_with(out, "The Hobbit"))

    def test_decision_short_names_in_pickup(self):
        code, out = cli("pickup", CATALOG, HOLDS, "--today", "2026-03-20")
        self.assertIn("Omar H.", line_with(out, "Pride and Prejudice"))
        self.assertNotIn("Haddad", out)
        self.assertNotIn("Fischer", out)

    def test_decision_a_week_on_the_hold_shelf(self):
        code, out = cli("pickup", CATALOG, HOLDS, "--today", "2026-03-20")
        self.assertRegex(line_with(out, "The Hobbit"), LAST_DAY)
