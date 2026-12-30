# Copyright (c) 2026, IAES and contributors
"""Adds Costing Sheet to the Opportunity and Quotation Connections tabs."""

from frappe import _


def get_opportunity_dashboard_data(data=None):
	# ERPNext's own Opportunity dashboard links by the field "opportunity",
	# which is also the Costing Sheet's link field, so no mapping is needed.
	data = data or {}
	data.setdefault("fieldname", "opportunity")
	data.setdefault("transactions", [])
	for group in data["transactions"]:
		if "Costing Sheet" in group.get("items", []):
			return data
	data["transactions"].append({
		"label": _("Costing"),
		"items": ["Costing Sheet"],
	})
	return data


def get_quotation_dashboard_data(data=None):
	# A Quotation and its Costing Sheet point at each other: the Quotation's
	# custom field "costing_sheet" (set by Make Quotation) and the sheet's field
	# "quotation". Use the Quotation's own field first; when it is empty
	# (its sheet was cancelled and not amended) fall back to sheets whose
	# "quotation" field names this Quotation.
	data = data or {}
	data.setdefault("fieldname", "prevdoc_docname")
	data.setdefault("transactions", [])
	data.setdefault("non_standard_fieldnames", {})["Costing Sheet"] = "quotation"
	data.setdefault("internal_and_external_links", {})["Costing Sheet"] = "costing_sheet"
	for group in data["transactions"]:
		if "Costing Sheet" in group.get("items", []):
			return data
	data["transactions"].append({
		"label": _("Costing"),
		"items": ["Costing Sheet"],
	})
	return data
