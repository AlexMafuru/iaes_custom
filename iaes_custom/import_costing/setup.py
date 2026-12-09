"""Import Costing module: custom fields and starting data.

Runs idempotently on every migrate and on fresh installs (same reasoning as
visit_management/setup.py: a patch would be skipped on a fresh install).
Existing values are never overwritten, so rates edited in Costing Settings
survive later migrations.

- Custom fields: Customs Tariff Number (duty %, IDL %), Country (DHL zone),
  Supplier (Costing: Local or Imported),
  Quotation (link back to the Costing Sheet)
- Costing Settings: DHL Express Worldwide Import rate card of 22 Oct 2026,
  starting exchange rates from the Excel v3 model (dated so they show as stale)
- Country DHL zones from the same rate card
- Labour rates and the first installation templates from the Excel LABOUR
  and Base sheets
"""

import json
import os

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "Import Costing"
DATA = os.path.join(os.path.dirname(__file__), "data")

CUSTOM_FIELDS = {
	"Customs Tariff Number": [
		{
			"fieldname": "import_duty_pct",
			"fieldtype": "Percent",
			"label": "Import Duty %",
			"insert_after": "description",
			"description": "EAC CET band: 0, 10, 25 or 35. Used by Costing Sheets when a supplier line has no duty override.",
			"module": MODULE,
		},
		{
			"fieldname": "idl_pct",
			"fieldtype": "Percent",
			"label": "IDL %",
			"insert_after": "import_duty_pct",
			"description": "Industrial Development Levy, only for goods listed under the IDL.",
			"module": MODULE,
		},
		{
			"fieldname": "duty_source",
			"fieldtype": "Data",
			"label": "Duty Source / Notes",
			"insert_after": "idl_pct",
			"module": MODULE,
		},
	],
	"Country": [
		{
			"fieldname": "dhl_zone",
			"fieldtype": "Int",
			"label": "DHL Express Zone",
			"insert_after": "code",
			"description": "Zone 1 to 8 on the DHL Express import rate card.",
			"module": MODULE,
		},
	],
	"Supplier": [
		{
			"fieldname": "costing_origin",
			"fieldtype": "Select",
			"label": "Costing: Local or Imported",
			"options": "\nLocal\nImported",
			"insert_after": "country",
			"description": "How Costing Sheets treat this supplier's quotations. Blank = automatic: Local "
			"(B. Local Goods, no import charges) when the supplier's country is the company's country "
			"or the quotation is in the company currency; otherwise Imported (A. Imported Goods).",
			"module": MODULE,
		},
	],
	"Quotation": [
		{
			"fieldname": "costing_sheet",
			"fieldtype": "Link",
			"label": "Costing Sheet",
			"options": "Costing Sheet",
			"insert_after": "opportunity",
			"read_only": 1,
			"no_copy": 1,
			"module": MODULE,
		},
	],
}

LABOUR_RATES = [
	# role, day rate, notes  (from the Excel LABOUR / Base sheets)
	("Engineer (site)", 850000, "LABOUR table 1, site installation and commissioning"),
	("Engineer (assembly)", 1850000, "LABOUR table 2, panel assembly per box"),
	("Technician", 65000, ""),
	("Casual", 50000, ""),
	("Welder", 30000, ""),
]

TEMPLATES = [
	(
		"Site installation and commissioning",
		"From the Excel LABOUR sheet, table 1. Adjust people and days per job.",
		[
			dict(section="Labour", labour_rate="Engineer (site)", qty=1, days=7),
			dict(section="Labour", labour_rate="Technician", qty=0, days=0),
			dict(section="Labour", labour_rate="Casual", qty=0, days=0),
			dict(
				section="Site",
				cost_type="Accommodation",
				description="Accommodation",
				qty=1,
				days=0,
				rate=100000,
			),
			dict(
				section="Site",
				cost_type="Per diem",
				description="Meals and local transport",
				qty=2,
				days=2,
				rate=100000,
			),
			dict(
				section="Site",
				cost_type="Other",
				description="On-site commissioning",
				qty=2,
				days=2,
				rate=100000,
			),
		],
	),
	(
		"Panel assembly per box",
		"From the Excel LABOUR sheet, table 2: TZS 2,110,000 per box (Engineer 1 x 1 day + Technician 1 x 4 days).",
		[
			dict(section="Labour", labour_rate="Engineer (assembly)", qty=1, days=1, per_set=1),
			dict(section="Labour", labour_rate="Technician", qty=1, days=4, per_set=1),
		],
	),
	(
		"Panel base per box",
		"From the Excel Base sheet, table 2: TZS 210,000 per box. The FCC Summary used TZS 253,000 for the panel base; check before use.",
		[
			dict(section="Labour", labour_rate="Technician", qty=1, days=1, per_set=1),
			dict(section="Labour", labour_rate="Welder", qty=1, days=1, per_set=1),
			dict(section="Local goods", description="Angle iron", qty=1, days=1, rate=25000, per_set=1),
			dict(section="Local goods", description="Materials", qty=1, days=1, rate=90000, per_set=1),
		],
	),
]

# Starting exchange rates from the Excel v3 model. Deliberately dated in the
# past so the freshness check asks for current rates before any quotation.
START_FX = [
	("USD", 2650, "From the Excel v3 model - update to the current rate"),
	("EUR", 3213.89, "From the Excel v3 model - update"),
	("ZAR", 166.94, "From the Excel v3 model - update"),
]


def after_install():
	setup()


def after_migrate():
	setup()


def setup():
	create_custom_fields(CUSTOM_FIELDS, update=True)
	unlock_opportunity_links()
	seed_country_zones()
	seed_settings()
	seed_labour_rates()
	seed_templates()
	frappe.db.commit()


# Standard ERPNext only fills the Opportunity on an RFQ or Supplier Quotation
# made from the Opportunity, and locks it. The Costing Sheet finds RFQs and
# Supplier Quotations through this link, so let users set or fix it, also on
# documents already submitted.
OPPORTUNITY_LINK_DOCTYPES = ("Request for Quotation", "Supplier Quotation")


def unlock_opportunity_links():
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	for dt in OPPORTUNITY_LINK_DOCTYPES:
		for prop, value in (("read_only", 0), ("allow_on_submit", 1), ("hidden", 0)):
			make_property_setter(dt, "opportunity", prop, value, "Check", validate_fields_for_doctype=False)
		make_property_setter(
			dt,
			"opportunity",
			"description",
			"Link to the Opportunity so the Costing Sheet can find this document.",
			"Small Text",
			validate_fields_for_doctype=False,
		)


def load_dhl():
	with open(os.path.join(DATA, "dhl_import_2026_10_22.json")) as f:
		return json.load(f)


def seed_country_zones():
	zones = load_dhl()["zones"]
	for name, code, zone in frappe.get_all("Country", fields=["name", "code", "dhl_zone"], as_list=True):
		if zone or not code:
			continue
		z = zones.get(code.upper())
		if z:
			frappe.db.set_value("Country", name, "dhl_zone", z, update_modified=False)


def seed_settings():
	s = frappe.get_single("Costing Settings")
	changed = False
	if not s.dhl_rates:
		dhl = load_dhl()
		for row in dhl["rates"]:
			s.append(
				"dhl_rates",
				dict(row_type="Rate", weight_kg=row[0], **{f"zone_{z}": row[z] for z in range(1, 9)}),
			)
		for a in dhl["adders"]:
			s.append(
				"dhl_rates",
				dict(
					row_type="Adder",
					from_kg=a["from_kg"],
					to_kg=a["to_kg"],
					step_kg=a["step_kg"],
					**{f"zone_{z}": a["rates"][z - 1] for z in range(1, 9)},
				),
			)
		s.dhl_rate_card_date = dhl["rate_card_date"]
		s.dhl_discount_pct = dhl["discount_pct"]
		changed = True
	if not s.exchange_rates:
		for cur, rate, src in START_FX:
			if frappe.db.exists("Currency", cur):
				s.append(
					"exchange_rates",
					dict(currency=cur, rate=rate, buffer_pct=0, rate_date="2026-11-02", source=src),
				)
		changed = True
	# first-time defaults for fields still empty
	defaults = dict(
		fx_max_age_days=3,
		vat_pct=18,
		rdl_pct=2,
		cpf_pct=1,
		clearing_pct=0.2,
		transport_pct=0.1,
		tbs_amount=30000,
		dhl_switch_weight=20,
		default_freight_method="Per kg",
		approver_role="Sales Manager",
		margin_imported=40,
		margin_local=40,
		margin_labour=40,
		margin_site=40,
		margin_other=40,
	)
	if not s.vat_pct and not s.rdl_pct:
		for k, v in defaults.items():
			if not s.get(k):
				s.set(k, v)
		changed = True
	# fields added after the first release: set once, keep later edits
	added = dict(dhl_service_fee=35400)
	for k, v in added.items():
		if not frappe.db.sql("select 1 from `tabSingles` where doctype='Costing Settings' and field=%s", k):
			s.set(k, v)
			changed = True
	# margin guide (9 Dec 2026): seed once, keep later edits, even an emptied table
	if not frappe.db.sql(
		"select 1 from `tabSingles` where doctype='Costing Settings' and field='max_price_to_fob'"
	):
		s.max_price_to_fob = 2.5
		if not s.get("margin_guide"):
			for row in margin_guide_rows():
				s.append("margin_guide", row)
		changed = True
	if changed:
		s.flags.ignore_mandatory = True
		s.save(ignore_permissions=True)


# Suggested margin on selling price (landed cost basis) by customer industry and job
# size, from IAES's won and lost orders since 2023 (agreed with Alex, 9 Dec 2026).
# Bands: under 5m, 5m-30m, 30m-150m, over 150m TZS selling excl. VAT.
MARGIN_GUIDE_SIZES = ((0, 5_000_000), (5_000_000, 30_000_000), (30_000_000, 150_000_000), (150_000_000, 0))
MARGIN_GUIDE_BANDS = {
	"Mining": ((30, 35), (25, 30), (20, 25), (15, 20)),
	"Cement": ((30, 35), (25, 30), (20, 25), (15, 20)),
	"Food & beverage": ((30, 38), (28, 32), (22, 28), (18, 22)),
	"Water utilities": ((25, 30), (18, 25), (12, 18), (10, 15)),
	"Resellers": ((15, 20), (12, 18), (10, 15), (8, 12)),
}
# Industry Type on the site -> sector; blank = every other industry (Cement bands)
MARGIN_GUIDE_INDUSTRIES = (
	("Mining", "Mining", "Mining"),
	("Oil & Gas", "Oil & Gas", "Mining"),
	("Cement", "Cement", "Cement"),
	("Food & Beverages", "Food & beverage", "Food & beverage"),
	("Tobbaco", "Food & beverage", "Food & beverage"),
	("Tobacco", "Food & beverage", "Food & beverage"),
	("Water", "Water utilities", "Water utilities"),
	("General Suppliers", "Resellers", "Resellers"),
	("Resellers", "Resellers", "Resellers"),
	(None, "Other sectors", "Cement"),
)


def margin_guide_rows():
	rows = []
	for industry, sector, bands in MARGIN_GUIDE_INDUSTRIES:
		if industry and not frappe.db.exists("Industry Type", industry):
			continue
		for size, band in zip(MARGIN_GUIDE_SIZES, MARGIN_GUIDE_BANDS[bands], strict=True):
			rows.append(
				dict(
					industry=industry,
					sector=sector,
					from_value=size[0],
					to_value=size[1],
					low_margin=band[0],
					high_margin=band[1],
				)
			)
	return rows


def seed_labour_rates():
	for role, rate, notes in LABOUR_RATES:
		if not frappe.db.exists("Costing Labour Rate", role):
			frappe.get_doc(
				dict(doctype="Costing Labour Rate", role_name=role, day_rate=rate, description=notes)
			).insert(ignore_permissions=True)


def seed_templates():
	for name, desc, rows in TEMPLATES:
		if frappe.db.exists("Installation Template", name):
			continue
		doc = frappe.get_doc(dict(doctype="Installation Template", template_name=name, description=desc))
		for r in rows:
			row = dict(r)
			if row.get("section") == "Labour" and not row.get("description"):
				row["description"] = row["labour_rate"]
			doc.append("items", row)
		doc.insert(ignore_permissions=True)
