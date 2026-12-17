// Copyright (c) 2026, Alex and contributors
// Costing Sheet form. All calculation happens on the server when the sheet is saved.

const IAES_COSTING_BUILD = "import-costing 2026-12-02.1";
console.log("[IAES] Costing Sheet script loaded, build " + IAES_COSTING_BUILD);

frappe.ui.form.on("Costing Sheet", {
	setup(frm) {
		// Cancelling a sheet must never offer to cancel its customer Quotation
		// (or a Sales Order made from it) through Frappe's "Cancel All" box.
		frm.ignore_doctypes_on_cancel_all = ["Quotation"];
		frm.set_query("award_override", "imported_items", (doc) => ({
			filters: { name: ["in", (doc.shipments || []).map((s) => s.supplier)] },
		}));
		frm.set_query("supplier", "offers", (doc) => ({
			filters: { name: ["in", (doc.shipments || []).map((s) => s.supplier)] },
		}));
		frm.set_query("supplier_quotation", "shipments", (doc) => ({
			filters: { opportunity: doc.opportunity, docstatus: ["<", 2] },
		}));
		frm.set_query("labour_rate", "labour_items", () => ({ filters: { disabled: 0 } }));
		// Award to Supplier on a Local Goods row: only suppliers with a local offer for that Item
		frm.set_query("award_override", "local_items", (doc, cdt, cdn) => {
			const row = locals[cdt][cdn];
			const sups = (doc.local_offers || [])
				.filter((o) => o.item_code && o.item_code === row.item_code)
				.map((o) => o.supplier);
			return { filters: { name: ["in", sups.length ? sups : [""]] } };
		});
		frm.set_query("supplier_quotation", "local_offers", (doc) => ({
			filters: { opportunity: doc.opportunity, docstatus: ["<", 2] },
		}));
	},

	refresh(frm) {
		show_section_help(frm);
		if (frm.doc.__onload && frm.doc.__onload.checks_html !== undefined) {
			frm.get_field("checks_html").$wrapper.html(frm.doc.__onload.checks_html);
		}
		if (frm.doc.__onload && frm.doc.__onload.buildup_html !== undefined) {
			frm.get_field("buildup_html").$wrapper.html(frm.doc.__onload.buildup_html);
		}
		if (frm.doc.__onload && frm.doc.__onload.connections_html !== undefined) {
			frm.get_field("connections_html").$wrapper.html(frm.doc.__onload.connections_html);
		}
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			if (frm.doc.quotation_type !== "Installation only") {
				frm.add_custom_button(__("Items from RFQ"), () => run(frm, "get_rfq_items",
					{}, (n) => __("{0} item(s) added", [n])), __("Get"));
				frm.add_custom_button(__("Items from Opportunity"), () => run(frm, "get_opportunity_items",
					{}, (n) => __("{0} item(s) added", [n])), __("Get"));
				frm.add_custom_button(__("Supplier Quotations"), () => run(frm, "get_supplier_quotations",
					{}, (n) => __("{0} Supplier Quotation(s) added", [n])), __("Get"));
			}
			frm.add_custom_button(__("Installation Template"), () => apply_template(frm), __("Get"));
			// mark dirty first: otherwise Frappe skips the save ("No changes in document")
			// and new rates in Costing Settings are never picked up
			frm.add_custom_button(__("Recalculate"), () => {
				frm.dirty();
				frm.save();
			});
		}
		if (frm.doc.docstatus === 0) {
			add_bulk_button(frm, "imported_items", true);
			add_bulk_button(frm, "local_items", false);
			add_shipments_bulk_button(frm);
		}
		const live = (frm.doc.__onload && frm.doc.__onload.live_quotation) || {};
		if (frm.doc.docstatus === 1 && (!live.name || live.docstatus === 2)) {
			frm.add_custom_button(__("Quotation"), () => make_quotation(frm), __("Create"));
			frm.page.set_inner_btn_group_as_primary(__("Create"));
		}
		if (frm.doc.docstatus === 1 && live.name && live.docstatus !== 2) {
			frm.add_custom_button(__("Update Quotation"), () => update_quotation(frm, live));
		}
		const open_q = live.name || frm.doc.quotation;
		if (open_q) {
			frm.add_custom_button(__("Open Quotation"), () => frappe.set_route("Form", "Quotation", open_q));
		}
		frm.set_df_property("override_approved", "read_only",
			!frappe.user.has_role(frm.doc.__onload?.approver_role || "Sales Manager"));
	},

	quotation_type: show_section_help,
});

function show_section_help(frm) {
	const map = {
		"Supply only": __("Sections A (imported), B (local) and E (other) are costed."),
		"Supply & Installation": __("All sections A to E are costed."),
		"Installation only": __("Sections B (optional local goods), C (labour), D (site) and E (other) are costed."),
	};
	if (frm.doc.error_count) {
		frm.dashboard.set_headline(
			__("{0} blocking check(s) - see the Summary tab.", [frm.doc.error_count]), "red");
	} else if (frm.doc.quotation_type) {
		frm.dashboard.set_headline(map[frm.doc.quotation_type] || "", "blue");
	}
}

function run(frm, method, args, msg) {
	const go = () => frm.call({ doc: frm.doc, method, args, freeze: true }).then((r) => {
		frm.reload_doc();
		frappe.show_alert({ message: msg(r.message || 0), indicator: "green" });
	});
	frm.is_dirty() ? frm.save().then(go) : go();
}

// Set margin (and, for imported items, the freight method) on many rows at once:
// tick the rows in the grid, then press the button under the grid.
function add_bulk_button(frm, table, with_freight) {
	const grid = frm.fields_dict[table] && frm.fields_dict[table].grid;
	if (!grid || grid.__iaes_bulk) return;
	grid.__iaes_bulk = true;
	grid.add_custom_button(__("Set for Selected Rows"), () => bulk_dialog(frm, table, with_freight));
}

function bulk_dialog(frm, table, with_freight) {
	if (frm.doc.docstatus !== 0) return;
	const grid = frm.fields_dict[table].grid;
	let rows = grid.get_selected_children();
	const all = !rows.length;
	if (all) rows = frm.doc[table] || [];
	if (!rows.length) {
		frappe.msgprint(__("There are no rows in this table yet."));
		return;
	}
	const fields = [
		{ fieldtype: "HTML", options: `<p class="text-muted">${all
			? __("No rows ticked: this will change all {0} rows. Tick rows in the grid first to change only those.", [rows.length])
			: __("{0} ticked row(s) will be changed.", [rows.length])}</p>` },
		{ fieldname: "margin", fieldtype: "Percent", label: __("Margin %"),
			description: __("Leave blank to keep each row's margin.") },
		{ fieldname: "clear_margin", fieldtype: "Check", label: __("Clear margin (use the group or section margin)") },
	];
	if (with_freight) {
		fields.push(
			{ fieldname: "freight_method", fieldtype: "Select", label: __("Freight Method"), default: "Leave as is",
				options: ["Leave as is", "As supplier row", "DHL Table", "Per kg", "Fixed", "Included in price"].join("\n") },
			{ fieldname: "freight_value", fieldtype: "Currency", label: __("Freight Rate per kg (TZS)"),
				depends_on: "eval:doc.freight_method=='Per kg'",
				description: __("Blank = the supplier row's rate or the origin rate. A fixed amount is typed on each row.") },
		);
	}
	const d = new frappe.ui.Dialog({
		title: __("Set for Selected Rows"),
		fields,
		primary_action_label: __("Apply and Save"),
		primary_action(v) {
			const has_margin = v.margin !== undefined && v.margin !== null && v.margin !== "";
			rows.forEach((r) => {
				if (v.clear_margin) r.margin_override = 0;
				else if (has_margin) r.margin_override = flt(v.margin);
				if (with_freight && v.freight_method && v.freight_method !== "Leave as is") {
					r.freight_method = v.freight_method === "As supplier row" ? "" : v.freight_method;
					if (v.freight_method === "Per kg") r.freight_value = flt(v.freight_value);
					else if (v.freight_method !== "Fixed") r.freight_value = 0;
				}
			});
			d.hide();
			frm.dirty();
			frm.save();
		},
	});
	d.show();
}

// Shipments: type a figure once and copy it down the column, to the ticked
// supplier rows or to all of them. A box left blank leaves that column as it is.
const SHIPMENT_BULK_FIELDS = [
	["freight_value", __("Freight Rate per kg / Fixed Amount (TZS)")],
	["tbs_amount", __("TBS (TZS)")],
	["port_charges", __("Port Charges (TZS)")],
	["handling_charges", __("Swissport (air) / Port Handling (sea) (TZS)")],
	["clearing_amount", __("Clearing / Agency Amount (TZS)")],
	["transport_amount", __("Local Transport Amount (TZS)")],
	["other_fixed", __("Storage, Guarantee and Other (TZS)")],
];

function add_shipments_bulk_button(frm) {
	const grid = frm.fields_dict.shipments && frm.fields_dict.shipments.grid;
	if (!grid || grid.__iaes_bulk) return;
	grid.__iaes_bulk = true;
	grid.add_custom_button(__("Fill Columns for Selected Rows"), () => shipments_bulk_dialog(frm));
}

function shipments_bulk_dialog(frm) {
	if (frm.doc.docstatus !== 0) return;
	let rows = frm.fields_dict.shipments.grid.get_selected_children();
	const all = !rows.length;
	if (all) rows = frm.doc.shipments || [];
	if (!rows.length) {
		frappe.msgprint(__("There are no supplier rows yet."));
		return;
	}
	const fields = [
		{ fieldtype: "HTML", options: `<p class="text-muted">${all
			? __("No rows ticked: this fills all {0} supplier rows. Tick rows first to fill only those.", [rows.length])
			: __("{0} ticked supplier row(s) will be filled.", [rows.length])}
			${__("Leave a box blank to keep what each row has. Type 0 to clear a column.")}</p>` },
		{ fieldname: "freight_method", fieldtype: "Select", label: __("Freight Method"), default: "Leave as is",
			options: ["Leave as is", "Automatic (blank)", "DHL Table", "Per kg", "Fixed"].join("\n") },
	];
	SHIPMENT_BULK_FIELDS.forEach(([fieldname, label]) => fields.push({ fieldname, label, fieldtype: "Currency" }));
	const d = new frappe.ui.Dialog({
		title: __("Fill Columns for Selected Rows"),
		fields,
		primary_action_label: __("Apply and Save"),
		primary_action() {
			const v = d.get_values(true) || {};
			const typed = (f) => {
				const raw = d.get_field(f).get_input_value ? d.get_field(f).get_input_value() : v[f];
				return raw !== undefined && raw !== null && String(raw).trim() !== "";
			};
			rows.forEach((r) => {
				if (v.freight_method && v.freight_method !== "Leave as is") {
					r.freight_method = v.freight_method === "Automatic (blank)" ? "" : v.freight_method;
				}
				SHIPMENT_BULK_FIELDS.forEach(([f]) => {
					if (typed(f)) r[f] = flt(v[f]);
				});
			});
			d.hide();
			frm.dirty();
			frm.save();
		},
	});
	d.show();
}

function apply_template(frm) {
	const groups = (frm.doc.selling_groups || []).map((g) => g.group_name);
	const d = new frappe.ui.Dialog({
		title: __("Apply Installation Template"),
		fields: [
			{ fieldname: "template", fieldtype: "Link", options: "Installation Template", label: __("Template"), reqd: 1 },
			{ fieldname: "selling_group", fieldtype: "Autocomplete", options: groups, label: __("Selling Group (optional)"),
				description: __("Put the rows inside a selling line, e.g. the box they belong to.") },
		],
		primary_action_label: __("Apply"),
		primary_action(v) {
			d.hide();
			run(frm, "apply_installation_template", v, (n) => __("{0} row(s) added", [n]));
		},
	});
	d.show();
}

function make_quotation(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Make Quotation"),
		fields: [{
			fieldname: "mode", fieldtype: "Select", label: __("Layout"), options: "Grouped\nItemised", default: "Grouped",
			description: __("Grouped: rows with a Selling Group become one line per group. Itemised: every goods row is its own line. Labour and site costs outside a group are one lump-sum line."),
		}, {
			fieldname: "currency", fieldtype: "Link", options: "Currency", label: __("Quotation Currency"),
			default: frm.doc.quotation_currency || "",
			description: __("Leave blank for the company currency. Prices are converted at this sheet's rate for that currency (see Quotation Exchange Rate)."),
		}],
		primary_action_label: __("Create"),
		primary_action(v) {
			d.hide();
			frappe.call({
				method: "iaes_custom.import_costing.doctype.costing_sheet.costing_sheet.make_quotation",
				args: { source_name: frm.doc.name, mode: v.mode, currency: v.currency || "" },
				freeze: true,
			}).then((r) => r.message && frappe.set_route("Form", "Quotation", r.message));
		},
	});
	d.show();
}

function update_quotation(frm, live) {
	if (live.docstatus === 1) {
		frappe.msgprint({
			title: __("Quotation is submitted"),
			indicator: "orange",
			message: __("Quotation {0} is submitted and may already be with the customer, so it is not changed here. To send the new prices: open {0}, click Cancel, then Amend, save the amended Quotation, and come back to click Update Quotation.", [live.name]),
		});
		return;
	}
	const d = new frappe.ui.Dialog({
		title: __("Update Quotation {0}", [live.name]),
		fields: [{
			fieldname: "mode", fieldtype: "Select", label: __("Layout"), options: "Grouped\nItemised",
			default: frm.doc.quotation_layout || "Grouped",
			description: __("The lines of the Draft Quotation are replaced with the prices on this sheet. Customer, terms and taxes on the Quotation are kept. Lines added or edited by hand on the Quotation are replaced."),
		}, {
			fieldname: "currency", fieldtype: "Link", options: "Currency", label: __("Quotation Currency"),
			default: frm.doc.quotation_currency || "",
			description: __("Leave blank for the company currency. Prices are converted at this sheet's rate for that currency (see Quotation Exchange Rate)."),
		}],
		primary_action_label: __("Update"),
		primary_action(v) {
			d.hide();
			frappe.call({
				method: "iaes_custom.import_costing.doctype.costing_sheet.costing_sheet.update_quotation",
				args: { source_name: frm.doc.name, mode: v.mode, currency: v.currency || "" },
				freeze: true,
			}).then((r) => {
				if (!r.message) return;
				frappe.show_alert({ message: __("Quotation {0} updated", [r.message]), indicator: "green" });
				frm.reload_doc();
			});
		},
	});
	d.show();
}

// keep qty in view while typing; everything else recalculates on save
frappe.ui.form.on("Costing Imported Item", {
	qty_per_set(frm, cdt, cdn) {
		const r = locals[cdt][cdn];
		frappe.model.set_value(cdt, cdn, "qty", flt(r.qty_per_set) * flt(frm.doc.sets || 1));
	},
});

frappe.ui.form.on("Costing Labour Item", {
	people: labour_amount, days: labour_amount, day_rate: labour_amount,
});

function labour_amount(frm, cdt, cdn) {
	const r = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "amount", flt(r.people) * flt(r.days) * flt(r.day_rate));
}
