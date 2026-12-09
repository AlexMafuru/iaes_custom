"""Margin guide band lookup and warnings.

Runs without Frappe:  python -m unittest iaes_custom.import_costing.tests.test_margin_guide
"""

import unittest

from iaes_custom.import_costing import engine

M = 1_000_000
ROWS = [
	dict(industry="Cement", sector="Cement", from_value=0, to_value=5 * M, low_margin=30, high_margin=35),
	dict(
		industry="Cement", sector="Cement", from_value=5 * M, to_value=30 * M, low_margin=25, high_margin=30
	),
	dict(industry="Cement", sector="Cement", from_value=150 * M, to_value=0, low_margin=15, high_margin=20),
	dict(industry=None, sector="Other sectors", from_value=0, to_value=0, low_margin=20, high_margin=30),
]


class TestMarginGuide(unittest.TestCase):
	def test_band_by_value(self):
		self.assertEqual(engine.find_margin_band(ROWS, "Cement", 2.3 * M)["low_margin"], 30)
		self.assertEqual(engine.find_margin_band(ROWS, "Cement", 5 * M)["low_margin"], 25)
		self.assertEqual(engine.find_margin_band(ROWS, "Cement", 568 * M)["low_margin"], 15)

	def test_other_sectors_fallback(self):
		self.assertEqual(engine.find_margin_band(ROWS, "Mining", 10 * M)["sector"], "Other sectors")
		self.assertEqual(engine.find_margin_band(ROWS, None, 10 * M)["sector"], "Other sectors")
		# no Cement row for 30-150m: falls back to the blank-industry row
		self.assertEqual(engine.find_margin_band(ROWS, "Cement", 50 * M)["sector"], "Other sectors")

	def test_text_and_warnings(self):
		text, w = engine.margin_guide(ROWS, "Cement", 2.346 * M, 40.0)
		self.assertIn("Cement, under 5m TZS: 30% to 35%", text)
		self.assertIn("markup 43% to 54%", text)
		self.assertEqual(len(w), 1)
		self.assertIn("above", w[0])
		text, w = engine.margin_guide(ROWS, "Cement", 10 * M, 27.0)
		self.assertIn("5m to 30m", text)
		self.assertEqual(w, [])
		text, w = engine.margin_guide(ROWS, "Cement", 600 * M, 10.0)
		self.assertIn("over 150m", text)
		self.assertIn("below", w[0])

	def test_price_to_fob(self):
		text, w = engine.margin_guide(
			[], None, 2.346 * M, 40.0, sp_a=2.346 * M, fob=0.48 * M, max_price_to_fob=2.5
		)
		self.assertEqual(text, "")
		self.assertEqual(len(w), 1)
		self.assertIn("4.9 times FOB", w[0])
		self.assertEqual(engine.margin_guide([], None, 1, 0, sp_a=2, fob=1, max_price_to_fob=0)[1], [])

	def test_short_amount(self):
		self.assertEqual(engine.short_amount(150 * M), "150m")
		self.assertEqual(engine.short_amount(1.5e9), "1.5bn")


if __name__ == "__main__":
	unittest.main()
