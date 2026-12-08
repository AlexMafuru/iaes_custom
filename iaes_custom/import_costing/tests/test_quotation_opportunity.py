"""Opportunity details (SCOPE, Enquiry No, ...) copied to a Quotation made from a Costing Sheet.

Runs without Frappe:  python -m unittest iaes_custom.import_costing.tests.test_quotation_opportunity
"""

import unittest

from iaes_custom.import_costing.quotation import copy_opportunity_details, opportunity_field_map


class D(dict):
	__getattr__ = dict.get

	def set(self, key, value):
		self[key] = value


def field(fieldname, label, fieldtype="Data", custom=1, **kw):
	return D(fieldname=fieldname, label=label, fieldtype=fieldtype, is_custom_field=custom, **kw)


OPP = D(fields=[
	field("enquiry_no", "Enquiry No"),
	field("enquiry_date", "Enquiry Date", "Date"),
	field("custom_scope", "SCOPE", "Small Text"),
	field("territory", "Territory", "Link", custom=0, options="Territory"),
	field("opportunity_amount", "Opportunity Amount", "Currency", custom=0),
	field("sec", "Details", "Section Break"),
])
QTN = D(fields=[
	field("scope", "Scope", "Small Text"),  # different name, same label
	field("enquiry_no", "Enquiry No", "Small Text"),  # same name, text type differs
	field("enquiry_date", "Enquiry Date", "Date"),
	field("territory", "Territory", "Link", custom=0, options="Territory"),
	field("notes", "Internal Notes", "Small Text", no_copy=1),
	field("currency", "Currency", "Link", custom=0, options="Currency"),
])


class TestOpportunityDetails(unittest.TestCase):
	def pairs(self):
		return opportunity_field_map(OPP, QTN)

	def test_map_by_name_and_label(self):
		got = {dst.fieldname: src for src, dst in self.pairs()}
		self.assertEqual(
			got, {"scope": "custom_scope", "enquiry_no": "enquiry_no", "enquiry_date": "enquiry_date", "territory": "territory"}
		)

	def test_fills_blanks_only(self):
		opp = D(name="OPTY-08829", enquiry_no="MGL/131026", enquiry_date="2026-11-09",
			custom_scope=" Electrical Materials", territory="Tanzania")
		q = D(opportunity=None, scope="", enquiry_no=None, enquiry_date=None, territory="Kenya")
		filled = copy_opportunity_details(opp, q, pairs=self.pairs())
		self.assertEqual(q.opportunity, "OPTY-08829")
		self.assertEqual(q.scope, "Electrical Materials")
		self.assertEqual(q.enquiry_no, "MGL/131026")
		self.assertEqual(q.enquiry_date, "2026-11-09")
		self.assertEqual(q.territory, "Kenya")  # typed on the Quotation: kept
		self.assertEqual(sorted(filled), ["Enquiry Date", "Enquiry No", "Scope"])

	def test_nothing_to_fill_twice(self):
		opp = D(name="OPTY-1", enquiry_no="E1", custom_scope="S")
		q = D()
		copy_opportunity_details(opp, q, pairs=self.pairs())
		self.assertEqual(copy_opportunity_details(opp, q, pairs=self.pairs()), [])


if __name__ == "__main__":
	unittest.main()
