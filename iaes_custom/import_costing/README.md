# Import Costing (module of iaes_custom)

Costs IAES quotations in ERPNext v15: Opportunity → Supplier Quotations → **Costing Sheet** → customer Quotation.
The calculation reproduces the Excel model `IAES_Import_Costing_Model_v3_FCC_OPTY-08133.xlsx` exactly
(FCC OPTY-08133: TZS 336,659,000 for 10 boxes excl. VAT, cost TZS 201,933,331).

## What is in the module

| DocType | Purpose |
|---|---|
| **Costing Sheet** (submittable, `CST-YYYY-#####`) | One costing per Opportunity. Sections A to E, switched by Quotation Type. |
| **Costing Settings** (single) | Exchange rates with FX buffer and date, VAT / RDL / CPF, default local charges, margins (target and minimum per section), freight defaults, DHL rate card, items used on the Quotation. |
| **Costing Labour Rate** | Roles and day rates (seeded from the Excel LABOUR / Base sheets). |
| **Installation Template** | Reusable packages of labour, site, local-goods and other rows (seeded: site installation, panel assembly per box, panel base per box). |

Custom fields (created on migrate): Customs Tariff Number → *Import Duty %*, *IDL %*, *Duty Source*;
Country → *DHL Express Zone*; Supplier → *Costing: Local or Imported*; Quotation → *Costing Sheet*.
Opportunity gets a **Create → Costing Sheet** button.

## Sections and quotation types

| Section | Supply only | Supply & Installation | Installation only |
|---|---|---|---|
| A. Imported goods | ✓ | ✓ | – |
| B. Local goods | ✓ | ✓ | ✓ (optional) |
| C. Labour | – | ✓ | ✓ |
| D. Site and installation | – | ✓ | ✓ |
| E. Other / one-off | ✓ | ✓ | ✓ |

## Calculation (engine.py)

Section A, per supplier shipment, two passes:

1. **All quoted lines** → landed unit cost per offer → cheapest *eligible* offer per requested line
   (Alternative / Replacement offers count only once an engineer ticks *Engineer Confirmed*).
2. **Awarded lines only** → freight, inspection and fixed charges recalculated on what is actually bought.
   This is the cost that is priced.

Per line: FOB = price × (1 − discount) × qty × FX; CIF = FOB × (1 + insurance) + inspection share (by value)
+ freight share (by weight, by value if no weights); then duty % and IDL % on CIF, RDL on CIF, CPF on FOB,
clearing and local transport on CIF, fixed charges shared by value.

Duty per line: *Duty % Override* on the offer, else the HS code's Import Duty %, else the shipment's default duty.
Part matching: by Item, else by part number ignoring spaces, case and leading zeros.

Selling price = cost / (1 − margin), rounded **up** to the nearest 100: per line for A and B (as in the Excel
Summary); for C, D and E once per bucket (section + selling group + per-set), so a labour table sold as one
lump gives the Excel figure (e.g. panel assembly 2,110,000 → 3,516,700 per box).

Margin used: the row's own *Margin %* (imported and local goods), else the *Margin %* on its Selling Group
row (applies to every row in the group, labour and site buckets included), else the section margin on the
Details tab. *Set for Selected Rows* under the Imported and Local grids sets or clears the margin on the ticked
rows (all rows when none are ticked).

**Selling groups** sell many rows as one Quotation line (FCC: about 30 components + assembly = one box).

## Local suppliers (section B)

*Get → Supplier Quotations* sorts quotations by supplier. A supplier is **local** when its Supplier record has
*Costing: Local or Imported* = Local, or, left blank, when its country is the company's country or the quotation
is in the company currency (TZS). *Imported* on the Supplier forces section A.

- Local quotation lines go to **B. Local Goods → Local supplier offers** (supplier, Supplier Quotation, price,
  converted to TZS with the FX buffer when quoted in another currency). No shipment row, duty or import charges.
- Each quoted Item gets a Local Goods row. If the Item was only requested in A (no imported offer), the row moves
  from A to B with its qty, selling group and margin. If it also has imported offers it stays in A, and Get says so.
- A Local Goods row with offers for its Item is costed at the cheapest one, or at the supplier in *Award to
  Supplier*; *Awarded Supplier*, *Cheapest Supplier*, *Lowest Offer* and *Supplier Quotation* show the result.
  Rows with no offer keep the unit cost typed on them, so older sheets do not change.
- Pressing Get on a sheet where an earlier Get put a local quotation into A moves it to B.
- **Local transport and other costs**: *Local Transport* and *Other / General* at the top of the B. Local Goods
  tab, each a typed amount for the whole job or a % of the local goods price (a typed amount replaces the %).
  Amounts are shared over the priced rows by goods value (qty x unit cost); each row's *Unit Cost incl.
  Transport / Other* is what the margin is applied to. Blank on older sheets, so their totals do not change.
  The Summary shows a B. Local goods build-up (goods price, transport, other, cost, margin, selling).
- Sections C to E also get a build-up on the Summary: one line per labour role, site cost type
  (plus contingency) or other-cost description, with the qty x days x rate behind it, then cost,
  margin and selling price. Display only, read from the saved rows; totals do not change.

## Freight

Per shipment: *DHL Table*, *Per kg*, *Fixed*, or blank = default (DHL up to *Use DHL up to (kg)*, then the default
method with the origin's default per-kg rate). A price basis of CFR / CIF / CPT / CIP / DAP / DPU / DDP means the
supplier price already includes freight. Freight is never silently zero: no figure is a blocking check.

*Freight Method for All Suppliers* (Imported Goods tab) fills in for every shipment row left blank. A requested
item can have its own *Freight Method* (row detail, or *Set for Selected Rows*): all its supplier's DHL lines
travel as one DHL parcel, per kg lines pay their weight × rate (blank rate = the shipment's or origin's), a
Fixed item carries its typed amount, and *Included in price* adds none. Order: item, supplier row, sheet, automatic.

*Fill Columns for Selected Rows* under the Shipments grid copies a freight method, freight rate / amount, TBS,
port, Swissport / port handling, local transport or storage figure to the ticked supplier rows (all rows when
none are ticked). Blank boxes leave that column as it is.

The DHL table holds the **DHL Express Worldwide Import** rate card of 22 Oct 2026 (non-documents) including the
official per-kg adders above 70 kg, the 5% account discount and a fuel surcharge % (enter the current one).
The DHL price is shown as a reference for any shipment within the table.

## Checks and blocks

Errors block **Submit** and **Make Quotation**: no price, no freight figure, no exchange rate, exchange rate older
than the limit (default 3 days), override without a reason, unconfirmed alternative forced, selling below cost,
margin below the section minimum. Warnings: freight estimate, missing weight, override not cheapest, offer not in
the requested items. A user with the approver role (default *Sales Manager*) can tick *Override Approved* with a reason.

## Make Quotation

From a submitted sheet: **Create → Quotation**, *Grouped* (one line per selling group) or *Itemised*. Labour, site
and other costs outside a group go as one lump-sum line each, using the items set in Costing Settings.

### Keeping the Quotation in step with the sheet

A submitted sheet is changed by Cancel → Amend → Submit. The Quotation follows it:

- **Draft Quotation**: when the amended sheet is submitted, its lines are rewritten from the sheet (same layout as
  before). Customer, terms and tax template stay; lines typed by hand on the Quotation are replaced. **Update Quotation**
  on the sheet, or **Refresh from Costing Sheet** on the Quotation, does the same at any time.
- **Submitted Quotation**: never changed, since it may already be with the customer. Cancel it, Amend it, then click
  **Update Quotation** on the sheet. The amended Quotation is found through its *Amended From*.
- The sheet's link to its Quotation no longer stops the Quotation from being cancelled (`import_costing/quotation.py`).

## Tests

```bash
# engine only, no site needed
python -m unittest iaes_custom.import_costing.tests.test_engine_fcc
# on a site
bench --site <site> run-tests --module iaes_custom.import_costing.tests.test_engine_fcc
bench --site <site> run-tests --module iaes_custom.import_costing.doctype.costing_sheet.test_costing_sheet
```
