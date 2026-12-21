# Copyright (c) 2026, Alex and contributors
# For license information, please see license.txt
"""Costing Sheet: one costing per Opportunity, sections A to E.

All arithmetic lives in iaes_custom.import_costing.engine (pure Python, tested
against the Excel v3 model). This controller only moves data between the
document and the engine, applies defaults from Costing Settings, and guards
submit / Make Quotation.
"""

import json
from urllib.parse import quote

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, date_diff, escape_html, flt, getdate, nowdate

from iaes_custom.import_costing import engine
from iaes_custom.import_costing.quotation import copy_opportunity_details

PCT = 100.0  # Percent fields hold 0-100; the engine works in fractions

SECTION_MARGIN_KEYS = (("a", "imported"), ("b", "local"), ("c", "labour"), ("d", "site"), ("e", "other"))


def get_settings():
	return frappe.get_cached_doc("Costing Settings")


class CostingSheet(Document):
	# ------------------------------------------------------------ hooks
	def onload(self):
		self.set_onload("approver_role", get_settings().approver_role or "Sales Manager")
		# checks_html is an HTML field, which Frappe does not store: send the rendered
		# list with the form so the Summary tab can show it
		self.set_onload("checks_html", render_checks(json.loads(self.checks_json or "[]")))
		self.fill_quotation_currency_totals()
		self.set_onload("buildup_html", render_buildup(self))
		if self.docstatus == 1:
			qname, state = find_quotation(self)
			self.set_onload("live_quotation", {"name": qname, "docstatus": state})
		try:
			self.set_onload("connections_html", render_connections(self))
		except Exception:
			# never let the Connections tab stop the sheet from opening
			frappe.log_error(title="Costing Sheet: Connections tab")
			self.set_onload("connections_html", "")

	def before_insert(self):
		self.set_margin_defaults(force=True)

	def validate(self):
		self.settings = get_settings()
		self._fx_cache = None
		self.set_title()
		self.set_customer_industry()
		self.set_margin_defaults()
		self.validate_override_permission()
		self.set_shipment_defaults()
		self.award_local_offers()
		self.calculate()
		self.set_quotation_currency()
		self.set_status()

	def before_update_after_submit(self):
		# Quotation Currency may be changed on a submitted sheet
		self.settings = get_settings()
		self._fx_cache = None
		self.set_quotation_currency()

	def before_submit(self):
		if cint(self.error_count) and not cint(self.override_approved):
			frappe.throw(
				_(
					"This costing has {0} blocking check(s). Clear them, or ask a {1} to approve an override."
				).format(self.error_count, self.settings.approver_role or "Sales Manager"),
				title=_("Costing blocked"),
			)

	def on_submit(self):
		self.db_set("status", "Ready")
		self.refresh_draft_quotation()

	def refresh_draft_quotation(self):
		"""After an amended sheet is submitted, bring its Draft Quotation up to date.
		A submitted Quotation is left alone and the user is told how to revise it.
		Nothing here may stop the sheet from being submitted."""
		qname, state = find_quotation(self)
		if not qname or state == 2:
			if self.quotation:  # carried over from the sheet this one amends
				self.db_set("quotation", None)
			return
		if state == 1:
			self.db_set("quotation", qname)
			frappe.msgprint(
				_(
					"Quotation {0} is submitted, so it was not changed. To send the new prices: "
					"open {0}, Cancel, then Amend it, and click Update Quotation on this sheet."
				).format(qname),
				title=_("Quotation not updated"),
				indicator="orange",
			)
			return
		try:
			frappe.db.savepoint("costing_quotation_refresh")
			refresh_quotation(self)
			frappe.msgprint(
				_("Draft Quotation {0} was updated with the new prices.").format(qname),
				indicator="green",
				alert=True,
			)
		except Exception as e:
			frappe.db.rollback(save_point="costing_quotation_refresh")
			frappe.clear_last_message()
			self.db_set("quotation", qname)
			frappe.msgprint(
				_(
					"The sheet is submitted, but Draft Quotation {0} could not be updated: {1}. "
					"Fix that and click Update Quotation."
				).format(qname, escape_html(str(e))),
				title=_("Quotation not updated"),
				indicator="orange",
			)

	def on_cancel(self):
		# A submitted Quotation made from this sheet points back at it. That must
		# not stop the sheet from being cancelled and amended, and the Quotation
		# (with anything made from it) is left as it is. Sales revise it on their
		# own when the customer must get new prices.
		ignored = list(self.get("ignore_linked_doctypes") or [])
		if "Quotation" not in ignored:
			ignored.append("Quotation")
		self.ignore_linked_doctypes = tuple(ignored)
		self.db_set("status", "Cancelled")

	# ------------------------------------------------------------ defaults
	def set_title(self):
		if not self.title:
			self.title = (
				f"{self.customer_name or self.party_name or self.opportunity} - {self.quotation_type}"
			)

	def set_customer_industry(self):
		"""Industry of the Opportunity's Customer or Lead, else the Opportunity's own."""
		industry = None
		if self.opportunity:
			opp = frappe.db.get_value(
				"Opportunity", self.opportunity, ["opportunity_from", "party_name"], as_dict=True
			)
			if opp and opp.opportunity_from in ("Customer", "Lead") and opp.party_name:
				if frappe.get_meta(opp.opportunity_from).has_field("industry"):
					industry = frappe.db.get_value(opp.opportunity_from, opp.party_name, "industry")
			if not industry and frappe.get_meta("Opportunity").has_field("industry"):
				industry = frappe.db.get_value("Opportunity", self.opportunity, "industry")
		self.customer_industry = industry or None

	def set_margin_defaults(self, force=False):
		s = get_settings()
		for sec, key in SECTION_MARGIN_KEYS:
			if force or self.get("margin_" + sec) in (None, ""):
				self.set("margin_" + sec, flt(s.get("margin_" + key)))
			# the minimum always follows Costing Settings
			self.set("min_margin_" + sec, flt(s.get("min_margin_" + key)))

	def validate_override_permission(self):
		if not self.has_value_changed("override_approved"):
			return
		if cint(self.override_approved):
			role = self.settings.approver_role or "Sales Manager"
			if role not in frappe.get_roles() and frappe.session.user != "Administrator":
				frappe.throw(_("Only a {0} can approve an override.").format(role))
			self.override_by = frappe.session.user
		else:
			self.override_by = None

	def quotation_rate(self):
		"""(currency, rate) for the customer Quotation: company currency per 1 unit
		of the Quotation Currency. Uses the rate this sheet applies to that currency
		on its Shipments (buffer included), else the FX table. Rate 0 = no rate."""
		cc = self.company_currency()
		cur = self.quotation_currency or cc
		if cur == cc:
			return cur, 1.0
		for sh in self.shipments:
			if sh.currency == cur and flt(sh.fx_rate):
				return cur, flt(sh.fx_rate)
		if getattr(self, "settings", None) is None:
			self.settings = get_settings()
		r = self.fx_table().get(cur)
		if r and flt(r.rate):
			return cur, flt(r.rate) * (1 + flt(r.buffer_pct) / PCT)
		return cur, 0.0

	def set_quotation_currency(self):
		cur, rate = self.quotation_rate()
		if cur == self.company_currency():
			self.quotation_fx_rate = 0
			self.total_selling_qc = self.vat_amount_qc = self.total_incl_vat_qc = 0
			return
		self.quotation_fx_rate = rate
		if not rate:
			self.total_selling_qc = self.vat_amount_qc = self.total_incl_vat_qc = 0
			frappe.msgprint(
				_("No exchange rate for {0}. Add it to Costing Settings or Currency Exchange.").format(cur),
				indicator="orange",
				alert=True,
			)
			return
		self.total_selling_qc = flt(self.total_selling) / rate
		self.vat_amount_qc = flt(self.vat_amount) / rate
		self.total_incl_vat_qc = flt(self.total_incl_vat) / rate

	def fill_quotation_currency_totals(self):
		"""On a sheet not saved since its Quotation Currency was set, the stored
		Quotation Currency totals are still 0. Fill them for display (not saved)."""
		if not self.quotation_currency or flt(self.total_selling_qc):
			return
		cur, rate = buildup_quotation_currency(self)
		if not cur:
			return
		self.quotation_fx_rate = rate
		self.total_selling_qc = flt(self.total_selling) / rate
		self.vat_amount_qc = flt(self.vat_amount) / rate
		self.total_incl_vat_qc = flt(self.total_incl_vat) / rate

	def company_currency(self):
		if self.company:
			return frappe.get_cached_value("Company", self.company, "default_currency") or "TZS"
		return "TZS"

	def fx_table(self):
		"""Rate per currency: the newer of the Costing Settings row and the latest
		ERPNext Currency Exchange record (currency -> company currency) dated on or
		before the costing date. The FX buffer always comes from Costing Settings."""
		if getattr(self, "_fx_cache", None) is not None:
			return self._fx_cache
		to_cur = self.company_currency()
		on = self.costing_date or nowdate()
		out = {}
		for r in self.settings.exchange_rates:
			out[r.currency] = frappe._dict(
				currency=r.currency,
				rate=flt(r.rate),
				buffer_pct=flt(r.buffer_pct),
				rate_date=r.rate_date,
				source=_("Costing Settings"),
			)
		wanted = {sh.currency for sh in self.shipments if sh.currency and sh.currency != to_cur}
		wanted.update(o.currency for o in self.local_offers if o.currency and o.currency != to_cur)
		wanted.update(out.keys())
		for cur in wanted:
			ce = latest_currency_exchange(cur, to_cur, on)
			if not ce:
				continue
			have = out.get(cur)
			if have and have.rate_date and getdate(have.rate_date) >= getdate(ce.date):
				continue
			out[cur] = frappe._dict(
				currency=cur,
				rate=flt(ce.exchange_rate),
				buffer_pct=flt(have.buffer_pct) if have else 0,
				rate_date=ce.date,
				source=_("Currency Exchange {0}").format(ce.name),
			)
		self._fx_cache = out
		return out

	def set_shipment_defaults(self):
		s = self.settings
		fx = self.fx_table()
		company_currency = self.company_currency()
		for sh in self.shipments:
			if sh.currency == company_currency:
				sh.fx_rate = 1
			elif sh.currency in fx:
				r = fx[sh.currency]
				sh.fx_rate = flt(r.rate) * (1 + flt(r.buffer_pct) / PCT)
			else:
				sh.fx_rate = 0
			if not sh.origin and sh.supplier:
				sh.origin = frappe.get_cached_value("Supplier", sh.supplier, "country")
			sh.zone = cint(frappe.get_cached_value("Country", sh.origin, "dhl_zone")) if sh.origin else 0
			if not cint(sh.charges_set):
				self.set_shipment_charges(sh)
			if cint(sh.use_default_charges):
				sh.insurance_pct = flt(s.insurance_pct)
				sh.clearing_pct = flt(s.clearing_pct)
				sh.transport_pct = flt(s.transport_pct)
				sh.psi_amount = flt(s.psi_amount)
			sh.fixed_charges = (
				flt(sh.tbs_amount) + flt(sh.port_charges) + flt(sh.handling_charges) + flt(sh.other_fixed)
			)

	def set_shipment_charges(self, sh):
		"""Fill a shipment's TZS charges once, then leave them to the user.

		On a row that follows Costing Settings, empty charges take TBS, port
		charges, storage + guarantee and the DHL fee from settings, so rows saved
		before the charges were split keep the total settings gave them (the DHL
		fee is new and only counts on DHL freight). A row with its own typed
		lump sum keeps it under Other."""
		s = self.settings
		parts = ("tbs_amount", "port_charges", "handling_charges", "other_fixed")
		if not cint(sh.use_default_charges):
			if flt(sh.fixed_charges) and not any(flt(sh.get(f)) for f in parts):
				sh.other_fixed = flt(sh.fixed_charges)
		else:
			defaults = dict(
				tbs_amount=flt(s.tbs_amount),
				port_charges=flt(s.port_amount),
				other_fixed=flt(s.storage_amount) + flt(s.guarantee_amount),
				dhl_service_fee=flt(s.dhl_service_fee),
			)
			for f, v in defaults.items():
				if not flt(sh.get(f)):
					sh.set(f, v)
		sh.charges_set = 1

	def award_local_offers(self):
		"""Convert local offers to the company currency and cost each Local Goods row at
		its awarded offer (cheapest, or the row's Award to Supplier). Rows with no
		matching offer keep the unit cost typed on them, so older sheets are unchanged."""
		self._local_warnings = []
		if not self.local_offers:
			for row in self.local_items:
				if row.awarded_supplier:
					self._clear_local_award(row)
			return
		fx = self.fx_table()
		cc = self.company_currency()
		for o in self.local_offers:
			if not o.currency or o.currency == cc:
				o.fx_rate = 1
			elif o.currency in fx:
				r = fx[o.currency]
				o.fx_rate = flt(r.rate) * (1 + flt(r.buffer_pct) / PCT)
			else:
				o.fx_rate = 0
			o.unit_cost = flt(o.unit_price) * flt(o.fx_rate)
		offers = [
			dict(item_code=o.item_code, supplier=o.supplier, unit_cost=flt(o.unit_cost))
			for o in self.local_offers
		]
		rows = [
			dict(idx=r.idx, item_code=r.item_code, award_override=r.award_override)
			for r in self.local_items
		]
		self._local_warnings = engine.award_local_offers(rows, offers)
		for o, d in zip(self.local_offers, offers, strict=True):
			o.awarded = d["awarded"]
			o.cheapest = d["cheapest"]
		for row, d in zip(self.local_items, rows, strict=True):
			if d["offer"] is None:
				if row.awarded_supplier:
					self._clear_local_award(row)
				continue
			won = self.local_offers[d["offer"]]
			if not row.supplier_note or row.supplier_note == row.awarded_supplier:
				row.supplier_note = won.supplier
			row.awarded_supplier = won.supplier
			row.cheapest_supplier = self.local_offers[d["cheapest_offer"]].supplier
			row.lowest_unit_cost = d["lowest_unit_cost"]
			row.supplier_quotation = won.supplier_quotation
			row.unit_cost = won.unit_cost

	def _clear_local_award(self, row):
		# the offers are gone: keep the last unit cost, now editable again
		if row.supplier_note == row.awarded_supplier:
			row.supplier_note = None
		row.awarded_supplier = row.cheapest_supplier = row.supplier_quotation = None
		row.lowest_unit_cost = 0

	# ------------------------------------------------------------ engine
	def engine_settings(self):
		s = self.settings
		return dict(
			dhl_table=dhl_table_from_settings(s),
			dhl_switch_weight=flt(s.dhl_switch_weight),
			block_freight_estimate=cint(s.block_freight_estimate),
		)

	def engine_data(self):
		s = self.settings
		origin_rates = {r.country: flt(r.rate_per_kg) for r in (s.origin_freight_rates or [])}
		auto_method = s.default_freight_method or engine.FREIGHT_PER_KG

		shipments = []
		for sh in self.shipments:
			incoterm = (sh.incoterm or "").upper()[:3]
			shipments.append(
				dict(
					idx=sh.idx,
					supplier=sh.supplier,
					currency=sh.currency,
					fx_rate=flt(sh.fx_rate),
					zone=cint(sh.zone),
					# supplier row first, then the sheet-wide method, else automatic
					freight_method=sh.freight_method or self.freight_method_all or "",
					freight_value=flt(sh.freight_value),
					default_rate_per_kg=origin_rates.get(sh.origin, 0.0),
					auto_method=auto_method,
					price_includes_freight=incoterm in engine.FREIGHT_INCLUDED_INCOTERMS,
					discount_pct=flt(sh.discount_pct) / PCT,
					default_duty_pct=flt(sh.default_duty_pct) / PCT,
					insurance_pct=flt(sh.insurance_pct) / PCT,
					clearing_pct=flt(sh.clearing_pct) / PCT,
					transport_pct=flt(sh.transport_pct) / PCT,
					clearing_amount=flt(sh.clearing_amount),
					transport_amount=flt(sh.transport_amount),
					psi=flt(sh.psi_amount),
					fixed_charges=flt(sh.fixed_charges),
					dhl_service_fee=flt(sh.dhl_service_fee),
				)
			)

		hs_codes = {o.hs_code for o in self.offers if o.hs_code}
		hs_register = {}
		if hs_codes:
			for r in frappe.get_all(
				"Customs Tariff Number",
				filters={"name": ("in", list(hs_codes))},
				fields=["name", "import_duty_pct", "idl_pct"],
			):
				hs_register[engine.normalise_key(r.name)] = dict(
					duty_pct=flt(r.import_duty_pct) / PCT,
					idl_pct=flt(r.idl_pct) / PCT,
				)

		offers = []
		for o in self.offers:
			typed = (o.duty_override or "").strip().rstrip("%")
			offers.append(
				dict(
					idx=o.idx,
					supplier=o.supplier,
					item_code=o.item_code,
					part_no=o.part_no,
					unit_price=flt(o.unit_price),
					unit_weight=flt(o.unit_weight),
					hs_code=o.hs_code,
					duty_pct=(flt(typed) / PCT) if typed else None,
					match_type=o.match_type or engine.MATCH_EXACT,
					engineer_confirmed=cint(o.engineer_confirmed),
				)
			)

		def margin_override(v):
			return (flt(v) / PCT) if flt(v) else None

		imported = [
			dict(
				idx=r.idx,
				item_code=r.item_code,
				part_no=r.part_no,
				qty_per_set=flt(r.qty_per_set),
				award_override=r.award_override or "",
				override_reason=r.override_reason,
				margin_override=margin_override(r.margin_override),
				selling_group=r.selling_group,
				freight_method=r.freight_method or "",
				freight_value=flt(r.freight_value),
			)
			for r in self.imported_items
		]
		local = [
			dict(
				idx=r.idx,
				item_code=r.item_code,
				description=r.description,
				qty_per_set=flt(r.qty_per_set),
				unit_cost=flt(r.unit_cost),
				margin_override=margin_override(r.margin_override),
				selling_group=r.selling_group,
			)
			for r in self.local_items
		]
		labour = [
			dict(
				idx=r.idx,
				people=r.people,
				days=r.days,
				day_rate=r.day_rate,
				per_set=cint(r.per_set),
				selling_group=r.selling_group,
			)
			for r in self.labour_items
		]
		site = [
			dict(
				idx=r.idx,
				qty=r.qty,
				days=r.days,
				rate=r.rate,
				per_set=cint(r.per_set),
				selling_group=r.selling_group,
			)
			for r in self.site_items
		]
		other = [
			dict(idx=r.idx, qty=r.qty, rate=r.rate, per_set=cint(r.per_set), selling_group=r.selling_group)
			for r in self.other_items
		]
		margins = {
			sec.upper(): (flt(self.get("margin_" + sec)) / PCT, flt(self.get("min_margin_" + sec)) / PCT)
			for sec, _key in SECTION_MARGIN_KEYS
		}
		return dict(
			quotation_type=self.quotation_type,
			sets=flt(self.sets) or 1,
			rates=dict(
				rdl_pct=flt(s.rdl_pct) / PCT, cpf_pct=flt(s.cpf_pct) / PCT, vat_pct=flt(s.vat_pct) / PCT
			),
			hs_register=hs_register,
			shipments=shipments,
			offers=offers,
			imported_items=imported,
			local_items=local,
			local_costs=dict(
				transport_amount=flt(self.get("local_transport_amount")),
				transport_pct=flt(self.get("local_transport_pct")) / PCT,
				other_amount=flt(self.get("local_other_amount")),
				other_pct=flt(self.get("local_other_pct")) / PCT,
			),
			labour_items=labour,
			site_items=site,
			other_items=other,
			margins=margins,
			group_margins={
				g.group_name: flt(g.margin) / PCT
				for g in self.selling_groups
				if g.group_name and flt(g.margin)
			},
			contingency_pct=flt(self.contingency_pct) / PCT,
		)

	def calculate(self):
		data = self.engine_data()
		res = engine.calculate(data, self.engine_settings())
		checks = res["checks"]
		self.add_document_checks(checks)

		# ---- write back section A
		for row, d in zip(self.imported_items, data["imported_items"], strict=True):
			row.qty = flt(row.qty_per_set) * res["sets"]
			for f in ("cheapest_supplier", "awarded_supplier"):
				row.set(f, d.get(f) or None)
			row.lowest_unit_cost = d.get("lowest_unit_cost", 0)
			row.unit_cost = d.get("unit_cost", 0)
			row.margin_used = flt(d.get("margin_used")) * PCT
			for f in ("unit_sp", "cost_per_set", "sp_per_set", "total_cost", "total_sp"):
				row.set(f, d.get(f, 0))
		for row, d in zip(self.offers, data["offers"], strict=True):
			row.qty = d.get("qty", 0)
			row.duty_used = flt(d.get("duty_used")) * PCT
			row.idl_used = flt(d.get("idl_used")) * PCT
			row.unit_landed_all = d.get("unit_all", 0)
			row.unit_landed_awarded = d.get("unit_awarded", 0)
			row.awarded = d.get("awarded", 0)
			row.matched_row = d.get("matched_row") or 0
		p1 = res["shipments"]["pass1"]
		p2 = res["shipments"]["pass2"]
		for sh in self.shipments:
			a, b = p2.get(sh.supplier) or {}, p1.get(sh.supplier) or {}
			for f in (
				"fob",
				"weight",
				"freight",
				"cif",
				"duty",
				"idl",
				"rdl",
				"cpf",
				"clearing",
				"transport",
				"fixed",
				"landed",
				"factor",
				"vat_info",
				"dhl_reference",
			):
				sh.set(f, flt(a.get(f)))
			sh.freight_method_used = a.get("freight_method") or ""
			sh.freight_estimate = 1 if a.get("freight_estimate") else 0
			sh.fob_all = flt(b.get("fob"))
			sh.landed_all = flt(b.get("landed"))

		# ---- B to E
		lc = res.get("local_costs") or {}
		self.local_goods_total = flt(lc.get("goods"))
		self.local_transport_total = flt(lc.get("transport"))
		self.local_other_total = flt(lc.get("other"))
		for row, d in zip(self.local_items, data["local_items"], strict=True):
			row.loaded_unit_cost = flt(d.get("loaded_unit_cost", d.get("unit_cost")))
			row.margin_used = flt(d.get("margin_used")) * PCT
			for f in ("unit_sp", "cost_per_set", "sp_per_set", "total_cost", "total_sp"):
				row.set(f, d.get(f, 0))
		for table, key in (
			("labour_items", "labour_items"),
			("site_items", "site_items"),
			("other_items", "other_items"),
		):
			for row, d in zip(self.get(table), data[key], strict=True):
				row.amount = d.get("amount", 0)
				row.sp_amount = d.get("sp_amount", 0)
				row.total_cost = d.get("total_cost", 0)

		# ---- totals
		for sec in "ABCDE":
			v = res["sections"].get(sec) or {}
			self.set("cost_" + sec.lower(), flt(v.get("cost")))
			self.set("sp_" + sec.lower(), flt(v.get("sp")))
		self.total_cost = res["total_cost"]
		self.total_selling = res["total_sp"]
		self.gross_profit = res["gross_profit"]
		self.gp_pct = res["gp_pct"] * PCT
		self.vat_amount = res["vat"]
		self.total_incl_vat = res["total_incl_vat"]

		# ---- selling groups
		groups = res["groups"]
		known = {g.group_name for g in self.selling_groups}
		for name in groups:
			if name not in known:
				self.append(
					"selling_groups", {"group_name": name, "item_code": self.settings.default_group_item}
				)
		for g in self.selling_groups:
			v = groups.get(g.group_name)
			g.qty = v["qty"] if v else 0
			g.rate = v["rate"] if v else 0
			g.amount = v["total_sp"] if v else 0
			g.cost = v["total_cost"] if v else 0

		self.set_margin_guide(checks)
		self.store_checks(checks)

	def set_margin_guide(self, checks):
		"""Suggested margin band from Costing Settings > Margin Guide. Warnings only."""
		s = self.settings
		rows = [r.as_dict() for r in (s.get("margin_guide") or [])]
		fob = sum(flt(sh.fob) for sh in self.shipments)
		text, warnings = engine.margin_guide(
			rows,
			self.customer_industry,
			self.total_selling,
			self.gp_pct,
			sp_a=self.sp_a,
			fob=fob,
			max_price_to_fob=flt(s.get("max_price_to_fob")),
		)
		self.margin_guide = text
		for msg in warnings:
			checks.append(dict(level=engine.WARNING, table="", idx=None, message=msg))

	def add_document_checks(self, checks):
		s = self.settings
		max_age = cint(s.fx_max_age_days)
		fx = self.fx_table()
		used = {sh.currency for sh in self.shipments if any(o.supplier == sh.supplier for o in self.offers)}
		cc = self.company_currency()
		used.update(o.currency for o in self.local_offers if o.currency and o.currency != cc)
		for cur in sorted(c for c in used if c in fx):
			r = fx[cur]
			if not r.rate_date:
				checks.append(
					dict(
						level=engine.ERROR,
						table="settings",
						idx=None,
						message=_("{0} exchange rate has no date in Costing Settings").format(cur),
					)
				)
			elif max_age and date_diff(self.costing_date or nowdate(), r.rate_date) > max_age:
				on = getdate(self.costing_date or nowdate())
				message = _(
					"{0} exchange rate dated {1} is more than {2} days before the Costing Date {3}. "
					"Only Currency Exchange records dated on or before the Costing Date are used: "
					"add a {0} rate dated between {4} and {3}, or move the Costing Date (Details tab) "
					"and add a {0} rate for it, then Recalculate"
				).format(
					cur,
					frappe.format(getdate(r.rate_date), "Date"),
					max_age,
					frappe.format(on, "Date"),
					frappe.format(add_days(on, -max_age), "Date"),
				)
				future = future_currency_exchange_dates(cur, self.company_currency(), on)
				if future:
					message += _(". Note: {0} Currency Exchange records are dated after the Costing Date ({1}) - check the year").format(
						cur, ", ".join(frappe.format(d, "Date") for d in future)
					)
				checks.append(
					dict(
						level=engine.ERROR,
						table="settings",
						idx=None,
						message=message,
					)
				)
		for o in self.local_offers:
			if flt(o.unit_price) > 0 and not flt(o.fx_rate):
				checks.append(
					dict(
						level=engine.ERROR,
						table="local_offers",
						idx=o.idx,
						message=_("No {0} exchange rate for local offer from {1}").format(
							o.currency, o.supplier
						),
					)
				)
		for idx, msg in getattr(self, "_local_warnings", None) or []:
			checks.append(dict(level=engine.WARNING, table="local_items", idx=idx, message=msg))
		if not self.opportunity:
			checks.append(dict(level=engine.ERROR, table="", idx=None, message=_("No Opportunity linked")))

	def store_checks(self, checks):
		# status text per imported row
		by_row = {}
		for c in checks:
			if c.get("table") == "imported_items" and c.get("idx"):
				by_row.setdefault(c["idx"], []).append(c["message"])
		# like the Excel Summary: flag lines whose awarded shipment has estimated freight
		estimated = {sh.supplier for sh in self.shipments if cint(sh.freight_estimate)}
		for row in self.imported_items:
			if row.awarded_supplier in estimated:
				by_row.setdefault(row.idx, []).append(
					_("Freight estimate - {0}").format(row.awarded_supplier)
				)
		for row in self.imported_items:
			msgs = by_row.get(row.idx)
			row.check_status = "; ".join(msgs)[:140] if msgs else "OK"

		self.error_count = sum(1 for c in checks if c["level"] == engine.ERROR)
		self.warning_count = sum(1 for c in checks if c["level"] == engine.WARNING)
		self.checks_json = json.dumps(checks)
		self.checks_html = render_checks(checks)

	def set_status(self):
		if self.docstatus == 0:
			self.status = (
				"Blocked" if cint(self.error_count) and not cint(self.override_approved) else "Draft"
			)

	# ------------------------------------------------------------ actions
	@frappe.whitelist()
	def get_supplier_quotations(self):
		"""Add every non-cancelled Supplier Quotation linked to the Opportunity, directly
		or through a Request for Quotation raised for it.

		Quotations from imported suppliers become a shipment row plus offers in
		A. Imported Goods. Quotations from local suppliers (see is_local_supplier)
		become Local Offers in B. Local Goods, with no import charges; each quoted Item
		gets a Local Goods row, moved over from A when it was only requested there.
		Local quotations that an earlier Get put into A are moved to B."""
		if not self.opportunity:
			frappe.throw(_("Set the Opportunity first."))
		moved_back = self._move_local_shipments_out()
		existing = {sh.supplier_quotation for sh in self.shipments if sh.supplier_quotation}
		existing.update(o.supplier_quotation for o in self.local_offers if o.supplier_quotation)
		names = set(
			frappe.get_all(
				"Supplier Quotation",
				filters={"opportunity": self.opportunity, "docstatus": ("<", 2)},
				pluck="name",
			)
		)
		rfqs = linked_rfqs(self.opportunity)
		if rfqs:
			names.update(
				frappe.get_all(
					"Supplier Quotation Item",
					filters={"request_for_quotation": ("in", rfqs), "docstatus": ("<", 2)},
					pluck="parent",
					distinct=True,
				)
			)
		sqs = frappe.get_all(
			"Supplier Quotation",
			filters={"name": ("in", list(names) or [""]), "docstatus": ("<", 2)},
			fields=["name", "supplier", "currency", "incoterm"],
			order_by="creation asc",
		)
		added = 0
		skipped = []  # (supplier quotation, part / item) of lines without a price
		local_sqs = []
		local_lines = {}  # item_code -> first priced SQ line, to create the Local Goods row
		for sq in sqs:
			if sq.name in existing:
				continue
			sq_doc = frappe.get_doc("Supplier Quotation", sq.name)
			priced = []
			for it in sq_doc.items:
				if flt(it.rate) > 0:
					priced.append(it)
				else:
					skipped.append((sq.name, it.manufacturer_part_no or it.item_code))
			if not priced:
				continue
			if is_local_supplier(sq.supplier, sq.currency, self.company):
				for it in priced:
					self.append(
						"local_offers",
						{
							"supplier": sq.supplier,
							"item_code": it.item_code,
							"description": frappe.utils.strip_html(it.description or it.item_name or "")[:500],
							"supplier_quotation": sq.name,
							"supplier_quotation_item": it.name,
							"currency": sq.currency,
							"unit_price": flt(it.rate) / (flt(it.conversion_factor) or 1),
						},
					)
					if it.item_code:
						local_lines.setdefault(it.item_code, it)
				local_sqs.append(sq.name)
				added += 1
				continue
			if not any(sh.supplier == sq.supplier for sh in self.shipments):
				self.append(
					"shipments",
					{
						"supplier": sq.supplier,
						"supplier_quotation": sq.name,
						"currency": sq.currency,
						"incoterm": sq.incoterm,
						"origin": frappe.get_cached_value("Supplier", sq.supplier, "country"),
						"use_default_charges": 1,
						"default_duty_pct": 10,
					},
				)
			for it in priced:
				self.append(
					"offers",
					{
						"supplier": sq.supplier,
						"item_code": it.item_code,
						"part_no": it.manufacturer_part_no or it.item_code,
						"description": frappe.utils.strip_html(it.description or it.item_name or "")[:500],
						"match_type": "Exact",
						"unit_price": flt(it.rate) / (flt(it.conversion_factor) or 1),
						"unit_weight": flt(it.weight_per_unit)
						or flt(frappe.get_cached_value("Item", it.item_code, "weight_per_unit")),
						"hs_code": frappe.get_cached_value("Item", it.item_code, "customs_tariff_number"),
						"supplier_quotation_item": it.name,
					},
				)
			added += 1
		moved, kept_in_a = self._add_local_rows(local_lines)
		notes = []
		if moved_back:
			notes.append(
				_("Moved from A. Imported Goods to B. Local Goods (local suppliers): {0}.").format(
					", ".join(escape_html(x) for x in moved_back)
				)
			)
		if local_sqs:
			notes.append(
				_("Local Supplier Quotations added to B. Local Goods: {0}.").format(
					", ".join(escape_html(x) for x in local_sqs)
				)
			)
		if moved:
			notes.append(
				_("Requested items moved from A to B: {0}.").format(", ".join(escape_html(x) for x in moved))
			)
		if kept_in_a:
			notes.append(
				_(
					"These items also have imported offers, so they stay in A and their local offers are "
					"not used yet: {0}. To buy them locally, delete the row in A and add the Item in B."
				).format(", ".join(escape_html(x) for x in kept_in_a))
			)
		if notes:
			frappe.msgprint("<br><br>".join(notes), title=_("Local suppliers"), indicator="blue")
		if skipped:
			frappe.msgprint(
				_("These supplier lines have no price and were not added as offers:")
				+ "<ul>{}</ul>".format(
					"".join(
						"<li>{}: {}</li>".format(escape_html(q), escape_html(part or ""))
						for q, part in skipped
					)
				)
				+ _("Ask the supplier for a price, enter it on the Supplier Quotation and click Get again."),
				title=_("Lines without a price"),
				indicator="orange",
			)
		self.save()
		return added

	def _move_local_shipments_out(self):
		"""Take out shipment rows (and their offers) that an earlier Get created from a
		local supplier's quotation, so the quotation is fetched again into B."""
		gone = [
			sh
			for sh in self.shipments
			if sh.supplier_quotation
			and is_local_supplier(sh.supplier, sh.currency, self.company)
		]
		if not gone:
			return []
		suppliers = {sh.supplier for sh in gone}
		for sh in gone:
			self.remove(sh)
		for o in [o for o in self.offers if o.supplier in suppliers]:
			self.remove(o)
		for row in self.imported_items:
			if row.award_override in suppliers:
				row.award_override = None
				row.override_reason = None
		_renumber(self, "shipments", "offers")
		return [sh.supplier_quotation for sh in gone]

	def _add_local_rows(self, lines):
		"""Give each Item with a local offer a Local Goods row. A row that is only a
		requested line in A (no imported offer for it) is moved to B."""
		have_b = {r.item_code for r in self.local_items if r.item_code}
		moved, kept = [], []
		for code, it in lines.items():
			if code in have_b:
				continue
			a_row = next((r for r in self.imported_items if r.item_code == code), None)
			if a_row is not None and self._has_imported_offer(a_row):
				kept.append(code)
				continue
			if a_row is not None:
				self.append(
					"local_items",
					{
						"item_code": code,
						"description": a_row.description,
						"qty_per_set": a_row.qty_per_set,
						"uom": a_row.uom,
						"selling_group": a_row.selling_group,
						"margin_override": a_row.margin_override,
					},
				)
				self.remove(a_row)
				moved.append(code)
			else:
				self.append(
					"local_items",
					{
						"item_code": code,
						"description": frappe.utils.strip_html(it.description or it.item_name or "")[:500],
						"qty_per_set": flt(it.qty) or 1,
						"uom": it.uom,
					},
				)
			have_b.add(code)
		_renumber(self, "imported_items", "local_items")
		return moved, kept

	def _has_imported_offer(self, row):
		pk = engine.normalise_key(row.part_no)
		return any(
			(o.item_code and o.item_code == row.item_code) or (pk and engine.normalise_key(o.part_no) == pk)
			for o in self.offers
		)

	@frappe.whitelist()
	def get_opportunity_items(self):
		"""Copy the Opportunity's items into section A as requested lines (qty = qty per set)."""
		opp = frappe.get_doc("Opportunity", self.opportunity)
		n = self._add_requested_items(opp.items)
		self.save()
		return n

	@frappe.whitelist()
	def get_rfq_items(self):
		"""Copy the items of every Request for Quotation linked to the Opportunity
		into section A as requested lines (qty = qty per set, as for Opportunity items)."""
		if not self.opportunity:
			frappe.throw(_("Set the Opportunity first."))
		rfqs = linked_rfqs(self.opportunity)
		if not rfqs:
			frappe.throw(
				_("No Request for Quotation is linked to Opportunity {0}.").format(self.opportunity),
				title=_("No RFQ found"),
			)
		n = 0
		for name in rfqs:
			n += self._add_requested_items(frappe.get_doc("Request for Quotation", name).items)
		self.save()
		return n

	def _add_requested_items(self, rows):
		have = {r.item_code for r in self.imported_items if r.item_code}
		n = 0
		for it in rows:
			if not it.item_code or it.item_code in have:
				continue
			have.add(it.item_code)
			self.append(
				"imported_items",
				{
					"item_code": it.item_code,
					"part_no": it.item_code,
					"description": frappe.utils.strip_html(it.description or it.item_name or "")[:500],
					"qty_per_set": flt(it.qty) or 1,
					"uom": it.uom,
				},
			)
			n += 1
		return n

	@frappe.whitelist()
	def apply_installation_template(self, template, selling_group=None):
		tpl = frappe.get_doc("Installation Template", template)
		for r in tpl.items:
			common = {"description": r.description, "per_set": r.per_set, "selling_group": selling_group}
			if r.section == "Labour":
				rate = flt(r.rate) or flt(
					frappe.db.get_value("Costing Labour Rate", r.labour_rate, "day_rate")
				)
				self.append(
					"labour_items",
					dict(common, labour_rate=r.labour_rate, people=r.qty, days=r.days, day_rate=rate),
				)
			elif r.section == "Site":
				self.append(
					"site_items",
					dict(common, cost_type=r.cost_type or "Other", qty=r.qty, days=r.days, rate=r.rate),
				)
			elif r.section == "Local goods":
				self.append(
					"local_items",
					dict(
						common,
						qty_per_set=flt(r.qty) * (flt(r.days) or 1),
						unit_cost=r.rate,
						supplier_note=template,
					),
				)
			else:
				self.append("other_items", dict(common, qty=flt(r.qty) * (flt(r.days) or 1), rate=r.rate))
		self.save()
		return len(tpl.items)


# ---------------------------------------------------------------- helpers


def _renumber(doc, *tables):
	for t in tables:
		for i, r in enumerate(doc.get(t), 1):
			r.idx = i


def is_local_supplier(supplier, currency=None, company=None):
	"""True when a supplier's quotations are costed as local goods (B), not imports (A).

	The Supplier's "Costing: Local or Imported" field decides when set. Left blank,
	the supplier is local when its country is the company's country, or when it
	quotes in the company currency."""
	if not supplier:
		return False
	choice = None
	if frappe.get_meta("Supplier").has_field("costing_origin"):
		choice = frappe.db.get_value("Supplier", supplier, "costing_origin")
	if choice == "Local":
		return True
	if choice == "Imported":
		return False
	company = company or frappe.defaults.get_user_default("Company")
	home_country = None
	home_currency = "TZS"
	if company:
		home_country = frappe.get_cached_value("Company", company, "country")
		home_currency = frappe.get_cached_value("Company", company, "default_currency") or "TZS"
	if currency and currency == home_currency:
		return True
	country = frappe.get_cached_value("Supplier", supplier, "country")
	return bool(country and home_country and country == home_country)


def latest_currency_exchange(from_currency, to_currency, on_date):
	"""Latest ERPNext Currency Exchange record for this pair dated on or before on_date."""
	rows = frappe.get_all(
		"Currency Exchange",
		filters={"from_currency": from_currency, "to_currency": to_currency, "date": ("<=", on_date)},
		fields=["name", "date", "exchange_rate"],
		order_by="date desc, modified desc",
		limit=1,
	)
	return rows[0] if rows and flt(rows[0].exchange_rate) else None


def future_currency_exchange_dates(from_currency, to_currency, on_date, limit=4):
	"""Dates of Currency Exchange records for this pair dated after on_date (oldest first).
	Such records are never used for the sheet; a wrong year is the usual cause."""
	return frappe.get_all(
		"Currency Exchange",
		filters={"from_currency": from_currency, "to_currency": to_currency, "date": (">", on_date)},
		pluck="date",
		order_by="date asc",
		limit=limit,
	)


def linked_rfqs(opportunity):
	"""Non-cancelled Requests for Quotation raised for this Opportunity."""
	return frappe.get_all(
		"Request for Quotation",
		filters={"opportunity": opportunity, "docstatus": ("<", 2)},
		pluck="name",
		order_by="creation asc",
	)


def dhl_table_from_settings(s):
	weights, rates, adders = [], {z: [] for z in range(1, 9)}, []
	rows = sorted([r for r in s.dhl_rates if r.row_type == "Rate"], key=lambda r: flt(r.weight_kg))
	for r in rows:
		weights.append(flt(r.weight_kg))
		for z in range(1, 9):
			rates[z].append(flt(r.get(f"zone_{z}")))
	for r in s.dhl_rates:
		if r.row_type == "Adder":
			adders.append(
				dict(
					from_kg=flt(r.from_kg),
					to_kg=flt(r.to_kg),
					step_kg=flt(r.step_kg) or 1,
					rates={z: flt(r.get(f"zone_{z}")) for z in range(1, 9)},
				)
			)
	adders.sort(key=lambda a: a["from_kg"])
	return dict(
		weights=weights,
		rates=rates,
		adders=adders,
		discount_pct=flt(s.dhl_discount_pct) / PCT,
		fuel_pct=flt(s.dhl_fuel_surcharge_pct) / PCT,
	)


TABLE_LABELS = {
	"imported_items": "A. Imported item",
	"offers": "A. Supplier offer",
	"shipments": "A. Shipment",
	"local_items": "B. Local goods",
	"local_offers": "B. Local offer",
	"labour_items": "C. Labour",
	"site_items": "D. Site costs",
	"other_items": "E. Other costs",
	"settings": "Costing Settings",
}


def buildup_steps(doc):
	"""Imported goods (section A) cost build-up, step by step, summed over the
	awarded supplier shipments. Read from the stored shipment results, so it
	also works on submitted sheets. Returns a list of
	(label, amount, is_subtotal, always_show)."""
	t = dict.fromkeys(
		(
			"fob", "freight", "insurance", "psi", "cif", "duty", "idl", "rdl", "cpf", "tbs", "port",
			"dhl", "handling", "other", "clearing", "transport", "landed",
		),
		0.0,
	)  # fmt: skip
	for sh in doc.shipments:
		if flt(sh.fob) <= 0:
			continue
		psi = flt(sh.psi_amount)
		dhl = flt(sh.dhl_service_fee) if sh.freight_method_used == engine.FREIGHT_DHL else 0.0
		named = flt(sh.tbs_amount) + flt(sh.port_charges) + flt(sh.handling_charges) + dhl
		t["fob"] += flt(sh.fob)
		t["freight"] += flt(sh.freight)
		t["psi"] += psi
		t["insurance"] += flt(sh.cif) - flt(sh.fob) - flt(sh.freight) - psi
		t["cif"] += flt(sh.cif)
		for f in ("duty", "idl", "rdl", "cpf", "clearing", "transport", "landed"):
			t[f] += flt(sh.get(f))
		t["tbs"] += flt(sh.tbs_amount)
		t["port"] += flt(sh.port_charges)
		t["dhl"] += dhl
		t["handling"] += flt(sh.handling_charges)
		# whatever else is in the fixed charges (storage, guarantee, or an old lump sum)
		t["other"] += flt(sh.fixed) - named
	selling = flt(doc.sp_a)
	return [
		(_("FOB (supplier price in TZS)"), t["fob"], False, True),
		(_("Freight"), t["freight"], False, True),
		(_("Insurance"), t["insurance"], False, False),
		(_("Pre-shipment inspection"), t["psi"], False, False),
		(_("CIF (customs value)"), t["cif"], True, True),
		(_("Import duty"), t["duty"], False, True),
		(_("IDL"), t["idl"], False, False),
		(_("RDL"), t["rdl"], False, True),
		(_("CPF"), t["cpf"], False, True),
		(_("TBS"), t["tbs"], False, True),
		(_("Port charges"), t["port"], False, True),
		(_("DHL service fee"), t["dhl"], False, True),
		(_("Swissport (air) / port handling (sea)"), t["handling"], False, True),
		(_("Clearing / agency"), t["clearing"], False, False),
		(_("Storage, guarantee and other"), t["other"], False, False),
		(_("Local transport"), t["transport"], False, True),
		(_("Landed cost"), t["landed"], True, True),
		(_("Margin"), selling - t["landed"] if selling else 0.0, False, True),
		(_("Selling price (imported goods, excl. VAT)"), selling, True, True),
	]


def _pct_text(frac):
	"""A fraction as a short percent: 0.016 -> '1.6%', 0.0025 -> '0.25%'."""
	v = flt(frac) * PCT
	if 0 < abs(v) < 0.005:
		return "<0.01%"
	return "{}%".format(f"{v:.2f}".rstrip("0").rstrip("."))


def _combine_basis(labels):
	"""One basis text from the per-shipment (or per-line) ones: the shared one, or
	'Mixed: a, b' when they differ."""
	seen = []
	for lb in labels:
		if lb and lb not in seen:
			seen.append(lb)
	if not seen:
		return ""
	if len(seen) == 1:
		return seen[0]
	return _("Mixed: {0}").format(", ".join(seen))


def buildup_basis(doc):
	"""How each build-up line is arrived at, keyed by the step label from
	buildup_steps: 'Fixed' for a typed amount, or the rate applied and what it is a
	percent of. Where shipments (or lines) use different bases or rates the text
	says 'Mixed' and lists them. Display only, read from the saved results."""
	ships = [sh for sh in doc.shipments if flt(sh.fob) > 0]
	fixed = _("Fixed")
	of_fob, of_cif = _("{0} of FOB"), _("{0} of CIF")

	def ratio(sh, field, base):
		b = flt(sh.get(base))
		return flt(sh.get(field)) / b if b else 0.0

	def pct_of(field, base, label):
		return _combine_basis(
			[label.format(_pct_text(ratio(sh, field, base))) for sh in ships if flt(sh.get(field))]
		)

	def typed_or_pct(field, typed_field):
		# a typed amount on the shipment row replaces the % of CIF
		return _combine_basis(
			[
				fixed if flt(sh.get(typed_field)) else of_cif.format(_pct_text(ratio(sh, field, "cif")))
				for sh in ships
				if flt(sh.get(field))
			]
		)

	def insurance(sh):
		return flt(sh.cif) - flt(sh.fob) - flt(sh.freight) - flt(sh.psi_amount)

	freight_names = {
		engine.FREIGHT_DHL: _("DHL table (by weight)"),
		engine.FREIGHT_PER_KG: _("Per kg"),
		engine.FREIGHT_FIXED: fixed,
		engine.FREIGHT_INCLUDED: _("Included in price"),
	}
	freight = []
	for sh in ships:
		m = sh.freight_method_used or ""
		if m == engine.FREIGHT_MIXED:
			freight.append(_("Mixed by item"))
		elif m:
			freight.append(freight_names.get(m, _(m)))

	discounts = [flt(sh.discount_pct) for sh in ships]
	fob = _("Supplier quote")
	if len(set(discounts)) > 1:
		fob = _("Supplier quote, discount differs by supplier")
	elif discounts and discounts[0]:
		fob = _("Supplier quote less {0} discount").format(_pct_text(discounts[0] / PCT))

	awarded_suppliers = {sh.supplier for sh in ships}
	duty_rates = sorted(
		{
			round(flt(o.duty_used), 4)
			for o in doc.offers
			if o.awarded and flt(o.qty) > 0 and o.supplier in awarded_suppliers
		}
	)
	if len(duty_rates) == 1:
		duty = of_cif.format(_pct_text(duty_rates[0] / PCT))
	elif duty_rates:
		duty = _("Mixed: {0} to {1} of CIF by HS code").format(
			_pct_text(duty_rates[0] / PCT), _pct_text(duty_rates[-1] / PCT)
		)
	else:
		duty = pct_of("duty", "cif", of_cif)

	margin = _margin_basis(doc.imported_items)

	return {
		_("FOB (supplier price in TZS)"): fob,
		_("Freight"): _combine_basis(freight),
		_("Insurance"): _combine_basis(
			[
				of_fob.format(_pct_text(insurance(sh) / flt(sh.fob)))
				for sh in ships
				if abs(insurance(sh)) >= 0.005
			]
		),
		_("Pre-shipment inspection"): fixed,
		_("Import duty"): duty,
		_("IDL"): pct_of("idl", "cif", of_cif),
		_("RDL"): pct_of("rdl", "cif", of_cif),
		_("CPF"): pct_of("cpf", "fob", of_fob),
		_("TBS"): fixed,
		_("Port charges"): fixed,
		_("DHL service fee"): fixed,
		_("Swissport (air) / port handling (sea)"): fixed,
		_("Clearing / agency"): typed_or_pct("clearing", "clearing_amount"),
		_("Storage, guarantee and other"): fixed,
		_("Local transport"): typed_or_pct("transport", "transport_amount"),
		_("Margin"): margin,
	}


def _margin_basis(rows):
	"""Margin text for the build-up: the margin on selling price with the markup on
	cost beside it (40% of selling price = 66.7% on cost), or the range when rows differ."""
	return _margin_text({round(flt(r.margin_used), 4) for r in rows if flt(r.total_sp) > 0})


def _margin_text(margins):
	"""Margin text from a set of margins in percent (see _margin_basis)."""
	margins = sorted(margins)

	def markup(m):
		return "{}%".format(f"{engine.markup_pct(m):.1f}".rstrip("0").rstrip("."))

	if len(margins) == 1:
		return _("{0} of selling price (= {1} markup on cost)").format(
			_pct_text(margins[0] / PCT), markup(margins[0])
		)
	if margins:
		return _("Mixed: {0} to {1} of selling price (= {2} to {3} markup on cost)").format(
			_pct_text(margins[0] / PCT),
			_pct_text(margins[-1] / PCT),
			markup(margins[0]),
			markup(margins[-1]),
		)
	return ""


def local_buildup_steps(doc):
	"""Local goods (section B) build-up: goods price, local transport, other /
	general, cost, margin, selling. Read from the saved totals. Returns
	(label, amount, is_subtotal, always_show) like buildup_steps."""
	transport = flt(doc.get("local_transport_total"))
	other = flt(doc.get("local_other_total"))
	cost = flt(doc.cost_b)
	goods = flt(doc.get("local_goods_total"))
	if not goods and cost:
		# saved before these fields existed
		goods = cost - transport - other
	selling = flt(doc.sp_b)
	return [
		(_("Local goods price"), goods, False, True),
		(_("Local transport (local goods)"), transport, False, True),
		(_("Other / general (local goods)"), other, False, True),
		(_("Local goods cost"), cost, True, True),
		(_("Margin (local goods)"), selling - cost if selling else 0.0, False, True),
		(_("Selling price (local goods, excl. VAT)"), selling, True, True),
	]


def local_buildup_basis(doc):
	"""Basis text for the local goods build-up lines."""

	def typed_or_pct(amount_field, pct_field):
		if flt(doc.get(amount_field)):
			return _("Fixed")
		if flt(doc.get(pct_field)):
			return _("{0} of goods price").format(_pct_text(flt(doc.get(pct_field)) / PCT))
		return _("Not entered")

	return {
		_("Local goods price"): _("Local supplier offer or typed unit cost"),
		_("Local transport (local goods)"): typed_or_pct("local_transport_amount", "local_transport_pct"),
		_("Other / general (local goods)"): typed_or_pct("local_other_amount", "local_other_pct"),
		_("Margin (local goods)"): _margin_basis(doc.local_items),
	}


SECTION_TITLES = {
	"c": "C. Labour",
	"d": "D. Site and installation",
	"e": "E. Other costs",
}
SECTION_SHORT = {"c": "labour", "d": "site and installation", "e": "other costs"}


def _num(v):
	"""A plain number for the Basis column: 850000 -> '850,000', 2.5 -> '2.5'."""
	return f"{flt(v):,.2f}".rstrip("0").rstrip(".")


def _formula(parts, sets_mult):
	"""'2 people x 5 days x 850,000', with 'x N sets' when the row is per set."""
	text = " x ".join(parts)
	if sets_mult and sets_mult != 1:
		text += " x " + _("{0} sets").format(_num(sets_mult))
	return text


def _row_lines_basis(formulas):
	"""Basis for one build-up line made of several rows: the formula of each row,
	or just the number of rows when there are too many to read."""
	seen = []
	for f in formulas:
		if f and f not in seen:
			seen.append(f)
	if len(seen) <= 3:
		return " + ".join(seen)
	return _("{0} lines").format(len(formulas))


def _section_margin_basis(doc, sec, rows):
	"""Margin text for sections C to E: the section margin, or a Selling Group's
	own margin for the rows in that group (as the engine applies it)."""
	group_margin = {g.group_name: flt(g.margin) for g in doc.selling_groups if g.group_name and flt(g.margin)}
	section = flt(doc.get("margin_" + sec))
	margins = {
		round(group_margin.get(r.selling_group or "", section), 4) for r in rows if flt(r.get("total_cost"))
	}
	if flt(doc.get("cost_" + sec)) and not margins:
		margins = {round(section, 4)}  # only the site contingency is costed
	return _margin_text(margins)


def section_buildup(doc, sec):
	"""Build-up for section C (labour), D (site) or E (other costs): one line per
	labour role, site cost type or other-cost description, then cost, margin and
	selling price. Read from the saved rows and section totals, so totals match
	the sheet (a per-set row counts once per set). Returns (steps, basis) like
	buildup_steps / buildup_basis."""
	sets = flt(doc.sets) or 1.0
	cost = flt(doc.get("cost_" + sec))
	selling = flt(doc.get("sp_" + sec))
	short = _(SECTION_SHORT[sec])
	lines, order = {}, []  # label -> [amount, [formula, ...]]

	def add(label, amount, formula):
		if label not in lines:
			lines[label] = [0.0, []]
			order.append(label)
		lines[label][0] += amount
		lines[label][1].append(formula)

	if sec == "c":
		rows = list(doc.labour_items)
		for r in rows:
			mult = sets if r.per_set else 1.0
			label = r.labour_rate or r.description or _("Labour")
			add(
				label,
				flt(r.total_cost),
				_formula(
					[
						(_("1 person") if flt(r.people) == 1 else _("{0} people").format(_num(r.people))),
						_("{0} days").format(_num(r.days)),
						_num(r.day_rate),
					],
					mult,
				),
			)
	elif sec == "d":
		rows = list(doc.site_items)
		for r in rows:
			mult = sets if r.per_set else 1.0
			parts = [_num(r.qty)]
			if flt(r.days) and flt(r.days) != 1:
				parts.append(_("{0} days").format(_num(r.days)))
			parts.append(_num(r.rate))
			add(r.cost_type or r.description or _("Site cost"), flt(r.total_cost), _formula(parts, mult))
	else:
		rows = list(doc.other_items)
		for r in rows:
			mult = sets if r.per_set else 1.0
			add(
				r.description or _("Other cost"),
				flt(r.total_cost),
				_formula([_num(r.qty), _num(r.rate)], mult),
			)

	reserved = {
		_("Total cost ({0})").format(short),
		_("Margin ({0})").format(short),
		_("Selling price ({0}, excl. VAT)").format(short),
		_("Contingency"),
	}
	steps, basis = [], {}
	for label in order:
		amount, formulas = lines[label]
		shown = label if label not in reserved and label not in basis else f"{label} ({sec.upper()})"
		steps.append((shown, amount, False, False))
		basis[shown] = _row_lines_basis([f for f in formulas])
	if sec == "d":
		# the contingency is not a row: it is whatever the section total holds beyond the rows
		contingency = cost - sum(flt(r.total_cost) for r in rows)
		if abs(contingency) >= 0.005:
			steps.append((_("Contingency"), contingency, False, False))
			basis[_("Contingency")] = _("{0} of site costs").format(
				_pct_text(flt(doc.get("contingency_pct")) / PCT)
			)
	steps += [
		(_("Total cost ({0})").format(short), cost, True, True),
		(_("Margin ({0})").format(short), selling - cost if selling else 0.0, False, True),
		(_("Selling price ({0}, excl. VAT)").format(short), selling, True, True),
	]
	basis[_("Margin ({0})").format(short)] = _section_margin_basis(doc, sec, rows)
	return steps, basis


def buildup_quotation_currency(doc):
	"""(currency, rate) to show next to the company currency on the Summary, or
	(None, 0) when the Quotation Currency is blank, the company currency, or has no
	rate yet. Display only: uses the stored Quotation Exchange Rate."""
	cur = doc.get("quotation_currency")
	if not cur or cur == doc.company_currency():
		return None, 0.0
	rate = flt(doc.get("quotation_fx_rate"))
	if rate <= 0:
		# sheet not saved since the currency was chosen: look the rate up now
		try:
			rate = flt(doc.quotation_rate()[1])
		except Exception:
			rate = 0.0
	if rate <= 0:
		return None, 0.0
	return cur, rate


def _buildup_table(doc, title, steps, basis, base_label, base=None):
	"""One build-up table: a running total down the steps, in the company currency
	and, when set, the Quotation Currency, with each step as a % of the first one
	(or of ``base`` when given)."""
	first = None
	if base is None:
		base, first = steps[0][1], steps[0][0]
	cc = doc.company_currency()
	qc, qrate = buildup_quotation_currency(doc)

	def money(v, cur=cc):
		return frappe.format_value(v, {"fieldtype": "Currency", "options": cur}, currency=cur)

	def qmoney(v):
		return money(v / qrate, qc)

	rows, running = [], 0.0
	for label, amount, subtotal, always in steps:
		if not subtotal and not always and abs(amount) < 0.005:
			continue
		if not subtotal:
			running += amount
		value = amount if subtotal else running
		pct = f"{value / base * 100:.1f}%" if base else ""
		style = ' style="font-weight:600;background:var(--subtle-fg)"' if subtotal else ""
		cells = ["" if subtotal else money(amount), money(value)]
		if qc:
			cells += ["" if subtotal else qmoney(amount), qmoney(value)]
		cells.append(pct)
		rows.append(
			"<tr{}><td>{}</td><td>{}</td>{}</tr>".format(
				style,
				escape_html(("= " if subtotal else "+ ") + label if label != first else label),
				"" if subtotal else escape_html(basis.get(label, "")),
				"".join('<td class="text-right">{}</td>'.format(c) for c in cells),
			)
		)
	heads = [_("Amount ({0})").format(cc), _("Running total ({0})").format(cc)]
	if qc:
		heads += [_("Amount ({0})").format(qc), _("Running total ({0})").format(qc)]
	heads.append(base_label)
	head = "<tr><th>{}</th><th>{}</th>{}</tr>".format(
		_("Step"), _("Basis (Fixed or %)"), "".join("<th class='text-right'>{}</th>".format(h) for h in heads)
	)
	caption = ""
	if title:
		caption = '<div style="font-weight:600;margin-top:12px;margin-bottom:6px">{}</div>'.format(
			escape_html(title)
		)
	return '{}<table class="table table-bordered table-sm"><thead>{}</thead><tbody>{}</tbody></table>'.format(
		caption, head, "".join(rows)
	)


def render_buildup(doc):
	has_a = any(flt(sh.fob) > 0 for sh in doc.shipments)
	has_b = bool(flt(doc.cost_b) or flt(doc.sp_b))
	more = [sec for sec in "cde" if flt(doc.get("cost_" + sec)) or flt(doc.get("sp_" + sec))]
	titled = (has_a + has_b + len(more)) > 1
	if not has_a and not has_b and not more:
		return '<div class="text-muted">{}</div>'.format(
			_(
				"Nothing costed yet. The build-up shows after the sheet is saved with priced supplier"
				" offers, Local Goods rows, labour, site or other costs."
			)
		)
	cc = doc.company_currency()
	qc, qrate = buildup_quotation_currency(doc)
	rate_line = ""
	if qc:
		rate_line = '<div class="text-muted small" style="margin-bottom:6px">{}</div>'.format(
			_("{0} figures at the Quotation Exchange Rate: 1 {0} = {1} {2}.").format(
				qc, frappe.format_value(qrate, {"fieldtype": "Float"}), cc
			)
		)
	parts = [rate_line]
	if has_a:
		parts.append(
			_buildup_table(
				doc,
				_("A. Imported goods") if titled else "",
				buildup_steps(doc),
				buildup_basis(doc),
				_("% of FOB"),
			)
		)
		parts.append(
			'<div class="text-muted small">{}</div>'.format(
				_(
					"These figures are calculated and cannot be typed here. To change them: supplier price on the"
					" Offers grid; discount, freight, TBS, port charges, DHL fee, Swissport / port handling, local"
					" transport and storage on the Shipments grid; a fixed Clearing / Agency Amount in the shipment"
					" row, which replaces the clearing % (open a shipment row and untick"
					' "Use Costing Settings Rates" to change insurance, inspection, clearing and transport %);'
					" duty on the HS code or Duty % Override on the offer; RDL and CPF in Costing Settings;"
					" margin on the Details tab. Then click Recalculate. The Basis column shows whether a line is a"
					" typed (Fixed) amount or a percentage, and of what; Mixed means suppliers or items differ."
				)
			)
		)
	if has_b:
		parts.append(
			_buildup_table(
				doc,
				_("B. Local goods") if titled else "",
				local_buildup_steps(doc),
				local_buildup_basis(doc),
				_("% of goods price"),
			)
		)
		parts.append(
			'<div class="text-muted small">{}</div>'.format(
				_(
					"Local goods price from the Local Goods rows (local supplier offers or typed unit cost);"
					" Local Transport and Other / General on the B. Local Goods tab, as an amount for the job or"
					" a % of the goods price; margin on the Details tab, a Selling Group or the row."
				)
			)
		)
	notes = {
		"c": _(
			"One line per labour role: people x days x day rate on the C. Labour tab (x sets for Per Set"
			" rows); margin on the Details tab or the row's Selling Group."
		),
		"d": _(
			"One line per cost type: qty x days x rate on the D. Site Costs tab (x sets for Per Set rows);"
			" contingency % and margin on the Details tab, or the row's Selling Group margin."
		),
		"e": _(
			"One line per description: qty x rate on the E. Other Costs tab (x sets for Per Set rows);"
			" margin on the Details tab or the row's Selling Group."
		),
	}
	for sec in more:
		steps, basis = section_buildup(doc, sec)
		parts.append(
			_buildup_table(
				doc,
				_(SECTION_TITLES[sec]) if titled else "",
				steps,
				basis,
				_("% of cost"),
				base=flt(doc.get("cost_" + sec)),
			)
		)
		parts.append(
			'<div class="text-muted small">{} {}</div>'.format(
				notes[sec],
				_(
					"Selling prices are rounded up to the next 100 per Selling Group, so the margin line can"
					" differ slightly from the % shown."
				),
			)
		)
	parts.append(render_totals_qc(doc))
	return "".join(parts)


def render_totals_qc(doc):
	"""The Totals section (sections A to E and grand totals) in the Quotation
	Currency, beside the company-currency figures. Empty when no Quotation
	Currency applies. Display only."""
	qc, qrate = buildup_quotation_currency(doc)
	if not qc:
		return ""
	cc = doc.company_currency()

	def money(v, cur):
		return frappe.format_value(v, {"fieldtype": "Currency", "options": cur}, currency=cur)

	lines = [
		(_("A. Imported goods"), doc.cost_a, doc.sp_a),
		(_("B. Local goods"), doc.cost_b, doc.sp_b),
		(_("C. Labour"), doc.cost_c, doc.sp_c),
		(_("D. Site and installation"), doc.cost_d, doc.sp_d),
		(_("E. Other costs"), doc.cost_e, doc.sp_e),
	]
	rows = []
	for label, cost, sp in lines:
		if not flt(cost) and not flt(sp):
			continue
		rows.append((label, flt(cost), flt(sp), False))
	rows.append((_("Total (excl. VAT)"), flt(doc.total_cost), flt(doc.total_selling), True))
	body = []
	for label, cost, sp, bold in rows:
		style = ' style="font-weight:600;background:var(--subtle-fg)"' if bold else ""
		cells = [money(cost, cc), money(sp, cc), money(cost / qrate, qc), money(sp / qrate, qc)]
		body.append(
			"<tr{}><td>{}</td>{}</tr>".format(
				style,
				escape_html(label),
				"".join('<td class="text-right">{}</td>'.format(c) for c in cells),
			)
		)
	for label, v in (
		(_("Gross profit"), doc.gross_profit),
		(_("VAT"), doc.vat_amount),
		(_("Total incl. VAT"), doc.total_incl_vat),
	):
		style = ' style="font-weight:600"' if label == _("Total incl. VAT") else ""
		body.append(
			'<tr{}><td>{}</td><td></td><td class="text-right">{}</td><td></td>'
			'<td class="text-right">{}</td></tr>'.format(
				style, escape_html(label), money(flt(v), cc), money(flt(v) / qrate, qc)
			)
		)
	head = "<tr><th>{}</th>{}</tr>".format(
		_("Totals"),
		"".join(
			"<th class='text-right'>{}</th>".format(h)
			for h in (
				_("Cost ({0})").format(cc),
				_("Selling ({0})").format(cc),
				_("Cost ({0})").format(qc),
				_("Selling ({0})").format(qc),
			)
		),
	)
	return (
		'<div style="font-weight:600;margin-top:16px;margin-bottom:6px">{}</div>'
		'<table class="table table-bordered table-sm"><thead>{}</thead><tbody>{}</tbody></table>'.format(
			_("Totals in {0} and {1} (sections A to E, as saved)").format(cc, qc), head, "".join(body)
		)
	)


def related_documents(doc):
	"""The Opportunity, RFQs, Supplier Quotations and Quotations around a sheet, as
	(section label, doctype, [rows]) with each row a dict of name, detail columns and
	a note. Read live, so documents made after the sheet show too."""
	sections = []
	opp = []
	if doc.opportunity and frappe.db.exists("Opportunity", doc.opportunity):
		o = frappe.db.get_value(
			"Opportunity",
			doc.opportunity,
			["name", "party_name", "customer_name", "status", "transaction_date"],
			as_dict=True,
		)
		opp.append(
			dict(name=o.name, party=o.customer_name or o.party_name, status=o.status, date=o.transaction_date)
		)
	sections.append((_("Opportunity"), "Opportunity", opp))

	rfq_names = linked_rfqs(doc.opportunity) if doc.opportunity else []
	used_sqs = [sh.supplier_quotation for sh in doc.shipments if sh.supplier_quotation]
	rfqs = []
	if rfq_names:
		for r in frappe.get_all(
			"Request for Quotation",
			filters={"name": ("in", rfq_names)},
			fields=["name", "status", "transaction_date"],
			order_by="creation asc",
		):
			suppliers = frappe.get_all(
				"Request for Quotation Supplier", filters={"parent": r.name}, pluck="supplier"
			)
			rfqs.append(
				dict(name=r.name, party=", ".join(suppliers), status=r.status, date=r.transaction_date)
			)
	sections.append((_("Request for Quotation"), "Request for Quotation", rfqs))

	sq_names = set(used_sqs)
	if doc.opportunity:
		sq_names.update(
			frappe.get_all("Supplier Quotation", filters={"opportunity": doc.opportunity}, pluck="name")
		)
	if rfq_names:
		sq_names.update(
			frappe.get_all(
				"Supplier Quotation Item",
				filters={"request_for_quotation": ("in", rfq_names)},
				pluck="parent",
				distinct=True,
			)
		)
	sqs = []
	if sq_names:
		for q in frappe.get_all(
			"Supplier Quotation",
			filters={"name": ("in", list(sq_names))},
			fields=["name", "supplier", "status", "transaction_date", "grand_total", "currency"],
			order_by="creation asc",
		):
			sqs.append(
				dict(
					name=q.name,
					party=q.supplier,
					status=q.status,
					date=q.transaction_date,
					amount=(q.grand_total, q.currency),
					note=_("On this sheet") if q.name in used_sqs else "",
				)
			)
	sections.append((_("Supplier Quotation"), "Supplier Quotation", sqs))

	qtn_names = set()
	if doc.quotation:
		qtn_names.add(doc.quotation)
	if frappe.get_meta("Quotation").has_field("costing_sheet") and not doc.is_new():
		qtn_names.update(frappe.get_all("Quotation", filters={"costing_sheet": doc.name}, pluck="name"))
	qtns = []
	if qtn_names:
		for q in frappe.get_all(
			"Quotation",
			filters={"name": ("in", list(qtn_names))},
			fields=[
				"name",
				"customer_name",
				"party_name",
				"status",
				"transaction_date",
				"grand_total",
				"currency",
			],
			order_by="creation asc",
		):
			qtns.append(
				dict(
					name=q.name,
					party=q.customer_name or q.party_name,
					status=q.status,
					date=q.transaction_date,
					amount=(q.grand_total, q.currency),
				)
			)
	sections.append((_("Quotation"), "Quotation", qtns))
	return sections


def render_connections(doc):
	parts = []
	for label, doctype, rows in related_documents(doc):
		slug = frappe.scrub(doctype).replace("_", "-")
		parts.append(
			'<h5 style="margin-top:1rem">{} <span class="text-muted">({})</span></h5>'.format(
				escape_html(label), len(rows)
			)
		)
		if not rows:
			parts.append('<div class="text-muted small">{}</div>'.format(_("None found.")))
			continue
		body = []
		for r in rows:
			amount = ""
			if r.get("amount"):
				amount = frappe.format_value(
					r["amount"][0], {"fieldtype": "Currency"}, currency=r["amount"][1]
				)
			body.append(
				'<tr><td><a href="/app/{0}/{1}">{2}</a></td><td>{3}</td><td>{4}</td>'
				'<td>{5}</td><td class="text-right">{6}</td><td>{7}</td></tr>'.format(
					slug,
					quote(r["name"], safe=""),
					escape_html(r["name"]),
					escape_html(r.get("party") or ""),
					escape_html(r.get("status") or ""),
					frappe.format_value(r.get("date"), {"fieldtype": "Date"}) if r.get("date") else "",
					amount,
					escape_html(r.get("note") or ""),
				)
			)
		head = "<tr><th>{}</th><th>{}</th><th>{}</th><th>{}</th><th class='text-right'>{}</th><th></th></tr>".format(
			_("Document"), _("Customer / Supplier"), _("Status"), _("Date"), _("Amount")
		)
		parts.append(
			'<table class="table table-bordered table-sm"><thead>{}</thead><tbody>{}</tbody></table>'.format(
				head, "".join(body)
			)
		)
	return "".join(parts)


def render_checks(checks):
	if not checks:
		return '<div class="text-success">{}</div>'.format(_("All checks OK"))
	rows = []
	for c in sorted(
		checks, key=lambda c: (c["level"] != engine.ERROR, c.get("table") or "", c.get("idx") or 0)
	):
		colour = "red" if c["level"] == engine.ERROR else "orange"
		where = TABLE_LABELS.get(c.get("table"), "")
		if c.get("idx"):
			where += " row {}".format(c["idx"])
		rows.append(
			'<tr><td><span class="indicator-pill {}">{}</span></td><td>{}</td><td>{}</td></tr>'.format(
				colour, _(c["level"]), escape_html(where), escape_html(c["message"])
			)
		)
	return '<table class="table table-bordered table-sm"><tbody>{}</tbody></table>'.format("".join(rows))


# ---------------------------------------------------------------- Make Quotation


LAYOUTS = ("Grouped", "Itemised")


def _check_quotable(cs):
	if cs.docstatus != 1:
		frappe.throw(_("Submit the Costing Sheet first."))
	if cint(cs.error_count) and not cint(cs.override_approved):
		frappe.throw(_("The Costing Sheet has blocking checks."))


def sheet_chain(cs):
	"""This sheet and every sheet it was amended from (CST-1, CST-1-1, ...)."""
	names, name, seen = [], cs.name, set()
	while name and name not in seen:
		seen.add(name)
		names.append(name)
		name = frappe.db.get_value("Costing Sheet", name, "amended_from") if name != cs.name else cs.amended_from
	return names


def find_quotation(cs):
	"""The customer Quotation that belongs to this costing, as (name, docstatus),
	or (None, None).

	Starts from the Quotation linked on the sheet (an amended sheet carries its
	predecessor's link) or a Quotation pointing at any sheet in the amendment
	chain, then follows the Quotation's own amendments (QTN-1 -> QTN-1-1), because
	an amended Quotation does not carry the Costing Sheet link."""
	start = cs.quotation if cs.quotation and frappe.db.exists("Quotation", cs.quotation) else None
	if not start and not cs.is_new():
		found = frappe.get_all(
			"Quotation",
			filters={"costing_sheet": ("in", sheet_chain(cs))},
			order_by="creation desc",
			pluck="name",
			limit=1,
		)
		start = found[0] if found else None
	if not start:
		return None, None
	name, seen = start, {start}
	while True:
		nxt = frappe.get_all(
			"Quotation", filters={"amended_from": name}, order_by="creation desc", pluck="name", limit=1
		)
		if not nxt or nxt[0] in seen:
			break
		name = nxt[0]
		seen.add(name)
	return name, frappe.db.get_value("Quotation", name, "docstatus")


def guess_layout(cs, q):
	"""Layout of a Quotation made before the sheet remembered it. Grouped and
	Itemised only differ for goods rows that have a Selling Group: if any of those
	items appears as its own line, it was Itemised."""
	grouped_items = {
		r.item_code for t in ("imported_items", "local_items") for r in cs.get(t) if r.selling_group and r.item_code
	}
	if grouped_items & {it.item_code for it in q.items}:
		return "Itemised"
	return "Grouped"


def _set_quotation_currency(cs, q):
	"""Put the sheet's Quotation Currency and rate on the Quotation; return the rate."""
	cur, rate = cs.quotation_rate()
	if not rate:
		frappe.throw(
			_("No exchange rate for {0}. Add it to Costing Settings or Currency Exchange, or clear Quotation Currency.").format(cur)
		)
	q.currency = cur
	q.conversion_rate = rate
	return rate


def fill_quotation_items(cs, q, mode, rate=1.0):
	"""Replace the Quotation's lines with the selling prices on the sheet.

	Prices are in the company currency on the sheet; each line is divided by
	``rate`` (company currency per unit of the Quotation's currency).

	mode = "Grouped": rows with a Selling Group become one line per group;
	       "Itemised": every imported/local row is its own line.
	Labour, site and other costs not in a group always go as one lump-sum
	line per section (items set in Costing Settings)."""
	s = get_settings()
	opp_name = cs.opportunity
	q.set("items", [])
	grouped = mode != "Itemised"
	used_groups = set()

	fx = flt(rate) or 1.0
	missing = []

	def add(item_code, qty, price, description=None, uom=None, where=None):
		if not item_code:
			missing.append(where or description or "")
			return
		row = {
			"item_code": item_code,
			"qty": qty,
			"rate": flt(flt(price) / fx, 2) if fx != 1 else price,
			"prevdoc_doctype": "Opportunity",
			"prevdoc_docname": opp_name,
		}
		if description:
			row["description"] = description
		if uom:
			row["uom"] = uom
		q.append("items", row)

	for table in ("imported_items", "local_items"):
		for r in cs.get(table):
			if grouped and r.selling_group:
				used_groups.add(r.selling_group)
				continue
			if not flt(r.total_sp):
				continue
			# A goods line without its own Item (e.g. a tender lot typed straight
			# into the sheet) goes on the Quotation under the generic Default Item
			# for Selling Groups, keeping the line's own description.
			add(
				r.item_code or s.default_group_item,
				flt(r.qty_per_set) * flt(cs.sets),
				r.unit_sp,
				r.description,
				r.uom,
				where=_("{0} row {1}: {2}").format(TABLE_LABELS.get(table, table), r.idx, r.description or r.part_no or ""),
			)

	lump = {
		"labour_items": s.installation_item,
		"site_items": s.site_item or s.installation_item,
		"other_items": s.other_item,
	}
	labels = {
		"labour_items": _("Installation and commissioning"),
		"site_items": _("Site costs"),
		"other_items": _("Other costs"),
	}
	lump_amount = {}
	for table, sec in (("labour_items", "c"), ("site_items", "d"), ("other_items", "e")):
		grouped_sp = 0.0
		for r in cs.get(table):
			if r.selling_group:
				used_groups.add(r.selling_group)
				grouped_sp += flt(r.sp_amount) * (flt(cs.sets) if cint(r.per_set) else 1)
		rest = flt(cs.get("sp_" + sec)) - grouped_sp
		if rest > 0.5:  # includes the site contingency, which is never grouped
			lump_amount[table] = rest

	for g in cs.selling_groups:
		if g.group_name in used_groups and flt(g.amount):
			add(
				g.item_code or s.default_group_item, g.qty, g.rate, g.description or g.group_name, g.uom,
				where=_("Selling Group {0}").format(g.group_name),
			)
	for table, amount in lump_amount.items():
		add(
			lump[table], 1, amount, labels[table],
			where=_("{0} (lump sum; set the Item in Costing Settings > Quotation)").format(labels[table]),
		)

	if missing:
		frappe.throw(
			_("These quotation lines have no Item:")
			+ "<ul>{}</ul>".format("".join("<li>{}</li>".format(escape_html(m)) for m in missing))
			+ _(
				"Fix: fill <b>Default Item for Selling Groups</b> (and the lump-sum Items) in Costing Settings > "
				"Quotation. Goods lines without their own Item then use that Item and keep their description."
			),
			title=_("Missing Item for quotation"),
		)


def _apply_currency(cs, currency):
	"""Store the Quotation Currency chosen in the dialog on the (submitted) sheet."""
	if currency is None:
		return
	currency = currency or None
	if currency == cs.company_currency():
		currency = None
	if (cs.quotation_currency or None) != currency:
		cs.quotation_currency = currency
		cs.save()


def set_company_letter_head(q, force=False):
	"""Print the Quotation on its company's Default Letter Head. Left alone, a new
	Quotation gets the site-wide default Letter Head, which belongs to IAES, so a
	Fadoir quotation printed with the IAES name, TIN and VRN. On a refresh
	(``force`` False) a letter head someone picked by hand is kept; only a blank
	one or the site default is replaced. Returns True when it changed."""
	lh = frappe.get_cached_value("Company", q.company, "default_letter_head") if q.company else None
	if not lh or q.get("letter_head") == lh:
		return False
	if not force and q.get("letter_head"):
		site_default = frappe.db.get_value("Letter Head", {"is_default": 1}, "name")
		if q.letter_head != site_default:
			return False
	q.letter_head = lh
	return True


def _link_sheet(cs, qname, mode):
	cs.db_set({"quotation": qname, "quotation_layout": mode, "status": "Quoted"})


@frappe.whitelist()
def make_quotation(source_name, mode="Grouped", currency=None):
	"""Create a draft customer Quotation from a submitted Costing Sheet, in the
	sheet's Quotation Currency (``currency`` from the dialog changes it first)."""
	cs = frappe.get_doc("Costing Sheet", source_name)
	cs.check_permission("read")
	_check_quotable(cs)
	if mode not in LAYOUTS:
		mode = "Grouped"
	existing, state = find_quotation(cs)
	if existing and state != 2:
		frappe.throw(
			_("Quotation {0} already exists for this costing. Use Update Quotation instead.").format(existing)
		)

	_apply_currency(cs, currency)
	opp = frappe.get_doc("Opportunity", cs.opportunity)
	q = frappe.new_doc("Quotation")
	q.quotation_to = opp.opportunity_from
	q.party_name = opp.party_name
	q.opportunity = opp.name
	q.company = cs.company
	q.transaction_date = nowdate()
	rate = _set_quotation_currency(cs, q)
	q.ignore_pricing_rule = 1
	q.order_type = "Sales"
	q.costing_sheet = cs.name
	copy_opportunity_details(opp, q)
	fill_quotation_items(cs, q, mode, rate)
	set_company_letter_head(q, force=True)
	q.insert()
	_link_sheet(cs, q.name, mode)
	return q.name


def refresh_quotation(cs, mode=None):
	"""Rewrite the lines of the costing's Draft Quotation from the sheet. Header,
	terms and tax template on the Quotation are kept; taxes and totals are
	recalculated by ERPNext on save. A submitted Quotation is never touched.
	Returns the Quotation name."""
	_check_quotable(cs)
	qname, state = find_quotation(cs)
	if not qname or state == 2:
		frappe.throw(_("This costing has no open Quotation. Use Create > Quotation."))
	if state == 1:
		frappe.throw(
			_(
				"Quotation {0} is submitted and may already be with the customer, so it was not changed. "
				"To revise it: open {0}, click Cancel, then Amend, save the amended Quotation, "
				"and come back here to click Update Quotation."
			).format(qname),
			title=_("Quotation is submitted"),
		)
	q = frappe.get_doc("Quotation", qname)
	q.check_permission("write")
	mode = mode if mode in LAYOUTS else (cs.quotation_layout or guess_layout(cs, q))
	rate = _set_quotation_currency(cs, q)
	fill_quotation_items(cs, q, mode, rate)
	filled = []
	if cs.opportunity and frappe.db.exists("Opportunity", cs.opportunity):
		# Fill details left blank on the Quotation; never overwrite what was typed there
		filled = copy_opportunity_details(frappe.get_doc("Opportunity", cs.opportunity), q)
	q.costing_sheet = cs.name
	q.ignore_pricing_rule = 1
	lh_changed = set_company_letter_head(q)
	q.save()
	note = _("Lines refreshed from Costing Sheet {0} ({1} layout).").format(cs.name, mode)
	if filled:
		note += " " + _("Filled from Opportunity {0}: {1}.").format(cs.opportunity, ", ".join(filled))
	if lh_changed:
		note += " " + _("Letter Head set to {0}, the company's default.").format(q.letter_head)
	q.add_comment("Info", note)
	_link_sheet(cs, q.name, mode)
	return q.name


@frappe.whitelist()
def update_quotation(source_name, mode=None, currency=None):
	cs = frappe.get_doc("Costing Sheet", source_name)
	cs.check_permission("read")
	_check_quotable(cs)
	_apply_currency(cs, currency)
	return refresh_quotation(cs, mode)
