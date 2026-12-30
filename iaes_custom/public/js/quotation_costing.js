// Import Costing on the customer Quotation
console.log("[IAES] Quotation costing script, build import-costing 2026-12-30.1");

frappe.ui.form.on("Quotation", {
	setup(frm) {
		// Cancelling a Quotation must not offer to cancel its Costing Sheet as well
		const ignore = frm.ignore_doctypes_on_cancel_all || [];
		if (!ignore.includes("Costing Sheet")) ignore.push("Costing Sheet");
		frm.ignore_doctypes_on_cancel_all = ignore;
	},
	async validate(frm) {
		// Amend copies the Costing Sheet link. If that sheet was cancelled, Frappe
		// refuses to save ("Cannot link cancelled document") and the field is
		// read-only, so move the link to the amended sheet, or clear it. This has to
		// happen here: the server checks links before any hook of ours runs.
		const old = frm.doc.costing_sheet;
		if (frm.doc.docstatus !== 0 || !old) return;
		let live;
		try {
			const r = await frappe.call({
				method: "iaes_custom.import_costing.doctype.costing_sheet.costing_sheet.current_sheet",
				args: { costing_sheet: old },
			});
			live = r && r.message;
		} catch (e) {
			console.error("[IAES] costing sheet lookup", e); // never let this stop the save
		}
		if (!live || live.name === old) return;
		frm.doc.costing_sheet = live.name || null;
		frm.refresh_field("costing_sheet");
		let msg = __("Costing Sheet {0} is cancelled and has no newer version, so its link was removed from this Quotation.", [old]);
		if (live.name) {
			msg = __("Costing Sheet {0} is cancelled, so this Quotation now links to {1}. The lines and prices were not changed.", [old, live.name]);
			msg += " " + (live.docstatus === 1
				? __("To bring in its prices, click Refresh from Costing Sheet.")
				: __("{0} is still a draft; its prices come in when it is submitted.", [live.name]));
		}
		frappe.show_alert({ message: msg, indicator: "orange" }, 15);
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
