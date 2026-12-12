"""Local transport and other / general costs on B. Local Goods.

Runs without Frappe:  python -m unittest iaes_custom.import_costing.tests.test_local_costs
"""

import unittest

from iaes_custom.import_costing import engine


def sheet(local_costs=None, sets=1, quotation_type="Supply only"):
	return dict(
		quotation_type=quotation_type,
		sets=sets,
		rates=dict(vat_pct=0.18),
		local_items=[
			dict(idx=1, description="Cable", qty_per_set=10, unit_cost=3000),  # 30,000
			dict(idx=2, description="Tray", qty_per_set=2, unit_cost=35000),  # 70,000
		],
		local_costs=local_costs or {},
		margins={"B": (0.20, 0.0)},
	)


class TestLocalCosts(unittest.TestCase):
	def test_blank_keeps_old_totals(self):
		d = sheet()
		res = engine.calculate(d, {})
		self.assertEqual(res["sections"]["B"]["cost"], 100000)
		self.assertEqual(d["local_items"][0]["unit_sp"], 3800)  # 3000 / 0.8 = 3750 -> 3800
		self.assertEqual(d["local_items"][0]["unit_cost"], 3000)
		self.assertEqual(d["local_items"][0]["loaded_unit_cost"], 3000)
		self.assertEqual(res["local_costs"], dict(goods=100000, transport=0, other=0))

	def test_typed_amount_shared_by_value(self):
		d = sheet(dict(transport_amount=50000, other_amount=10000))
		res = engine.calculate(d, {})
		cable, tray = d["local_items"]
		# cable is 30% of goods value: 15,000 transport + 3,000 other over 10 units
		self.assertAlmostEqual(cable["loaded_unit_cost"], 3000 + 1800)
		self.assertAlmostEqual(tray["loaded_unit_cost"], 35000 + 42000 / 2)
		self.assertAlmostEqual(res["sections"]["B"]["cost"], 160000)
		self.assertEqual(cable["unit_sp"], 6000)  # 4800 / 0.8
		self.assertEqual(cable["unit_cost"], 3000)  # typed goods price untouched
		self.assertAlmostEqual(res["local_costs"]["transport"], 50000)
		self.assertAlmostEqual(res["local_costs"]["other"], 10000)

	def test_percent_of_goods(self):
		d = sheet(dict(transport_pct=0.05, other_pct=0.02))
		res = engine.calculate(d, {})
		self.assertAlmostEqual(res["sections"]["B"]["cost"], 107000)
		self.assertAlmostEqual(d["local_items"][0]["loaded_unit_cost"], 3210)

	def test_amount_replaces_percent(self):
		d = sheet(dict(transport_amount=20000, transport_pct=0.5))
		res = engine.calculate(d, {})
		self.assertAlmostEqual(res["local_costs"]["transport"], 20000)

	def test_amount_is_for_the_job_not_per_set(self):
		d = sheet(dict(transport_amount=50000), sets=5)
		res = engine.calculate(d, {})
		self.assertAlmostEqual(res["local_costs"]["goods"], 500000)
		self.assertAlmostEqual(res["sections"]["B"]["cost"], 550000)

	def test_unpriced_row_gets_no_share(self):
		d = sheet(dict(transport_amount=50000))
		d["local_items"].append(dict(idx=3, description="Lugs", qty_per_set=4, unit_cost=0))
		res = engine.calculate(d, {})
		self.assertEqual(d["local_items"][2]["loaded_unit_cost"], 0)
		self.assertAlmostEqual(res["local_costs"]["transport"], 50000)

	def test_local_only_installation_job(self):
		d = sheet(dict(transport_amount=50000), quotation_type="Installation only")
		res = engine.calculate(d, {})
		self.assertAlmostEqual(res["sections"]["B"]["cost"], 150000)
		self.assertAlmostEqual(res["total_cost"], 150000)


if __name__ == "__main__":
	unittest.main()
