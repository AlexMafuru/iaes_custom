"""Local Goods offers: which local supplier's price a Local Goods row is costed at.

Runs without Frappe:  python -m unittest iaes_custom.import_costing.tests.test_local_offers
"""

import unittest

from iaes_custom.import_costing import engine


class TestAwardLocalOffers(unittest.TestCase):
	def offers(self):
		return [
			dict(item_code="CABLE-25", supplier="Elsewedy", unit_cost=69859),
			dict(item_code="CABLE-25", supplier="Kilimanjaro", unit_cost=64000),
			dict(item_code="CABLE-35", supplier="Elsewedy", unit_cost=90000),
			dict(item_code="CABLE-35", supplier="Kilimanjaro", unit_cost=0),  # no price: ignored
		]

	def test_cheapest_wins(self):
		rows = [dict(idx=1, item_code="CABLE-25"), dict(idx=2, item_code="CABLE-35")]
		offers = self.offers()
		warnings = engine.award_local_offers(rows, offers)
		self.assertEqual(warnings, [])
		self.assertEqual(offers[rows[0]["offer"]]["supplier"], "Kilimanjaro")
		self.assertEqual(rows[0]["lowest_unit_cost"], 64000)
		self.assertEqual(offers[rows[1]["offer"]]["supplier"], "Elsewedy")
		self.assertEqual([o["awarded"] for o in offers], [0, 1, 1, 0])
		self.assertEqual([o["cheapest"] for o in offers], [0, 1, 1, 0])

	def test_award_override(self):
		rows = [dict(idx=1, item_code="CABLE-25", award_override="Elsewedy")]
		offers = self.offers()
		engine.award_local_offers(rows, offers)
		self.assertEqual(offers[rows[0]["offer"]]["supplier"], "Elsewedy")
		self.assertEqual(offers[rows[0]["cheapest_offer"]]["supplier"], "Kilimanjaro")
		self.assertEqual([o["awarded"] for o in offers][:2], [1, 0])

	def test_override_without_offer_warns_and_uses_cheapest(self):
		rows = [dict(idx=1, item_code="CABLE-25", award_override="Nobody")]
		offers = self.offers()
		warnings = engine.award_local_offers(rows, offers)
		self.assertEqual(len(warnings), 1)
		self.assertEqual(offers[rows[0]["offer"]]["supplier"], "Kilimanjaro")

	def test_row_without_offer_untouched(self):
		# rows typed by hand (older sheets) keep their own unit cost
		rows = [dict(idx=1, item_code="ANGLE-IRON"), dict(idx=2, item_code=None)]
		self.assertEqual(engine.award_local_offers(rows, self.offers()), [])
		self.assertIsNone(rows[0]["offer"])
		self.assertIsNone(rows[1]["offer"])


if __name__ == "__main__":
	unittest.main()
