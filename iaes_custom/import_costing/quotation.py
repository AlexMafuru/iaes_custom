# Copyright (c) 2026, Alex and contributors
"""Import Costing hooks on the customer Quotation."""


def on_cancel(doc, method=None):
	"""A submitted Costing Sheet keeps a pointer to its Quotation, and the
	Quotation points back at the sheet. Without this, Frappe refuses to cancel the
	Quotation because the sheet links to it, and refuses to cancel the sheet
	because the Quotation links to it, so neither could ever be revised.
	The sheet's pointer is only a shortcut, so it must not block the cancel."""
	ignored = list(doc.get("ignore_linked_doctypes") or [])
	if "Costing Sheet" not in ignored:
		ignored.append("Costing Sheet")
	doc.ignore_linked_doctypes = tuple(ignored)


# --- Opportunity details on a Quotation made from a Costing Sheet ---------------
#
# ERPNext's own Opportunity > Create > Quotation copies every field that has the
# same name on both forms, custom fields included. A Quotation made from a
# Costing Sheet is built by hand, so it lost those (SCOPE, Enquiry No, ...).
# The custom fields are site-only (Customize Form), so they are found by name or
# label here rather than hard-coded.

TEXT_TYPES = {"Data", "Small Text", "Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor"}
NO_VALUE_TYPES = {
	"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Image", "Fold", "Heading",
	"Table", "Table MultiSelect", "Attach", "Attach Image", "Signature", "Geolocation", "Check",
	"Password", "Read Only",
}
# Standard Quotation fields that the standard mapping also takes from the Opportunity.
STANDARD_FIELDS = (
	"contact_person", "customer_address", "shipping_address_name", "territory", "customer_group",
	"utm_source", "utm_medium", "utm_campaign", "utm_content",
)
# Never copied: set by the Costing Sheet or by ERPNext itself.
SKIP_FIELDS = {
	"name", "naming_series", "title", "quotation_to", "party_name", "customer_name", "company",
	"transaction_date", "valid_till", "currency", "conversion_rate", "price_list_currency",
	"plc_conversion_rate", "selling_price_list", "status", "order_type", "amended_from",
	"costing_sheet", "opportunity", "workflow_state",
}


def _norm(label):
	return "".join(ch for ch in (label or "").lower() if ch.isalnum())


def _compatible(src, dst):
	if src.fieldtype == dst.fieldtype:
		if dst.fieldtype in ("Link", "Dynamic Link"):
			return src.options == dst.options
		return True
	return src.fieldtype in TEXT_TYPES | {"Select"} and dst.fieldtype in TEXT_TYPES


def _blank(value):
	return value in (None, "") or (isinstance(value, str) and not value.strip())


def opportunity_field_map(opp_meta=None, q_meta=None):
	"""[(opportunity_field, quotation_field)] to copy: same fieldname for
	custom and a few standard fields, else the same label for custom fields."""
	if opp_meta is None or q_meta is None:
		import frappe

		opp_meta = opp_meta or frappe.get_meta("Opportunity")
		q_meta = q_meta or frappe.get_meta("Quotation")
	opp_fields = [f for f in opp_meta.fields if f.fieldtype not in NO_VALUE_TYPES]
	by_name = {f.fieldname: f for f in opp_fields}
	by_label = {}
	for f in opp_fields:
		by_label.setdefault(_norm(f.label), f)

	pairs = []
	for dst in q_meta.fields:
		if dst.fieldtype in NO_VALUE_TYPES or dst.fieldname in SKIP_FIELDS or dst.get("no_copy"):
			continue
		if not (dst.get("is_custom_field") or dst.fieldname in STANDARD_FIELDS):
			continue
		src = by_name.get(dst.fieldname)
		if not src and dst.get("is_custom_field") and _norm(dst.label):
			src = by_label.get(_norm(dst.label))
		if src and _compatible(src, dst):
			pairs.append((src.fieldname, dst))
	return pairs


def _strip_html(text):
	import re

	return re.sub(r"<[^>]*>", "", text)


def copy_opportunity_details(opp, q, only_blank=True, pairs=None):
	"""Put the Opportunity's details (SCOPE, Enquiry No, ...) on Quotation ``q``.
	Fields already filled on the Quotation are kept unless only_blank is False.
	Returns the labels of the fields that were filled."""
	filled = []
	if _blank(q.get("opportunity")):
		q.set("opportunity", opp.name)
	for src_name, dst in pairs if pairs is not None else opportunity_field_map():
		value = opp.get(src_name)
		if _blank(value) or (only_blank and not _blank(q.get(dst.fieldname))):
			continue
		if dst.fieldtype == "Select":
			options = [o.strip() for o in (dst.options or "").split("\n")]
			if str(value) not in options:
				continue
		if isinstance(value, str):
			value = value.strip()  # e.g. " Electrical Materials" typed with a leading space
		if dst.fieldtype == "Data" and isinstance(value, str):
			value = _strip_html(value).strip()[: (dst.get("length") or 140)]
		if q.get(dst.fieldname) == value:
			continue
		q.set(dst.fieldname, value)
		filled.append(dst.label or dst.fieldname)
	return filled
