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
