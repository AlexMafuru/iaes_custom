// Import Costing: "Create > Costing Sheet" on the Opportunity
console.log("[IAES] Opportunity costing button, build import-costing 2026-12-01.1");

function iaes_new_costing_sheet(frm) {
	frappe.new_doc("Costing Sheet", {
		opportunity: frm.doc.name,
		company: frm.doc.company,
	});
}

frappe.ui.form.on("Opportunity", {
	refresh(frm) {
		// The "+" next to Costing Sheet on the Connections tab opens a new
		// sheet the same way as Create > Costing Sheet.
		frm.make_methods = Object.assign(frm.make_methods || {}, {
			"Costing Sheet": () => iaes_new_costing_sheet(frm),
		});
		if (frm.is_new() || frm.doc.status === "Lost") return;
		frm.add_custom_button(__("Costing Sheet"), () => iaes_new_costing_sheet(frm), __("Create"));
		frappe.db.count("Costing Sheet", { filters: { opportunity: frm.doc.name, docstatus: ["<", 2] } }).then((n) => {
			if (n) {
				frm.add_custom_button(__("Costing Sheets ({0})", [n]), () =>
					frappe.set_route("List", "Costing Sheet", { opportunity: frm.doc.name }), __("View"));
			}
		});
	},
});
