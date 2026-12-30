# Copyright (c) 2026, Alex and contributors
"""End-to-end check on a site: the FCC OPTY-08133 job entered as a Costing Sheet
must give the Excel v3 result (TZS 336,659,000 for 10 boxes excl. VAT).

bench --site <site> run-tests --module iaes_custom.import_costing.doctype.costing_sheet.test_costing_sheet
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from iaes_custom.import_costing.tests.test_engine_fcc import load_fcc

COMPANY = "_Test IAES Costing"
COUNTRY = {"China (CN)": "China", "South Africa (ZA)": "South Africa", "Spain (ES)": "Spain"}
METHOD = {"Courier table": "DHL Table", "Fixed": "Fixed", "Per kg": "Per kg"}


def make_company():
	if not frappe.db.exists("Company", COMPANY):
		frappe.get_doc(
			dict(
				doctype="Company",
				company_name=COMPANY,
				abbr="_TIC",
				default_currency="TZS",
				country="Tanzania",
			)
		).insert()


def make_group(doctype, name, parent):
	if not frappe.db.exists(doctype, name):
		field = frappe.scrub(doctype) + "_name"
		frappe.get_doc(
			{"doctype": doctype, field: name, "parent_" + frappe.scrub(doctype): parent, "is_group": 0}
		).insert()
	return name


def make_opportunity():
	if not frappe.db.exists("Customer", "_Test FCC"):
		frappe.get_doc(
			dict(
				doctype="Customer",
				customer_name="_Test FCC",
				customer_type="Company",
				customer_group=make_group("Customer Group", "_Test Costing", "All Customer Groups"),
				territory=make_group("Territory", "_Test Costing", "All Territories"),
			)
		).insert()
	return frappe.get_doc(
		dict(
			doctype="Opportunity",
			opportunity_from="Customer",
			party_name="_Test FCC",
			company=COMPANY,
			transaction_date=nowdate(),
		)
	).insert()


def use_excel_rates(fx):
	"""Costing Settings as in the Excel v3 Settings sheet, with its older courier table."""
	s = frappe.get_single("Costing Settings")
	st = fx["settings"]
	s.exchange_rates = []
	for cur, rate in st["fx"].items():
		s.append("exchange_rates", dict(currency=cur, rate=rate, buffer_pct=0, rate_date=nowdate()))
	s.vat_pct, s.rdl_pct, s.cpf_pct = 18, 2, 1
	s.clearing_pct, s.transport_pct, s.insurance_pct = 0.2, 0.1, 0
	s.psi_amount, s.tbs_amount, s.port_amount, s.storage_amount, s.guarantee_amount = 0, 30000, 0, 0, 0
	s.dhl_service_fee = 0  # not in the Excel model
	for k in ("imported", "local", "labour", "site", "other"):
		s.set("margin_" + k, 40)
		s.set("min_margin_" + k, 0)
	s.dhl_rates = []
	for row in fx["zones"]:
		s.append(
			"dhl_rates", dict(row_type="Rate", weight_kg=row[0], **{f"zone_{z}": row[z] for z in range(1, 9)})
		)
	s.dhl_discount_pct = 0
	s.dhl_fuel_surcharge_pct = 0
	s.dhl_switch_weight = 1000  # Excel used the courier table at any weight
	s.save()
	for xl_name, country in COUNTRY.items():
		frappe.db.set_value("Country", country, "dhl_zone", fx["countries"][xl_name])


class TestCostingSheet(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.fx = load_fcc()
		make_company()
		use_excel_rates(cls.fx)
		for s in cls.fx["suppliers"]:
			if not frappe.db.exists("Supplier", s["supplier"]):
				frappe.get_doc(
					dict(
						doctype="Supplier",
						supplier_name=s["supplier"],
						country=COUNTRY[s["origin"]],
						supplier_group=make_group("Supplier Group", "_Test Costing", "All Supplier Groups"),
					)
				).insert()

	def build_fcc(self):
		fx = self.fx
		opp = make_opportunity()
		cs = frappe.new_doc("Costing Sheet")
		cs.update(
			dict(
				opportunity=opp.name,
				company=COMPANY,
				quotation_type="Supply & Installation",
				sets=10,
				costing_date=nowdate(),
			)
		)
		for s in fx["suppliers"]:
			ov = s["overrides"]
			row = dict(
				supplier=s["supplier"],
				currency=s["currency"],
				origin=COUNTRY[s["origin"]],
				freight_method=METHOD[s["freight_method"]],
				freight_value=s["freight_value"] or 0,
				discount_pct=(s["discount_pct"] or 0) * 100,
				default_duty_pct=s["default_duty_pct"] * 100,
				use_default_charges=1,
			)
			if ov.get("clearing_pct") is not None:
				row.update(
					use_default_charges=0,
					insurance_pct=0,
					clearing_pct=ov["clearing_pct"] * 100,
					transport_pct=ov["transport_pct"] * 100,
					psi_amount=0,
					fixed_charges=30000,
				)
			cs.append("shipments", row)
			for ln in s["lines"]:
				cs.append(
					"offers",
					dict(
						supplier=s["supplier"],
						part_no=ln["part_no"],
						description=ln["description"],
						unit_price=ln["unit_price"],
						unit_weight=ln["unit_weight"] or 0,
					),
				)
		for it in fx["items"]:
			if it["category"] == "Imported":
				cs.append(
					"imported_items",
					dict(
						part_no=it["article"],
						description=it["name"],
						qty_per_set=it["qty_per_box"],
						selling_group="Remote IO Box",
					),
				)
			elif it["category"] == "Local":
				cs.append(
					"local_items",
					dict(
						description=it["name"],
						qty_per_set=it["qty_per_box"],
						unit_cost=it["local_price"],
						selling_group="Remote IO Box",
					),
				)
		cs.append(
			"labour_items",
			dict(
				labour_rate="Engineer (assembly)",
				people=1,
				days=1,
				day_rate=1850000,
				per_set=1,
				selling_group="Remote IO Box",
			),
		)
		cs.append(
			"labour_items",
			dict(
				labour_rate="Technician",
				people=1,
				days=4,
				day_rate=65000,
				per_set=1,
				selling_group="Remote IO Box",
			),
		)
		cs.insert()
		return cs

	def test_fcc_matches_excel_v3(self):
		cs = self.build_fcc()
		self.assertEqual(cs.error_count, 0, cs.checks_json)
		self.assertAlmostEqual(cs.total_cost, 201933331.02, delta=0.05)
		self.assertEqual(cs.total_selling, 336659000)
		self.assertAlmostEqual(cs.vat_amount, 60598620, places=2)
		box = cs.selling_groups[0]
		self.assertEqual((box.group_name, box.qty, box.rate), ("Remote IO Box", 10, 33665900))
		awarded = {r.part_no: r.awarded_supplier for r in cs.imported_items}
		self.assertEqual(awarded["1085176"], "neil")
		self.assertEqual(awarded["MAS0808030R5"], "Rittal")
		self.assertGreater(cs.warning_count, 0)  # freight estimates above the 70 kg courier table

	def test_cost_buildup_adds_up(self):
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import (
			buildup_steps,
			render_buildup,
		)

		cs = self.build_fcc()
		steps = {label: amount for label, amount, _sub, _show in buildup_steps(cs)}
		self.assertAlmostEqual(steps["FOB (supplier price in TZS)"], sum(sh.fob for sh in cs.shipments), 2)
		self.assertAlmostEqual(steps["Landed cost"], cs.cost_a, delta=1)
		self.assertEqual(steps["Selling price (imported goods, excl. VAT)"], cs.sp_a)
		added = sum(
			amount for label, amount, sub, _show in buildup_steps(cs) if not sub and label not in ("Margin",)
		)
		self.assertAlmostEqual(added, steps["Landed cost"], delta=1)
		self.assertIn("Landed cost", render_buildup(cs))

	def test_cost_buildup_basis_column(self):
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import (
			buildup_basis,
			buildup_steps,
			render_buildup,
		)

		cs = self.build_fcc()
		basis = buildup_basis(cs)
		labels = {label for label, *_rest in buildup_steps(cs)}
		self.assertTrue(set(basis) <= labels)
		self.assertEqual(basis["Port charges"], "Fixed")
		self.assertIn("of CIF", basis["RDL"])
		self.assertIn("of selling price", basis["Margin"])
		self.assertIn("Basis (Fixed or %)", render_buildup(cs))

	def test_typed_charges_are_kept_and_dhl_fee_only_on_dhl(self):
		s = frappe.get_single("Costing Settings")
		s.dhl_service_fee = 35400
		s.save()
		try:
			cs = self.build_fcc()
			dhl = [sh for sh in cs.shipments if sh.freight_method_used == "DHL Table" and sh.fob]
			other = [sh for sh in cs.shipments if sh.freight_method_used != "DHL Table" and sh.fob]
			self.assertTrue(dhl and other)
			self.assertAlmostEqual(dhl[0].fixed - dhl[0].fixed_charges, 35400, 2)
			self.assertAlmostEqual(other[0].fixed, other[0].fixed_charges, 2)
			sh = cs.shipments[0]
			sh.tbs_amount = 180000
			sh.handling_charges = 263121
			cs.save()
			sh = cs.shipments[0]
			self.assertEqual(sh.tbs_amount, 180000)
			self.assertEqual(sh.handling_charges, 263121)
			self.assertEqual(sh.fixed_charges, 180000 + 263121 + flt(sh.port_charges) + flt(sh.other_fixed))
		finally:
			s.dhl_service_fee = 0
			s.save()

	def test_stale_fx_blocks_submit(self):
		cs = self.build_fcc()
		s = frappe.get_single("Costing Settings")
		for r in s.exchange_rates:
			r.rate_date = "2026-01-01"
		s.save()
		try:
			cs.save()
			self.assertGreater(cs.error_count, 0)
			self.assertEqual(cs.status, "Blocked")
			self.assertRaises(frappe.ValidationError, cs.submit)
		finally:
			for r in s.exchange_rates:
				r.rate_date = nowdate()
			s.save()

	def test_make_quotation_grouped(self):
		item = "_Test Remote IO Box"
		if not frappe.db.exists("Item", item):
			frappe.get_doc(
				dict(
					doctype="Item",
					item_code=item,
					stock_uom="Nos",
					item_group=make_group("Item Group", "_Test Costing", "All Item Groups"),
					is_stock_item=0,
				)
			).insert()
		cs = self.build_fcc()
		cs.selling_groups[0].item_code = item
		cs.save()
		cs.submit()
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import make_quotation

		qn = make_quotation(cs.name, "Grouped")
		q = frappe.get_doc("Quotation", qn)
		self.assertEqual(len(q.items), 1)
		self.assertEqual(q.items[0].qty, 10)
		self.assertEqual(q.items[0].rate, 33665900)
		self.assertEqual(q.costing_sheet, cs.name)
		self.assertEqual(frappe.db.get_value("Costing Sheet", cs.name, "status"), "Quoted")
		cs.reload()
		cs.onload()
		self.assertIn(f'href="/app/quotation/{qn}"', cs.get_onload().connections_html)

	def test_make_quotation_in_quotation_currency(self):
		item = "_Test Remote IO Box"
		if not frappe.db.exists("Item", item):
			frappe.get_doc(
				dict(
					doctype="Item",
					item_code=item,
					stock_uom="Nos",
					item_group=make_group("Item Group", "_Test Costing", "All Item Groups"),
					is_stock_item=0,
				)
			).insert()
		cs = self.build_fcc()
		cs.selling_groups[0].item_code = item
		cur = cs.shipments[0].currency
		cs.quotation_currency = cur
		cs.save()
		rate = cs.quotation_fx_rate
		self.assertGreater(rate, 1)
		self.assertAlmostEqual(cs.total_selling_qc, cs.total_selling / rate, places=2)
		cs.submit()
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import make_quotation

		q = frappe.get_doc("Quotation", make_quotation(cs.name, "Grouped"))
		self.assertEqual(q.currency, cur)
		self.assertAlmostEqual(q.conversion_rate, rate, places=4)
		self.assertAlmostEqual(q.items[0].rate, round(33665900 / rate, 2), places=2)

	def _quoted_fcc(self):
		item = "_Test Remote IO Box"
		if not frappe.db.exists("Item", item):
			frappe.get_doc(
				dict(
					doctype="Item",
					item_code=item,
					stock_uom="Nos",
					item_group=make_group("Item Group", "_Test Costing", "All Item Groups"),
					is_stock_item=0,
				)
			).insert()
		cs = self.build_fcc()
		cs.selling_groups[0].item_code = item
		cs.save()
		cs.submit()
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import make_quotation

		return cs, make_quotation(cs.name, "Grouped")

	def _amend(self, cs, sets):
		cs.reload()
		cs.cancel()
		new = frappe.copy_doc(cs)
		new.amended_from = cs.name
		new.docstatus = 0
		new.sets = sets
		new.insert()
		new.selling_groups[0].item_code = "_Test Remote IO Box"
		new.save()
		return new

	def test_draft_quotation_follows_amended_sheet(self):
		cs, qn = self._quoted_fcc()
		self.assertEqual(frappe.db.get_value("Costing Sheet", cs.name, "quotation_layout"), "Grouped")
		new = self._amend(cs, 5)
		new.submit()
		q = frappe.get_doc("Quotation", qn)
		self.assertEqual(q.docstatus, 0)
		self.assertEqual(len(q.items), 1)
		self.assertEqual(q.items[0].qty, 5)
		self.assertEqual(q.costing_sheet, new.name)
		self.assertEqual(frappe.db.get_value("Costing Sheet", new.name, "quotation"), qn)
		self.assertEqual(frappe.db.get_value("Costing Sheet", new.name, "status"), "Quoted")

	def test_submitted_quotation_is_not_changed_and_can_be_revised(self):
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import (
			find_quotation,
			update_quotation,
		)

		cs, qn = self._quoted_fcc()
		q = frappe.get_doc("Quotation", qn)
		q.submit()
		cs.reload()
		self.assertEqual(find_quotation(cs), (qn, 1))
		self.assertRaises(frappe.ValidationError, update_quotation, cs.name)
		# the sheet's link back must not stop the Quotation from being cancelled
		q.cancel()
		q2 = frappe.copy_doc(q)
		q2.amended_from = q.name
		q2.docstatus = 0
		q2.insert()
		new = self._amend(cs, 4)
		new.submit()
		q2.reload()
		self.assertEqual(q2.items[0].qty, 4)
		self.assertEqual(q2.costing_sheet, new.name)
		self.assertEqual(find_quotation(new), (q2.name, 0))

	def test_sheet_can_be_cancelled_while_quotation_is_submitted(self):
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import find_quotation

		cs, qn = self._quoted_fcc()
		frappe.get_doc("Quotation", qn).submit()
		# cancelling the sheet must not be blocked by, nor touch, the submitted Quotation
		new = self._amend(cs, 4)
		self.assertEqual(frappe.db.get_value("Costing Sheet", cs.name, "docstatus"), 2)
		self.assertEqual(frappe.db.get_value("Quotation", qn, "docstatus"), 1)
		self.assertEqual(new.quotation, qn)
		new.submit()
		self.assertEqual(frappe.db.get_value("Quotation", qn, "docstatus"), 1)
		self.assertEqual(find_quotation(new), (qn, 1))

	def test_amended_quotation_moves_to_the_live_sheet(self):
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import current_sheet

		cs, qn = self._quoted_fcc()
		self.assertEqual(current_sheet(cs.name), {"name": cs.name, "docstatus": 1})
		q = frappe.get_doc("Quotation", qn)
		q.submit()
		cs.reload()
		cs.cancel()
		self.assertIsNone(current_sheet(cs.name)["name"])
		cs2 = frappe.copy_doc(cs)
		cs2.amended_from = cs.name
		cs2.docstatus = 0
		cs2.insert()
		self.assertEqual(current_sheet(cs.name), {"name": cs2.name, "docstatus": 0})
		q.reload()
		q.cancel()
		# the form's Amend copies the link (frappe.copy_doc does not)
		q2 = frappe.copy_doc(q)
		q2.amended_from = q.name
		q2.docstatus = 0
		q2.costing_sheet = cs.name
		self.assertRaises(frappe.CancelledLinkError, q2.insert)
		q2.costing_sheet = current_sheet(cs.name)["name"]
		q2.insert()
		self.assertEqual(q2.costing_sheet, cs2.name)

	def test_get_supplier_quotations(self):
		item = "_Test Costing Part 1085176"
		if not frappe.db.exists("Item", item):
			frappe.get_doc(
				dict(
					doctype="Item",
					item_code=item,
					stock_uom="Nos",
					is_stock_item=0,
					weight_per_unit=0.259,
					item_group=make_group("Item Group", "_Test Costing", "All Item Groups"),
				)
			).insert()
		opp = make_opportunity()
		opp.append("items", dict(item_code=item, qty=1, rate=1))
		opp.save()
		sq = frappe.get_doc(
			dict(
				doctype="Supplier Quotation",
				supplier="neil",
				company=COMPANY,
				currency="USD",
				conversion_rate=2650,
				opportunity=opp.name,
				transaction_date=nowdate(),
			)
		)
		sq.append("items", dict(item_code=item, qty=10, rate=93, uom="Nos", conversion_factor=1))
		sq.append("items", dict(item_code=item, qty=10, rate=0, uom="Nos", conversion_factor=1))
		sq.insert()
		cs = frappe.new_doc("Costing Sheet")
		cs.update(
			dict(
				opportunity=opp.name,
				company=COMPANY,
				quotation_type="Supply only",
				sets=10,
				costing_date=nowdate(),
			)
		)
		cs.insert()
		self.assertEqual(cs.get_opportunity_items(), 1)
		self.assertEqual(cs.get_supplier_quotations(), 1)
		cs.reload()
		self.assertEqual(len(cs.shipments), 1)
		self.assertEqual(len(cs.offers), 1)  # the line without a price is left out
		self.assertEqual(cs.offers[0].unit_price, 93)
		self.assertAlmostEqual(cs.offers[0].unit_weight, 0.259)
		self.assertEqual(cs.imported_items[0].awarded_supplier, "neil")
		self.assertEqual(cs.imported_items[0].qty, 10)
		self.assertGreater(cs.imported_items[0].unit_cost, 93 * 2650)

	def test_items_and_quotations_from_rfq(self):
		from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
			make_supplier_quotation_from_rfq,
		)

		item = "_Test Costing Part 3240189"
		if not frappe.db.exists("Item", item):
			frappe.get_doc(
				dict(
					doctype="Item",
					item_code=item,
					stock_uom="Nos",
					is_stock_item=0,
					weight_per_unit=0.5,
					item_group=make_group("Item Group", "_Test Costing", "All Item Groups"),
				)
			).insert()
		opp = make_opportunity()
		rfq = frappe.get_doc(
			dict(
				doctype="Request for Quotation",
				company=COMPANY,
				opportunity=opp.name,
				transaction_date=nowdate(),
				message_for_supplier="Please quote",
			)
		)
		rfq.append("suppliers", dict(supplier="Phoenix Contact"))
		rfq.append(
			"items", dict(item_code=item, qty=10, uom="Nos", conversion_factor=1, schedule_date=nowdate())
		)
		rfq.insert()
		rfq.submit()
		sq = make_supplier_quotation_from_rfq(rfq.name, for_supplier="Phoenix Contact")
		sq.currency = "USD"
		sq.conversion_rate = 2650
		sq.opportunity = None  # reached through the RFQ only
		sq.items[0].rate = 19
		sq.insert()

		cs = frappe.new_doc("Costing Sheet")
		cs.update(
			dict(
				opportunity=opp.name,
				company=COMPANY,
				quotation_type="Supply only",
				sets=1,
				costing_date=nowdate(),
			)
		)
		cs.insert()
		self.assertEqual(cs.get_rfq_items(), 1)
		self.assertEqual(cs.get_rfq_items(), 0)  # no duplicates on a second click
		self.assertEqual(cs.get_supplier_quotations(), 1)
		cs.reload()
		self.assertEqual(cs.imported_items[0].item_code, item)
		self.assertEqual(cs.imported_items[0].qty_per_set, 10)
		self.assertEqual(cs.offers[0].unit_price, 19)
		self.assertEqual(cs.imported_items[0].awarded_supplier, "Phoenix Contact")

		# Connections tab: Opportunity, RFQ and the SQ reached through it, as links
		from iaes_custom.import_costing.doctype.costing_sheet.costing_sheet import (
			related_documents,
			render_connections,
		)

		found = {doctype: [r["name"] for r in rows] for _label, doctype, rows in related_documents(cs)}
		self.assertEqual(found["Opportunity"], [opp.name])
		self.assertEqual(found["Request for Quotation"], [rfq.name])
		self.assertEqual(found["Supplier Quotation"], [sq.name])
		self.assertEqual(found["Quotation"], [])
		html = render_connections(cs)
		self.assertIn(f'href="/app/request-for-quotation/{rfq.name}"', html)
		self.assertIn(f'href="/app/supplier-quotation/{sq.name}"', html)
