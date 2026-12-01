// Import Costing on the customer Quotation
console.log("[IAES] Quotation costing script, build import-costing 2026-12-01.4");

frappe.ui.form.on("Quotation", {
	setup(frm) {
		// Cancelling a Quotation must not offer to cancel its Costing Sheet as well
		const ignore = frm.ignore_doctypes_on_cancel_all || [];
		if (!ignore.includes("Costing Sheet")) ignore.push("Costing Sheet");
		frm.ignore_doctypes_on_cancel_all = ignore;
	},
	refresh(frm) {
		if (frm.doc.docstatus !== 0 || frm.is_new() || !frm.doc.costing_sheet) return;
		frm.add_custom_button(__("Refresh from Costing Sheet"), () => {
			const go = () => frappe.call({
				method: "iaes_custom.import_costing.doctype.costing_sheet.costing_sheet.update_quotation",
				args: { source_name: frm.doc.costing_sheet },
				freeze: true,
			}).then(() => {
				frm.reload_doc();
				frappe.show_alert({ message: __("Lines refreshed from {0}", [frm.doc.costing_sheet]), indicator: "green" });
			});
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save or discard your changes on this Quotation first."));
				return;
			}
			frappe.confirm(
				__("Replace the lines of this Quotation with the current prices on Costing Sheet {0}? Lines you added or edited here by hand will be replaced.", [frm.doc.costing_sheet]),
				go
			);
		});
	},
});
