"""Import Costing calculation engine.

Pure Python with no Frappe imports, so it can be unit-tested on its own and
checked line by line against the Excel v3 model
(IAES_Import_Costing_Model_v3_FCC_OPTY-08133.xlsx). The Costing Sheet
controller turns the document into plain dicts, calls ``calculate`` and
writes the results back.

Calculation (matches Excel v3):

Section A - imported goods, two passes per supplier shipment
    pass 1  "all quoted" lines: used only to find the cheapest landed
            unit cost per requested line
    pass 2  "awarded" lines only: each supplier's freight, inspection and
            fixed charges are recalculated on what is actually bought.
            This awarded cost is what gets priced.

    For every line in a pass:
        FOB      = unit price x (1 - discount) x qty x FX rate
        CIF      = FOB x (1 + insurance %)
                   + pre-shipment inspection x FOB / shipment FOB
                   + freight x line weight / shipment weight
                     (by value when the shipment has no weights)
        charges  = CIF x (duty % + IDL % + RDL %)
                   + clearing / agency (typed amount x FOB / shipment FOB,
                     else CIF x clearing %)
                   + local transport (typed amount x FOB / shipment FOB,
                     else CIF x transport %)
                   + FOB x CPF %
                   + fixed charges x FOB / shipment FOB
        landed   = CIF + charges ; unit landed = landed / qty

    Fixed charges are the shipment's TBS, port, Swissport / terminal and
    other charges, plus the DHL service fee when the freight goes by DHL.

Selling price per line = unit cost / (1 - margin), rounded UP to the
nearest 100, times quantity. Labour, site and other costs are rounded per
bucket (section + selling group + per-set flag) so that a labour table
priced as one lump sum gives the same figure as the Excel "Assembly Cost"
line.
"""

from __future__ import annotations

import math
import re

# ---------------------------------------------------------------- constants

FREIGHT_DHL = "DHL Table"
FREIGHT_PER_KG = "Per kg"
FREIGHT_FIXED = "Fixed"
FREIGHT_INCLUDED = "Included in price"
FREIGHT_AUTO = ""  # blank = use the default method from Costing Settings

MATCH_EXACT = "Exact"
MATCH_ALTERNATIVE = "Alternative"
MATCH_REPLACEMENT = "Replacement"

# Incoterms where the supplier price already includes main carriage.
FREIGHT_INCLUDED_INCOTERMS = {"CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}

SECTIONS = ("A", "B", "C", "D", "E")
SECTION_LABELS = {
	"A": "Imported goods",
	"B": "Local goods",
	"C": "Labour",
	"D": "Site and installation",
	"E": "Other costs",
}

QT_SUPPLY = "Supply only"
QT_SUPPLY_INSTALL = "Supply & Installation"
QT_INSTALL = "Installation only"

# Which sections each quotation type uses (B is optional for Installation only:
# it is kept on so local goods typed on an installation job are still costed).
SECTIONS_BY_TYPE = {
	QT_SUPPLY: {"A", "B", "E"},
	QT_SUPPLY_INSTALL: {"A", "B", "C", "D", "E"},
	QT_INSTALL: {"B", "C", "D", "E"},
}

ERROR = "Error"
WARNING = "Warning"

EPS = 1e-9


# ---------------------------------------------------------------- helpers


def flt(v) -> float:
	try:
		if v is None or v == "":
			return 0.0
		return float(v)
	except (TypeError, ValueError):
		return 0.0


def normalise_key(value) -> str:
	"""Part number / HS code key: ignores spaces, case and leading zeros.

	"0806602", "806602" and " 806 602 " all give "806602".
	"1492-fb2m30-l" gives "1492-FB2M30-L".
	"""
	if value is None:
		return ""
	if isinstance(value, float) and value.is_integer():
		value = int(value)
	s = str(value).replace("\xa0", " ")
	s = re.sub(r"\s+", "", s).upper()
	if not s:
		return ""
	if s.isdigit():
		s = s.lstrip("0") or "0"
	return s


def roundup_100(x: float) -> float:
	"""Excel ROUNDUP(x, -2) for positive values."""
	x = round(flt(x), 6)
	if x <= 0:
		return 0.0
	return math.ceil(x / 100.0 - EPS) * 100.0


def selling_price(cost: float, margin: float) -> float:
	if cost <= 0:
		return 0.0
	if margin >= 1:
		margin = 0.99
	return roundup_100(cost / (1.0 - margin))


# ---------------------------------------------------------------- freight


def _table_rate(weight: float, zone: int, table: dict):
	"""Plain table lookup: first listed weight >= shipment weight. None above the table."""
	weights = table.get("weights") or []
	rates = (table.get("rates") or {}).get(int(zone or 0)) or []
	for w, r in zip(weights, rates, strict=False):
		if w + EPS >= weight:
			return flt(r)
	return None


def dhl_rate(weight: float, zone: int, table: dict) -> tuple[float, bool]:
	"""DHL Express price for ``weight`` kg to/from ``zone``.

	``table`` = {
	    "weights": [0.5, 1, ...],                 # listed weights
	    "rates":   {zone: [rate per listed weight]},
	    "adders":  [{"from_kg": 70, "to_kg": 300, "step_kg": 1, "rates": {zone: adder}}],
	    "discount_pct": 0.05, "fuel_pct": 0.0,
	}
	Adder bands follow the DHL rate card: price = price(from_kg) + each started
	step above from_kg x adder. Without a band covering the weight, the listed
	table is used; above the table the price is extrapolated from the last 10 kg
	and flagged as an estimate (the Excel v3 behaviour).
	Returns (amount, is_estimate).
	"""
	weights = table.get("weights") or []
	rates = (table.get("rates") or {}).get(int(zone or 0)) or []
	if weight <= 0 or not weights or not rates:
		return 0.0, False
	base, estimate = _dhl_base(weight, int(zone), table, 0)
	factor = (1 - flt(table.get("discount_pct"))) * (1 + flt(table.get("fuel_pct")))
	return base * factor, estimate


def _dhl_base(weight, zone, table, depth):
	for band in table.get("adders") or []:
		lo, hi = flt(band.get("from_kg")), flt(band.get("to_kg"))
		step = flt(band.get("step_kg")) or 1.0
		if lo + EPS < weight <= hi + EPS and depth < 10:
			listed = _table_rate(weight, zone, table)
			# a listed weight that is exactly the shipment weight wins
			if listed is not None and any(abs(w - weight) < EPS for w in table["weights"]):
				return listed, False
			start, est = _dhl_base(lo, zone, table, depth + 1)
			steps = math.ceil((weight - lo) / step - EPS)
			return start + steps * flt((band.get("rates") or {}).get(zone)), est
	listed = _table_rate(weight, zone, table)
	if listed is not None:
		return listed, False
	weights = table["weights"]
	rates = table["rates"][zone]
	max_w, last = weights[-1], flt(rates[-1])
	ref = _table_rate(max_w - 10, zone, table)
	slope = (last - ref) / 10.0 if ref is not None else 0.0
	return last + (weight - max_w) * slope, True


def dhl_listed_max(table: dict) -> float:
	"""Heaviest weight listed in the rate table (70 kg on the DHL card)."""
	weights = table.get("weights") or []
	return weights[-1] if weights else 0.0


def dhl_max_weight(table: dict) -> float:
	"""Heaviest weight DHL can price without an estimate."""
	weights = table.get("weights") or []
	top = weights[-1] if weights else 0.0
	for band in table.get("adders") or []:
		top = max(top, flt(band.get("to_kg")))
	return top


def resolve_freight_method(ship: dict, weight: float, settings: dict) -> tuple[str, float]:
	"""Returns (method, rate_or_amount) after applying defaults from settings."""
	if ship.get("price_includes_freight"):
		return FREIGHT_INCLUDED, 0.0
	method = ship.get("freight_method") or FREIGHT_AUTO
	value = flt(ship.get("freight_value"))
	if method != FREIGHT_AUTO:
		if method == FREIGHT_PER_KG and value == 0:
			value = flt(ship.get("default_rate_per_kg"))
		return method, value
	switch = flt(settings.get("dhl_switch_weight"))
	if switch <= 0:
		switch = dhl_listed_max(settings.get("dhl_table") or {})
	if weight <= switch:
		return FREIGHT_DHL, 0.0
	if ship.get("auto_method") == FREIGHT_FIXED:
		return FREIGHT_FIXED, value
	return FREIGHT_PER_KG, value or flt(ship.get("default_rate_per_kg"))


def freight_amount(method: str, value: float, weight: float, fob: float, zone, table: dict):
	"""Returns (amount, is_estimate)."""
	if fob <= 0:
		return 0.0, False
	if method == FREIGHT_INCLUDED:
		return 0.0, False
	if method == FREIGHT_FIXED:
		return value, False
	if method == FREIGHT_PER_KG:
		return value * weight, False
	if method == FREIGHT_DHL:
		return dhl_rate(weight, zone, table)
	return 0.0, False


FREIGHT_MIXED = "Mixed"


def _line_freights(ship: dict, lines: list[dict], settings: dict) -> dict:
	"""Freight for one supplier shipment, shared out to its lines (``ln["_freight"]``).

	Lines whose requested item has no freight method of its own follow the
	shipment row (or the sheet-wide method, else the automatic DHL / per kg
	rule on their combined weight). A requested item can set its own method:
	all DHL lines of a supplier travel as one DHL parcel, per kg lines pay
	their own weight x rate, an item with a fixed amount carries that amount,
	and "Included in price" adds no freight. Within each group freight is
	shared by weight, or by value when the group has no weights. With no item
	methods this is exactly one group, as before."""
	table = settings.get("dhl_table") or {}
	default_lines = [ln for ln in lines if not ln.get("_fm")]
	m0, v0 = resolve_freight_method(ship, sum(ln["_weight"] for ln in default_lines), settings)
	kg_rate = v0 if (m0 == FREIGHT_PER_KG and v0) else flt(ship.get("default_rate_per_kg"))

	groups: dict = {}
	for ln in lines:
		fm = ln.get("_fm") or ""
		if not fm:
			method, value = m0, v0
		else:
			method, value = fm, flt(ln.get("_fv"))
			if method == FREIGHT_PER_KG and value == 0:
				value = kg_rate
		if method == FREIGHT_FIXED:
			key = ("fixed-item", id(ln)) if fm else ("fixed",)
		elif method == FREIGHT_PER_KG:
			key = ("kg", round(value, 6))
		else:
			key = (method,)
		g = groups.setdefault(key, dict(method=method, value=value, lines=[]))
		g["lines"].append(ln)
		ln["_method"] = method

	total, estimate, dhl_weight, out = 0.0, False, 0.0, []
	for g in groups.values():
		gw = sum(ln["_weight"] for ln in g["lines"])
		gf = sum(ln["_fob"] for ln in g["lines"])
		amount, est = freight_amount(g["method"], g["value"], gw, gf, ship.get("zone"), table)
		estimate = estimate or est
		if g["method"] == FREIGHT_DHL:
			dhl_weight = gw
		for ln in g["lines"]:
			if gw > 0:
				ln["_freight"] = amount * ln["_weight"] / gw
			else:
				ln["_freight"] = amount * ln["_fob"] / gf if gf else 0.0
		total += amount
		out.append(dict(method=g["method"], freight=amount, weight=gw, fob=gf))

	methods = {g["method"] for g in out}
	if not methods:
		label = m0
	elif len(methods) == 1:
		label = methods.pop()
	else:
		label = FREIGHT_MIXED
	return dict(
		method=label,
		freight=total,
		estimate=estimate,
		groups=out,
		dhl_weight=dhl_weight,
		uses_dhl=any(g["method"] == FREIGHT_DHL and g["fob"] > 0 for g in out),
	)


# ---------------------------------------------------------------- section A


def _duty_for_offer(offer: dict, ship: dict, hs_register: dict) -> tuple[float, float]:
	"""Typed rate wins; else HS register; else the shipment default. IDL from the register."""
	hs = normalise_key(offer.get("hs_code"))
	reg = hs_register.get(hs) if hs else None
	typed = offer.get("duty_pct")
	if typed is not None and typed != "":
		duty = flt(typed)
	elif reg is not None and reg.get("duty_pct") is not None:
		duty = flt(reg.get("duty_pct"))
	else:
		duty = flt(ship.get("default_duty_pct"))
	idl = flt(reg.get("idl_pct")) if reg else 0.0
	return duty, idl


def _shipment_pass(ship: dict, lines: list[dict], rates: dict, settings: dict) -> dict:
	"""Landed cost of one supplier shipment over ``lines`` (offers with qty > 0)."""
	fx = flt(ship.get("fx_rate"))
	disc = flt(ship.get("discount_pct"))
	for ln in lines:
		ln["_fob"] = flt(ln["unit_price"]) * (1 - disc) * ln["_qty"] * fx
		ln["_weight"] = flt(ln.get("unit_weight")) * ln["_qty"]
	fob = sum(ln["_fob"] for ln in lines)
	weight = sum(ln["_weight"] for ln in lines)

	fr = _line_freights(ship, lines, settings)
	method, freight, estimate = fr["method"], fr["freight"], fr["estimate"]
	ins_pct = flt(ship.get("insurance_pct"))
	psi = flt(ship.get("psi")) if fob > 0 else 0.0
	fixed = flt(ship.get("fixed_charges")) if fob > 0 else 0.0
	dhl_fee = flt(ship.get("dhl_service_fee")) if fob > 0 and fr["uses_dhl"] else 0.0
	fixed += dhl_fee
	clearing = flt(ship.get("clearing_pct"))
	clearing_fixed = flt(ship.get("clearing_amount")) if fob > 0 else 0.0
	transport = flt(ship.get("transport_pct"))
	transport_fixed = flt(ship.get("transport_amount")) if fob > 0 else 0.0
	rdl, cpf = flt(rates.get("rdl_pct")), flt(rates.get("cpf_pct"))

	tot = dict(duty=0.0, idl=0.0, rdl=0.0, cpf=0.0, clearing=0.0, transport=0.0, landed=0.0, cif=0.0)
	duty_by_rate: dict[float, float] = {}
	for ln in lines:
		share = ln["_fob"] / fob if fob else 0.0
		cif = ln["_fob"] * (1 + ins_pct) + psi * share + ln["_freight"]
		duty_amt = cif * ln["_duty"]
		idl_amt = cif * ln["_idl"]
		# a typed transport amount replaces the % of CIF
		transport_amt = transport_fixed * share if transport_fixed else cif * transport
		# a typed clearing / agency amount replaces the % of CIF the same way
		clearing_amt = clearing_fixed * share if clearing_fixed else cif * clearing
		charges = (
			duty_amt + idl_amt + cif * rdl + clearing_amt + transport_amt + ln["_fob"] * cpf + fixed * share
		)
		landed = cif + charges
		ln["_landed"] = landed
		ln["_unit"] = landed / ln["_qty"] if ln["_qty"] else 0.0
		tot["cif"] += cif
		tot["duty"] += duty_amt
		tot["idl"] += idl_amt
		tot["rdl"] += cif * rdl
		tot["cpf"] += ln["_fob"] * cpf
		tot["clearing"] += clearing_amt
		tot["transport"] += transport_amt
		tot["landed"] += landed
		key = round(ln["_duty"], 4)
		duty_by_rate[key] = duty_by_rate.get(key, 0.0) + duty_amt

	insurance = fob * ins_pct
	vat_info = (tot["cif"] + tot["duty"] + tot["idl"]) * flt(rates.get("vat_pct"))
	return dict(
		fob=fob,
		weight=weight,
		freight_method=method,
		freight=freight,
		freight_estimate=estimate,
		freight_groups=fr["groups"],
		dhl_weight=fr["dhl_weight"],
		insurance=insurance,
		psi=psi,
		cif=tot["cif"],
		duty=tot["duty"],
		idl=tot["idl"],
		rdl=tot["rdl"],
		cpf=tot["cpf"],
		clearing=tot["clearing"],
		transport=tot["transport"],
		fixed=fixed,
		dhl_service_fee=dhl_fee,
		landed=tot["landed"],
		factor=(tot["landed"] / fob) if fob else 0.0,
		vat_info=vat_info,
		duty_by_rate=duty_by_rate,
	)


def calculate_imported(data: dict, settings: dict, checks: list) -> dict:
	sets = flt(data.get("sets")) or 1.0
	items = data.get("imported_items") or []
	ships = {s["supplier"]: s for s in (data.get("shipments") or [])}
	offers = data.get("offers") or []
	hs_register = data.get("hs_register") or {}
	rates = data.get("rates") or {}

	by_code, by_part = {}, {}
	for it in items:
		it["_qty"] = flt(it.get("qty_per_set")) * sets
		if it.get("item_code"):
			by_code.setdefault(it["item_code"], it)
		pk = normalise_key(it.get("part_no"))
		if pk:
			by_part.setdefault(pk, it)

	# ---- match offers to requested lines
	for off in offers:
		off["_item"] = None
		it = None
		if off.get("item_code") and off["item_code"] in by_code:
			it = by_code[off["item_code"]]
		if it is None:
			it = by_part.get(normalise_key(off.get("part_no")))
		ship = ships.get(off.get("supplier"))
		if it is None or ship is None or flt(off.get("unit_price")) <= 0:
			off["_qty"] = 0.0
			if it is None and flt(off.get("unit_price")) > 0:
				checks.append(_chk(WARNING, "offers", off, "Not in requested items - not costed"))
			if ship is None:
				checks.append(_chk(ERROR, "offers", off, "Supplier has no shipment row"))
			continue
		off["_item"] = it
		off["_qty"] = it["_qty"]
		off["_fm"] = it.get("freight_method") or ""
		off["_fv"] = flt(it.get("freight_value"))
		off["_duty"], off["_idl"] = _duty_for_offer(off, ship, hs_register)

	priced = [o for o in offers if o["_item"] is not None and o["_qty"] > 0]

	# ---- pass 1: all quoted lines
	pass1 = {}
	for sup, ship in ships.items():
		lines = [o for o in priced if o["supplier"] == sup]
		pass1[sup] = _shipment_pass(ship, lines, rates, settings)
		for o in lines:
			o["unit_all"] = o["_unit"]

	# ---- selection: cheapest eligible offer per requested line
	for it in items:
		cands = [o for o in priced if o["_item"] is it]
		eligible = [
			o
			for o in cands
			if (o.get("match_type") or MATCH_EXACT) == MATCH_EXACT or o.get("engineer_confirmed")
		]
		cheapest = min(eligible, key=lambda o: o["unit_all"]) if eligible else None
		it["cheapest_supplier"] = cheapest["supplier"] if cheapest else ""
		it["lowest_unit_cost"] = cheapest["unit_all"] if cheapest else 0.0
		override = it.get("award_override") or ""
		chosen = cheapest
		if override:
			forced = [o for o in cands if o["supplier"] == override]
			if not forced:
				checks.append(_chk(ERROR, "imported_items", it, f"Award override {override} has no offer"))
				chosen = None
			else:
				chosen = min(forced, key=lambda o: o["unit_all"])
				if chosen not in eligible:
					checks.append(
						_chk(
							ERROR,
							"imported_items",
							it,
							"{} offer needs engineer confirmation".format(chosen.get("match_type")),
						)
					)
				if cheapest is None or override != cheapest["supplier"]:
					if not (it.get("override_reason") or "").strip():
						checks.append(
							_chk(ERROR, "imported_items", it, "Reason required: override is not the cheapest")
						)
					else:
						checks.append(_chk(WARNING, "imported_items", it, "Override (not cheapest)"))
		it["_chosen"] = chosen
		it["awarded_supplier"] = chosen["supplier"] if chosen else ""
		if chosen is None and not override:
			if cands:
				checks.append(_chk(ERROR, "imported_items", it, "Only unconfirmed alternatives offered"))
			else:
				checks.append(_chk(ERROR, "imported_items", it, "No price"))
	for o in offers:
		o["awarded"] = 1 if (o["_item"] is not None and o["_item"].get("_chosen") is o) else 0

	# ---- pass 2: awarded lines only
	pass2 = {}
	for sup, ship in ships.items():
		lines = [o for o in priced if o["supplier"] == sup and o["awarded"]]
		pass2[sup] = _shipment_pass(ship, lines, rates, settings)
		for o in lines:
			o["unit_awarded"] = o["_unit"]
		for o in priced:
			if o["supplier"] == sup and not o["awarded"]:
				o["unit_awarded"] = 0.0
		_shipment_checks(sup, ship, pass2[sup], lines, settings, checks)

	for o in offers:
		o.setdefault("unit_all", 0.0)
		o.setdefault("unit_awarded", 0.0)
		o["qty"] = o["_qty"]
		o["duty_used"] = o.get("_duty", 0.0)
		o["idl_used"] = o.get("_idl", 0.0)
		o["matched_row"] = o["_item"].get("idx") if o["_item"] is not None else None

	for it in items:
		it["unit_cost"] = it["_chosen"]["unit_awarded"] if it.get("_chosen") else 0.0

	# DHL reference for shipments within the courier table
	max_w = dhl_listed_max(settings.get("dhl_table") or {})
	for sup, ship in ships.items():
		p2 = pass2[sup]
		ref = 0.0
		if 0 < p2["weight"] <= max_w and ship.get("zone"):
			ref, _ = dhl_rate(p2["weight"], ship.get("zone"), settings.get("dhl_table") or {})
		p2["dhl_reference"] = ref

	return dict(pass1=pass1, pass2=pass2)


def _shipment_checks(sup, ship, p2, lines, settings, checks):
	if not lines:
		return
	if flt(ship.get("fx_rate")) <= 0:
		checks.append(
			_chk(ERROR, "shipments", ship, "{}: no exchange rate for {}".format(sup, ship.get("currency")))
		)
	for o in lines:
		if o.get("_method") in (FREIGHT_DHL, FREIGHT_PER_KG) and flt(o.get("unit_weight")) <= 0:
			checks.append(_chk(WARNING, "offers", o, "No weight - freight shared by value"))
	for g in p2.get("freight_groups") or []:
		if g["method"] != FREIGHT_INCLUDED and g["fob"] > 0 and g["freight"] <= 0:
			checks.append(
				_chk(
					ERROR,
					"shipments",
					ship,
					"{}: no freight figure ({}) - enter a rate or amount".format(sup, g["method"]),
				)
			)
	if p2["freight_estimate"]:
		level = ERROR if settings.get("block_freight_estimate") else WARNING
		checks.append(
			_chk(
				level,
				"shipments",
				ship,
				"{}: freight ESTIMATE - {:.1f} kg is above the {:.0f} kg courier table; use Per kg or Fixed".format(
					sup, p2["dhl_weight"] or p2["weight"], dhl_max_weight(settings.get("dhl_table") or {})
				),
			)
		)


def _chk(level, table, row, message):
	return dict(level=level, table=table, idx=row.get("idx"), message=message)


# ---------------------------------------------------------------- selling


def _group_margin(group_margins, group):
	"""Margin typed on a Selling Group row, or None when the group has none."""
	if not group or not group_margins:
		return None
	m = group_margins.get(group)
	return flt(m) if m not in (None, "") else None


def _line_selling(section, rows, margin_default, margin_min, sets, checks, table, group_margins=None):
	"""Sections A and B: per-line rounding, like the Excel Summary sheet.

	Margin used: the row's own margin, else its selling group's margin, else
	the section margin."""
	for r in rows:
		m = r.get("margin_override")
		if m in (None, ""):
			m = _group_margin(group_margins, r.get("selling_group"))
		m = flt(m) if m is not None else margin_default
		r["margin_used"] = m
		unit_cost = flt(r.get("unit_cost"))
		r["unit_sp"] = selling_price(unit_cost, m)
		qps = flt(r.get("qty_per_set"))
		r["cost_per_set"] = qps * unit_cost
		r["sp_per_set"] = qps * r["unit_sp"]
		r["total_cost"] = r["cost_per_set"] * sets
		r["total_sp"] = r["sp_per_set"] * sets
		if unit_cost > 0 and r["unit_sp"] < unit_cost - EPS:
			checks.append(_chk(ERROR, table, r, "Sells below cost"))
		elif unit_cost > 0 and m + EPS < margin_min:
			checks.append(
				_chk(ERROR, table, r, f"Margin {m * 100:.1f}% below minimum {margin_min * 100:.1f}%")
			)


def _bucket_selling(rows, section_margin, margin_min, sets, checks, table, group_margins=None):
	"""Sections C, D, E: costs summed per (selling group, per-set) bucket and
	rounded once, so a labour table sold as one lump sum matches Excel.
	A bucket inside a selling group with its own margin uses that margin."""
	buckets: dict[tuple, list] = {}
	for r in rows:
		buckets.setdefault((r.get("selling_group") or "", bool(r.get("per_set"))), []).append(r)
	out = []
	for (group, per_set), members in buckets.items():
		cost = sum(flt(r.get("amount")) for r in members)
		gm = _group_margin(group_margins, group)
		margin = gm if gm is not None else section_margin
		sp = selling_price(cost, margin)
		if gm is not None and cost > 0 and gm + EPS < margin_min:
			checks.append(
				_chk(
					ERROR,
					table,
					{},
					f"Group {group}: margin {gm * 100:.1f}% below minimum {margin_min * 100:.1f}%",
				)
			)
		mult = sets if per_set else 1.0
		# informative per-line SP (unrounded share of the bucket)
		for r in members:
			r["sp_amount"] = sp * flt(r.get("amount")) / cost if cost else 0.0
			r["total_cost"] = flt(r.get("amount")) * mult
			r["total_sp"] = r["sp_amount"] * mult
		out.append(
			dict(
				group=group,
				per_set=per_set,
				margin=margin,
				cost=cost,
				sp=sp,
				total_cost=cost * mult,
				total_sp=sp * mult,
			)
		)
	if section_margin + EPS < margin_min and rows:
		checks.append(
			_chk(
				ERROR, table, {}, f"Section margin {margin * 100:.1f}% below minimum {margin_min * 100:.1f}%"
			)
		)
	return out


def calculate(data: dict, settings: dict) -> dict:
	"""Main entry point.

	data keys: quotation_type, sets, rates, hs_register, shipments, offers,
	imported_items, local_items, labour_items, site_items, other_items,
	local_costs {transport_amount, transport_pct, other_amount, other_pct},
	margins {A: (target, min), ...}, group_margins {group: margin},
	contingency_pct. Requested items may carry freight_method / freight_value.
	settings keys: dhl_table, dhl_switch_weight, block_freight_estimate
	"""
	checks: list[dict] = []
	sets = flt(data.get("sets")) or 1.0
	enabled = SECTIONS_BY_TYPE.get(data.get("quotation_type"), set(SECTIONS))
	margins = data.get("margins") or {}
	group_margins = data.get("group_margins") or {}

	def mg(sec):
		t, mn = margins.get(sec, (0.0, 0.0))
		return flt(t), flt(mn)

	result = dict(sections={}, checks=checks, sets=sets)

	# A
	if "A" in enabled:
		imp = calculate_imported(data, settings, checks)
		result["shipments"] = imp
		_line_selling(
			"A", data.get("imported_items") or [], *mg("A"), sets, checks, "imported_items", group_margins
		)
	else:
		result["shipments"] = dict(pass1={}, pass2={})

	# B
	if "B" in enabled:
		for r in data.get("local_items") or []:
			if flt(r.get("unit_cost")) <= 0 and (r.get("description") or r.get("item_code")):
				checks.append(_chk(ERROR, "local_items", r, "No price"))
		result["local_costs"] = local_costs(
			data.get("local_items") or [], data.get("local_costs") or {}, sets
		)
		# margin is applied on the goods price plus its share of transport and other costs
		local_rows = data.get("local_items") or []
		for r in local_rows:
			r["_goods_unit_cost"] = flt(r.get("unit_cost"))
			r["unit_cost"] = flt(r.get("loaded_unit_cost"))
		_line_selling("B", local_rows, *mg("B"), sets, checks, "local_items", group_margins)
		for r in local_rows:
			r["unit_cost"] = r.pop("_goods_unit_cost")
	else:
		result["local_costs"] = dict(goods=0.0, transport=0.0, other=0.0)

	# C, D, E
	for r in data.get("labour_items") or []:
		r["amount"] = flt(r.get("people")) * flt(r.get("days")) * flt(r.get("day_rate"))
	for r in data.get("site_items") or []:
		days = flt(r.get("days")) if r.get("days") not in (None, "") else 1.0
		r["amount"] = flt(r.get("qty")) * (days or 1.0) * flt(r.get("rate"))
	for r in data.get("other_items") or []:
		r["amount"] = flt(r.get("qty")) * flt(r.get("rate"))

	site_rows = list(data.get("site_items") or [])
	contingency_pct = flt(data.get("contingency_pct"))
	contingency_row = None
	if "D" in enabled and contingency_pct and site_rows:
		base = sum(r["amount"] * (sets if r.get("per_set") else 1) for r in site_rows)
		contingency_row = dict(
			description="Contingency", amount=base * contingency_pct, per_set=0, selling_group=""
		)
		site_rows.append(contingency_row)

	buckets = {}
	for sec, key, table in (
		("C", "labour_items", "labour_items"),
		("D", None, "site_items"),
		("E", "other_items", "other_items"),
	):
		if sec not in enabled:
			continue
		rows = site_rows if sec == "D" else (data.get(key) or [])
		buckets[sec] = _bucket_selling(rows, *mg(sec), sets, checks, table, group_margins)
	result["buckets"] = buckets
	result["contingency"] = contingency_row["amount"] if contingency_row else 0.0

	# ---- section totals
	def line_tot(rows):
		return (
			sum(flt(r.get("total_cost")) for r in rows),
			sum(flt(r.get("total_sp")) for r in rows),
			sum(flt(r.get("cost_per_set")) for r in rows),
			sum(flt(r.get("sp_per_set")) for r in rows),
		)

	for sec in SECTIONS:
		if sec not in enabled:
			result["sections"][sec] = dict(cost=0.0, sp=0.0)
			continue
		if sec == "A":
			c, s, _, _ = line_tot(data.get("imported_items") or [])
		elif sec == "B":
			c, s, _, _ = line_tot(data.get("local_items") or [])
		else:
			c = sum(b["total_cost"] for b in buckets.get(sec, []))
			s = sum(b["total_sp"] for b in buckets.get(sec, []))
		result["sections"][sec] = dict(cost=c, sp=s, gp=s - c, gp_pct=((s - c) / s) if s else 0.0)

	total_cost = sum(v["cost"] for v in result["sections"].values())
	total_sp = sum(v["sp"] for v in result["sections"].values())
	vat = total_sp * flt((data.get("rates") or {}).get("vat_pct"))
	result.update(
		total_cost=total_cost,
		total_sp=total_sp,
		gross_profit=total_sp - total_cost,
		gp_pct=((total_sp - total_cost) / total_sp) if total_sp else 0.0,
		vat=vat,
		total_incl_vat=total_sp + vat,
		has_errors=any(c["level"] == ERROR for c in checks),
	)
	result["groups"] = _group_totals(data, buckets, sets, enabled)
	return result


def local_costs(rows: list[dict], costs: dict, sets: float) -> dict:
	"""Local transport and other / general costs for section B (local goods).

	costs = {transport_amount, transport_pct, other_amount, other_pct}; the
	percents are fractions of the goods price. Each is for the whole job: a typed
	amount replaces the percent and is shared over the priced rows by goods value
	(qty x unit cost); a percent is applied to each row's goods value. Writes
	``loaded_unit_cost`` (goods price + its share of both costs, per unit) on every
	row and returns the job totals {goods, transport, other}. With all four blank
	the loaded cost is the goods price, so older sheets keep their totals."""
	sets = flt(sets) or 1.0
	goods = {}
	for i, r in enumerate(rows):
		qty = flt(r.get("qty_per_set")) * sets
		unit = flt(r.get("unit_cost"))
		goods[i] = unit * qty if unit > 0 and qty > 0 else 0.0
	total = sum(goods.values())
	out = dict(goods=total, transport=0.0, other=0.0)
	for i, r in enumerate(rows):
		share = goods[i] / total if total else 0.0
		extra = 0.0
		for key in ("transport", "other"):
			amount = flt(costs.get(key + "_amount"))
			pct = flt(costs.get(key + "_pct"))
			part = amount * share if amount else goods[i] * pct
			out[key] += part
			extra += part
		qty = flt(r.get("qty_per_set")) * sets
		r["loaded_unit_cost"] = flt(r.get("unit_cost")) + (extra / qty if qty else 0.0)
	return out


def _group_totals(data, buckets, sets, enabled):
	"""Selling groups: rows sold as one line (e.g. FCC: one Remote IO box)."""
	groups: dict[str, dict] = {}

	def g(name):
		return groups.setdefault(name, dict(sp_per_set=0.0, sp_job=0.0, cost_per_set=0.0, cost_job=0.0))

	for sec, key in (("A", "imported_items"), ("B", "local_items")):
		if sec not in enabled:
			continue
		for r in data.get(key) or []:
			if r.get("selling_group"):
				gg = g(r["selling_group"])
				gg["sp_per_set"] += flt(r.get("sp_per_set"))
				gg["cost_per_set"] += flt(r.get("cost_per_set"))
	for bl in buckets.values():
		for b in bl:
			if not b["group"]:
				continue
			gg = g(b["group"])
			if b["per_set"]:
				gg["sp_per_set"] += b["sp"]
				gg["cost_per_set"] += b["cost"]
			else:
				gg["sp_job"] += b["sp"]
				gg["cost_job"] += b["cost"]
	for gg in groups.values():
		gg["total_sp"] = gg["sp_per_set"] * sets + gg["sp_job"]
		gg["total_cost"] = gg["cost_per_set"] * sets + gg["cost_job"]
		if gg["sp_job"]:
			gg["qty"], gg["rate"] = 1.0, gg["total_sp"]
		else:
			gg["qty"], gg["rate"] = sets, gg["sp_per_set"]
	return groups


# ---------------------------------------------------------------- local goods offers


def award_local_offers(rows: list[dict], offers: list[dict]) -> list[str]:
	"""Pick the offer each Local Goods row is costed at.

	rows:   dicts with item_code and award_override (a supplier, optional)
	offers: dicts with item_code, supplier and unit_cost (company currency)

	Offers are matched to rows by Item. A row with matching priced offers takes the
	offer from its award_override supplier, else the cheapest (first one on a tie).
	Writes to each row: offer (index into offers or None), cheapest_offer,
	lowest_unit_cost. Writes awarded / cheapest flags on the offers. A row with no
	matching offer is left alone, so rows typed by hand keep their own unit cost.
	Returns warning messages (row idx, text) for overrides that have no offer."""
	by_code = {}
	for i, o in enumerate(offers):
		o["awarded"] = 0
		o["cheapest"] = 0
		if o.get("item_code") and flt(o.get("unit_cost")) > 0:
			by_code.setdefault(o["item_code"], []).append(i)
	warnings = []
	for r in rows:
		r["offer"] = r["cheapest_offer"] = None
		r["lowest_unit_cost"] = 0.0
		idxs = by_code.get(r.get("item_code")) or []
		if not idxs:
			if r.get("award_override"):
				warnings.append(
					(r.get("idx"), f"Award to {r['award_override']}: no local offer for this item")
				)
			continue
		cheapest = min(idxs, key=lambda i: (flt(offers[i]["unit_cost"]), i))
		chosen = cheapest
		want = r.get("award_override")
		if want:
			mine = [i for i in idxs if offers[i].get("supplier") == want]
			if mine:
				chosen = min(mine, key=lambda i: (flt(offers[i]["unit_cost"]), i))
			else:
				warnings.append(
					(r.get("idx"), f"Award to {want}: no offer from this supplier - cheapest used")
				)
		r["offer"] = chosen
		r["cheapest_offer"] = cheapest
		r["lowest_unit_cost"] = flt(offers[cheapest]["unit_cost"])
		offers[cheapest]["cheapest"] = 1
		offers[chosen]["awarded"] = 1
	return warnings


# ---------------------------------------------------------------- margin guide
def short_amount(v: float) -> str:
	"""5000000 -> '5m', 150000000 -> '150m', 1500000000 -> '1.5bn'."""
	v = flt(v)
	if v >= 1e9:
		return f"{v / 1e9:g}bn"
	if v >= 1e6:
		return f"{v / 1e6:g}m"
	return f"{v:,.0f}"


def find_margin_band(rows: list[dict], industry, value: float):
	"""The Margin Guide row for this customer industry and total selling (TZS).
	A row for the industry wins over a row with a blank industry (all others)."""
	value = flt(value)

	def fits(r):
		lo, hi = flt(r.get("from_value")), flt(r.get("to_value"))
		return value >= lo and (hi <= 0 or value < hi)

	own = [r for r in rows if industry and r.get("industry") == industry and fits(r)]
	other = [r for r in rows if not r.get("industry") and fits(r)]
	found = own or other
	return found[0] if found else None


def markup_pct(margin_pct: float) -> float:
	m = flt(margin_pct)
	return 100.0 * m / (100.0 - m) if m < 100 else 0.0


def margin_guide(rows, industry, total_sp, gp_pct, sp_a=0.0, fob=0.0, max_price_to_fob=0.0):
	"""Text for the sheet and the warnings (never errors) for the checks list.
	Percentages are whole numbers (25 = 25%)."""
	warnings = []
	text = ""
	band = find_margin_band(rows or [], industry, total_sp) if flt(total_sp) > 0 else None
	if band:
		lo, hi = flt(band.get("low_margin")), flt(band.get("high_margin"))
		start, end = flt(band.get("from_value")), flt(band.get("to_value"))
		size = (
			f"over {short_amount(start)}"
			if end <= 0
			else (
				f"under {short_amount(end)}"
				if start <= 0
				else f"{short_amount(start)} to {short_amount(end)}"
			)
		)
		name = band.get("sector") or band.get("industry") or "Other sectors"
		text = (
			f"{name}, {size} TZS: {lo:g}% to {hi:g}% margin on selling price "
			f"(markup {markup_pct(lo):.0f}% to {markup_pct(hi):.0f}% on cost). This sheet: {flt(gp_pct):.1f}%."
		)
		if flt(gp_pct) < lo - 0.05:
			warnings.append(
				f"Margin guide: GP {flt(gp_pct):.1f}% is below the {lo:g}% to {hi:g}% band for {name}, {size} - note the reason"
			)
		elif flt(gp_pct) > hi + 0.05:
			warnings.append(
				f"Margin guide: GP {flt(gp_pct):.1f}% is above the {lo:g}% to {hi:g}% band for {name}, {size} - check the price is competitive"
			)
	elif rows and flt(total_sp) > 0:
		text = "No Margin Guide row fits this industry and value."
	ratio = flt(sp_a) / flt(fob) if flt(fob) > 0 else 0.0
	if flt(max_price_to_fob) > 0 and ratio > flt(max_price_to_fob):
		warnings.append(
			f"Imported goods sell at {ratio:.1f} times FOB (guide: up to {flt(max_price_to_fob):g}). "
			"Fixed charges are high for this consignment: combine shipments, use courier or quote ex-stock before changing the margin"
		)
	return text, warnings
