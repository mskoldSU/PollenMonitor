"""Calendar tests run without a model release or weather archive."""
from datetime import date, timedelta
import unittest

from export_birch import calendar


class CalendarTest(unittest.TestCase):
    def test_december(self):
        for species in ("birch", "hazel"):
            days = list(calendar(date(2026, 12, 22), date(2026, 12, 26), species))
            self.assertEqual([d["value"] for d in days], [0]*5)

    def test_boundaries(self):
        for year in (2027, 2028):
            for species, start, end in (("hazel", 1, 100), ("birch", 60, 300)):
                jan = date(year, 1, 1)
                first = jan + timedelta(days=start-1)
                last = jan + timedelta(days=end-1)
                before, active = calendar(first-timedelta(days=1), first, species)
                self.assertEqual(before["value"], 0)
                self.assertEqual(active, dict(state="missing", date=str(first), target=str(first)))
                final, held = calendar(last, last+timedelta(days=1), species)
                self.assertEqual(final["target"], str(last))
                self.assertEqual(held["target"], str(last))
                self.assertNotIn("value", held)
                reset = list(calendar(date(year, 10, 31), date(year, 11, 1), species))
                self.assertEqual(reset[0]["target"], str(last))
                self.assertEqual(reset[1]["value"], 0)


if __name__ == "__main__":
    unittest.main()
