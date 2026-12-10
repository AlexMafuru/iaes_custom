// Supplier Quotation: do not fill in the company's default purchase tax template.
// Costing Sheets read only the item rates (before tax) from a Supplier Quotation,
// so the automatic VAT row only got in the way. A user can still pick a
// Purchase Taxes and Charges Template on the Supplier Quotation by hand.
// Purchase Orders and Purchase Invoices keep the default template.
console.log("[IAES] Supplier Quotation: no default VAT, build 2026-12-10.1");

function iaes_skip_default_taxes(frm) {
	if (frm.cscript && !frm.cscript.__iaes_no_default_taxes) {
		// ERPNext calls apply_default_taxes on a new form and when the company changes
		frm.cscript.apply_default_taxes = function () {};
		frm.cscript.__iaes_no_default_taxes = true;
	}
}

frappe.ui.form.on("Supplier Quotation", {
	setup(frm) {
		iaes_skip_default_taxes(frm);
	},
	onload(frm) {
		iaes_skip_default_taxes(frm);
	},
});
