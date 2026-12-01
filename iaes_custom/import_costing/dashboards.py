# Copyright (c) 2026, IAES and contributors
"""Adds Costing Sheet to the Opportunity form's Connections tab."""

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
