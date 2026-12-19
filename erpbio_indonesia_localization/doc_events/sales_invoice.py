# Sales Invoice — WAPU/Bendahara (government-collected PPN) + government withholding.
#
# On a sale to a government treasurer the PPN is deposited by the government and
# PPh 22 is withheld, so neither is cash we collect from the customer — but the
# sale itself is still the full DPP, and the invoice we hand over still shows the
# PPN. The books therefore read (DPP 100,000,000; PPN 11%; PPh 22 1.5%):
#
#   Sales Invoice   Dr Piutang Usaha            100,000,000
#                       Cr Penjualan               100,000,000
#   Reclassification Dr Piutang PPN Bendahara     11,000,000
#                    Dr PPh 22 Dibayar di Muka     1,500,000
#                       Cr Piutang Usaha            12,500,000
#
# i.e. the receivable is booked at the genuine sale value and the two
# government-handled portions are carved out as their own, auditable entry. The
# invoice's outstanding lands at 87,500,000 because the entry references the
# invoice, so the receipt still closes it.
#
# Mechanics: the charges live in their OWN table (`eil_govt_charges`), not in
# `taxes`. Keeping them out of ERPNext's tax engine is what lets them carry a
# real rate and amount while leaving the invoice totals — and therefore the
# receivable — at the genuine sale value. Output VAT is never credited: the PPN
# is the government's obligation, and it reaches the SPT through the PPN Keluaran
# report (computed from DPP x tarif), not through the ledger.

import json

import frappe
from frappe.utils import cint, flt

from erpbio_indonesia_localization.doc_events.sales_order import BY_HAND, guard_switch

COLLECTED = "eil_collected_rows"
PPN_TREATMENT = "PPN Dipungut Pemungut"


def _charges(doc):
	return doc.get("eil_govt_charges") or []


def apply_treatment_rules(row):
	"""Whether a charge is settled by the receipt follows from WHAT it is, so
	derive it rather than leaving it as a checkbox someone must remember.

	The PPN the buyer collects arrives as part of the cash and clears the PPN
	receivable. A withholding does the opposite: the buyer keeps it, hands over a
	bukti potong, and we carry a prepaid-tax asset until it is credited on the SPT
	— clearing it at payment would silently destroy that asset and leave the
	receipt short by exactly the withheld amount."""
	row.clear_on_payment = 1 if row.get("treatment") == PPN_TREATMENT else 0
	return row


def before_validate(doc, method=None):
	"""Populate the charges from a template the first time, so the accountant has
	rows to adjust rather than a blank table."""
	if doc.get("is_return"):
		return
	_carry_replaced_faktur(doc)
	guard_switch(doc)
	_derive_pemungut(doc)
	_default_pemungut_kode(doc)
	if not doc.get("eil_is_pemungut"):
		if not doc.is_new() and cint(frappe.db.get_value("Sales Invoice", doc.name, "eil_is_pemungut")):
			restore_output_vat(doc)
		if doc.get(COLLECTED):
			doc.set(COLLECTED, None)
		return
	_refuse_inclusive_vat(doc)
	inside = _document_inside_count(doc)  # read before the strip takes the PPN row away
	ppn = _strip_output_vat(doc)
	repicked = bool(_charges(doc))
	if not repicked:
		for row in govt_rows_for(doc.get("taxes_and_charges"), doc.company, ppn):
			doc.append("eil_govt_charges", row)
	_keep_document_base(doc, inside, repicked)



def _refuse_inclusive_vat(doc):
	"""A tax-inclusive price cannot be sold to a government buyer.

	Two reasons, and either alone is enough.

	Mechanically: the strip below removes the PPN row, and ERPNext then reads the
	rate — which had VAT inside it — as fully net. Measured: a 11,100,000 line
	carrying 1,100,000 of VAT becomes a DPP of 11,100,000 instead of 10,000,000,
	so the bendahara is billed VAT on the VAT and the faktur over-reports.

	In substance: WAPU means the buyer pays the PPN to the state themselves. A
	price with the PPN folded inside it is a price that has already collected the
	tax, which is precisely what a pemungut sale does not do. There is no correct
	way to have both, so this refuses rather than picking a number."""
	inclusive = [
		r for r in (doc.get("taxes") or [])
		if cint(r.included_in_print_rate) and r.account_head in _output_vat_accounts(doc.company)
	]
	if not inclusive:
		return
	frappe.throw(
		frappe._(
			"{0} is marked tax-inclusive, and this is a government (pemungut/WAPU) buyer who "
			"pays the PPN themselves. Use a tax template whose PPN is added on top."
		).format(", ".join(sorted({r.description or r.account_head for r in inclusive}))),
		title=frappe._("Government buyer"),
	)


def govt_rows_for(taxes_and_charges, company, ppn=None):
	"""The government charges to apply, in priority order. `ppn`: the document's own PPN row,
	whose rate the government's PPN takes.

	Another app may keep them (erpbio_general's Taxes & Costs list, by the `eil_govt_rows`
	hook: fn(company, template, ppn) -> rows, or None when it has none for this company).

	The selling template the sales team already picked owns them, so the PPN they
	quoted and the PPN on the faktur are the same number by construction. An
	invoice raised by hand has no template to inherit from, so it falls back to
	the per-company defaults in Indonesia Tax Settings — that path is what lets an
	accountant produce a WAPU invoice with no order behind it."""
	for path in frappe.get_hooks("eil_govt_rows"):
		rows = frappe.get_attr(path)(company, taxes_and_charges, ppn)
		if rows is not None:
			return rows
	if taxes_and_charges:
		rows = frappe.get_all(
			"EIL Govt Tax Charge",
			filters={"parent": taxes_and_charges, "parenttype": "Sales Taxes and Charges Template"},
			fields=[
				"treatment",
				"account",
				"rate",
				"base",
				"show_on_print",
				"clear_on_payment",
				"description",
			],
			order_by="idx asc",
		)
		if rows:
			return rows
	settings = frappe.get_cached_doc("Indonesia Tax Settings")
	return [
		{
			"treatment": d.treatment,
			"account": d.account,
			"rate": d.rate,
			"description": d.description,
			"show_on_print": 1,
		}
		for d in (settings.get("govt_tax_defaults") or [])
		if d.account and (not d.get("company") or d.company == company)
	]


def _output_vat_accounts(company):
	"""Accounts that represent PPN Keluaran, as configured — else detected.

	The explicit list in Indonesia Tax Settings wins. With nothing configured we
	fall back to the shape output VAT actually has in a chart of accounts: type
	"Tax" AND root type "Liability". That distinction is what protects the other
	rows people legitimately put in Taxes and Charges — freight/Ongkos Kirim and
	handling sit on Expense/Income accounts (or carry an "Expenses Included In
	Valuation" type), and PPN Masukan / Piutang PPN Bendaharawan are Tax accounts
	but root type Asset. Only output VAT is Tax + Liability."""
	settings = frappe.get_cached_doc("Indonesia Tax Settings")
	configured = {r.account for r in (settings.get("output_vat_accounts") or []) if r.account}
	if configured:
		return configured
	return set(
		frappe.get_all(
			"Account",
			filters={"company": company, "account_type": "Tax", "root_type": "Liability", "is_group": 0},
			pluck="name",
		)
	)


def _document_inside_count(doc):
	"""How many cost rows the DOCUMENT's own PPN row taxes, or None when it does
	not say (no PPN row, no costs, or a PPN computed on something else).

	Counted over the rows that outlive the strip, so it can be compared with
	_template_inside_count() and used as a position afterwards."""
	rows = doc.get("taxes") or []
	accounts = _output_vat_accounts(doc.company)
	vat = next((r for r in rows if r.account_head in accounts and not is_advance_vat_row(r, accounts)), None)
	if not vat or all(r.account_head in accounts for r in rows):
		return None
	if vat.charge_type == "On Net Total":
		return 0
	if vat.charge_type != "On Previous Row Total":
		return None
	return len([r for i, r in enumerate(rows, start=1) if i <= cint(vat.row_id) and r.account_head not in accounts])


def _keep_document_base(doc, inside, repicked=False):
	"""Carry the document's own PPN base over to the government charge.

	A cost can be dragged above or below the PPN on the document itself, so the
	template no longer says what the PPN was charged on. The strip removes the
	row that does say it; without this, freight moved above the PPN on the order
	fell out of the PPN base and off the faktur.

	When document and template agree the row is left to `Automatic`, except when
	a PPN row was put back on an invoice that already had its charges: that is a
	new choice, so a base kept from the earlier one is cleared."""
	ppn = next((r for r in _charges(doc) if r.get("treatment") == PPN_TREATMENT), None)
	if inside is None or not ppn:
		return
	accounts = _output_vat_accounts(doc.company)
	if inside == _template_inside_count(doc, accounts):
		if repicked:
			ppn.base = "Automatic"
		return
	if inside == 0:
		ppn.base = "Net Total"
	elif inside == len(doc.get("taxes") or []):
		ppn.base = "Net Total + Charges"
	else:
		frappe.throw(
			frappe._(
				"This customer pays the PPN itself (WAPU). Put all costs above the PPN, or all below it, "
				"so the PPN is worked out on the right amount."
			),
			title=frappe._("Government buyer"),
		)


def _strip_output_vat(doc):
	"""Remove output-VAT rows from a government invoice.

	On a WAPU sale the buyer deposits the PPN itself, so charging it in `taxes`
	as well as carrying it in `eil_govt_charges` counts it twice: the invoice
	ends up with an output-VAT liability we do not owe, and the receipt can no
	longer be balanced (the payment hook expects net + PPN, but the bendahara
	only ever pays net). A sales rep picking their usual "PPN 11%" template on
	the order is the normal way this arrives, so fix it here rather than asking
	them to know. Anything that is not output VAT is left exactly as it was.

	Returns the PPN row it took, and keeps it on the document with its place."""
	rows = doc.get("taxes") or []
	accounts = _output_vat_accounts(doc.company)
	removed = [r for r in rows if r.account_head in accounts]
	if not removed:
		return None
	ppn = next((r for r in removed if not is_advance_vat_row(r, accounts)), None)
	if ppn and doc.meta.has_field(COLLECTED):
		at = len([r for r in rows[: rows.index(ppn)] if r.account_head not in accounts])
		doc.set(COLLECTED, json.dumps({"at": at, "row": {f: ppn.get(f) for f in _row_fields(ppn)}}))
	kept = [r for r in rows if r.account_head not in accounts]
	# "On Previous Row Total/Amount" names its base by ROW POSITION, so removing a
	# row from the middle silently repoints every reference below it at the wrong
	# row. Renumber and remap together, or the two disagree.
	new_idx = {r.idx: i for i, r in enumerate(kept, start=1)}
	doc.set("taxes", kept)
	for i, row in enumerate(kept, start=1):
		row.idx = i
		if not row.row_id:
			continue
		target = new_idx.get(cint(row.row_id))
		if not target:
			# It was computed ON the PPN we just removed. There is no honest base
			# left to point at, and guessing one would invent a tax figure.
			frappe.throw(
				frappe._(
					"Row {0} ({1}) is calculated from the PPN row, which is removed on a "
					"government (pemungut/WAPU) invoice. Use a tax template whose charges "
					"do not depend on the PPN for this customer."
				).format(i, row.description or row.account_head),
				title=frappe._("Government buyer"),
			)
		row.row_id = target
	if doc.flags.eil_rows_given:
		return ppn  # the page keeps showing the row, as paid by the buyer
	frappe.msgprint(
		frappe._("Removed {0} from Taxes and Charges: this is a government (pemungut/WAPU) buyer, so the PPN is collected by the buyer and is shown under Government Tax instead.").format(
			", ".join(sorted({r.account_head for r in removed}))
		),
		title=frappe._("Government buyer"),
		indicator="orange",
	)
	return ppn


ROW_FIELDS = ("charge_type", "account_head", "description", "rate", "cost_center", "custom_charge_preset")


def _row_fields(row):
	return [f for f in ROW_FIELDS if row.meta.has_field(f)]


def collected_row(doc):
	"""{"at": how many rows stand above it, "row": the PPN row} that the buyer pays, or None.
	An invoice from before the row was kept: rebuilt from the charge and its base."""
	try:
		kept = json.loads(doc.get(COLLECTED) or "null")
	except ValueError:
		kept = None
	ppn = next((r for r in _charges(doc) if r.get("treatment") == PPN_TREATMENT), None)
	rows = doc.get("taxes") or []
	if not kept:
		accounts = _output_vat_accounts(doc.company)
		like = next(iter(_template_vat_rows(doc, accounts)), None)
		account = like.account_head if like else next(
			(a for a in sorted(accounts) if frappe.get_cached_value("Account", a, "company") == doc.company), None
		)
		if not ppn or not account:
			return None
		base = ppn.get("base") or "Automatic"
		inside = _template_inside_count(doc, accounts)
		if base == "Net Total":
			at = 0
		elif base == "Net Total + Charges" or inside is None:
			at = len(rows)
		else:
			at = min(inside, len(rows))
		kept = {"at": at, "row": {
			"charge_type": "On Previous Row Total" if at else "On Net Total",
			"account_head": account,
			"description": (like.description if like else None) or "PPN {0:g}%".format(flt(ppn.rate)),
			"rate": flt(ppn.rate),
		}}
	elif ppn and flt(ppn.rate):
		kept["row"]["rate"] = flt(ppn.rate)  # the charge is what is booked
	kept["at"] = min(cint(kept.get("at")), len(rows))
	return kept


def _template_vat_rows(doc, accounts):
	if not doc.get("taxes_and_charges") or not accounts:
		return []
	return frappe.get_all(
		"Sales Taxes and Charges",
		filters={
			"parent": doc.taxes_and_charges, "parenttype": "Sales Taxes and Charges Template",
			"account_head": ["in", list(accounts)],
		},
		fields=["account_head", "description", "rate"],
		order_by="idx asc",
	)


def _put_back(doc, kept):
	"""The PPN row in the place it was taken from, the rows below it renumbered."""
	at = kept["at"]
	rows = list(doc.get("taxes") or [])
	for row in rows:
		if cint(row.row_id) > at:
			row.row_id = str(cint(row.row_id) + 1)
	new = doc.append("taxes", kept["row"])
	if new.charge_type == "On Previous Row Total" and at:
		new.row_id = str(at)
	else:
		new.charge_type = "On Net Total"
	doc.set("taxes", [*rows[:at], new, *rows[at:]])
	for i, row in enumerate(doc.taxes, start=1):
		row.idx = i
	return [new.account_head]


def restore_output_vat(doc):
	"""Put the output-VAT rows back when an invoice stops being a government sale.

	The strip is not symmetric on its own: a doctor from a government hospital
	buying in a personal capacity sits under a Government-group customer, so the
	invoice is flagged and its PPN removed — but that purchase is an ordinary
	sale and must carry PPN. Turning the government treatment off has to restore
	what the strip took, or the invoice quietly goes out with no tax at all.

	Only ever called on the deliberate WAPU-off transition, never from validate:
	an ordinary invoice whose PPN row was removed on purpose must stay that way."""
	accounts = _output_vat_accounts(doc.company)
	present = {t.account_head for t in (doc.get("taxes") or [])}
	if doc.docstatus != 0 or present & accounts or doc.flags.eil_rows_given:
		return []
	kept = collected_row(doc) if doc.get(COLLECTED) else None
	if kept:
		return _put_back(doc, kept)
	if not doc.get("taxes_and_charges"):
		return []
	from erpnext.controllers.accounts_controller import get_taxes_and_charges

	restored = []
	for row in get_taxes_and_charges("Sales Taxes and Charges Template", doc.taxes_and_charges):
		head = row.get("account_head")
		if head in accounts and head not in present:
			doc.append("taxes", row)
			restored.append(head)
	return restored


def _billed_base(doc):
	"""Everything the buyer is billed, excluding output VAT.

	Output VAT has already been stripped by this point, so the grand total is
	exactly that value. `eil_govt_charges` never touch the totals, so this cannot
	feed on itself."""
	return flt(doc.base_grand_total) or flt(doc.base_net_total)


def _vat_base(doc):
	"""The base the stripped output-VAT row would itself have used, or None.

	Whether a charge in Taxes and Charges is inside the DPP is not something we
	get to decide: freight is usually billed outside the PPN, sometimes inside,
	and the selling template the sales team picked already says which — a PPN row
	computed `On Net Total` taxes the items alone, one computed `On Previous Row
	Total` taxes the charges beneath it too. Reading that back gives the invariant
	worth having: the same sale is taxed on the same base whether the buyer is a
	government treasurer or not.

	The row itself is gone by the time this runs, so the answer comes from the
	template. `On Previous Row Total` points at a row that by definition sits
	ABOVE the VAT row and therefore survived the strip, and ERPNext has already
	accumulated exactly the base we want into that row's `base_total`."""
	inside = _template_inside_count(doc, _output_vat_accounts(doc.company))
	if inside is None:
		return None
	if inside <= 0:
		return flt(doc.base_net_total)
	surviving = doc.get("taxes") or []
	if not 1 <= inside <= len(surviving):
		return None
	return flt(surviving[inside - 1].base_total)


def taxable_charge_rows(doc):
	"""The Taxes and Charges rows that sit INSIDE the PPN base.

	They are part of the DPP but are not items, so the faktur needs a line for
	each — Coretax checks DPP = price x qty - discount per line, which no share
	folded into an item's DPP could satisfy. Derived here rather than in the
	export so the figure the invoice charges and the figure the faktur reports
	come from one decision.

	Government and ordinary invoices reach the same answer by different routes:
	the government one has had its PPN row removed, so it asks the charge row
	that replaced it; an ordinary one still has the row and is read directly."""
	rows = doc.get("taxes") or []
	if not rows:
		return []
	accounts = _output_vat_accounts(doc.company)

	if cint(doc.get("eil_is_pemungut")):
		ppn = next((r for r in _charges(doc) if r.get("treatment") == PPN_TREATMENT), None)
		base = (ppn.get("base") if ppn else None) or "Automatic"
		if base == "Net Total":
			return []
		if base == "Net Total + Charges":
			return [r for r in rows if r.account_head not in accounts]
		inside = _template_inside_count(doc, accounts)
	else:
		vat = next((r for r in rows if r.account_head in accounts and not is_advance_vat_row(r, accounts)), None)
		if not vat:
			return []
		if vat.charge_type == "On Net Total":
			inside = 0
		elif vat.charge_type == "On Previous Row Total":
			inside = cint(vat.row_id)
		else:
			inside = None

	charges = [r for r in rows if r.account_head not in accounts]
	if inside is None:
		# Same fallback as dpp_base_for: the whole billed value, so the faktur
		# reports every charge the base was widened by.
		return charges
	if inside <= 0:
		return []
	return [r for r in rows[:inside] if r.account_head not in accounts]


def is_advance_vat_row(row, accounts):
	"""The row that takes PPN already booked on an advance off this invoice: a
	negative Actual amount on an output-VAT account. The termin's payment booked
	that PPN (its faktur uang muka); erpbio_general's advance_output_vat hook
	puts the row first. It is not the invoice's PPN row, and on the faktur
	pelunasan its DPP reads as a discount, not a line."""
	return row.charge_type == "Actual" and flt(row.tax_amount) < 0 and row.account_head in accounts


def _template_inside_count(doc, accounts):
	"""How many leading charge rows the template's PPN row taxes.

	0 = the items alone, n = the first n charge rows as well, None = the template
	does not say (no template, a hand-entered PPN, or a shape whose positions
	cannot be trusted). None is not 0: the callers fall back to the whole billed
	value rather than silently narrowing the base."""
	if not doc.get("taxes_and_charges"):
		return None
	tpl = frappe.get_all(
		"Sales Taxes and Charges",
		filters={"parent": doc.taxes_and_charges, "parenttype": "Sales Taxes and Charges Template"},
		fields=["idx", "charge_type", "row_id", "account_head"],
		order_by="idx asc",
	)
	vat = next((r for r in tpl if r.account_head in accounts), None)
	if not vat:
		return None
	if vat.charge_type == "On Net Total":
		return 0
	if vat.charge_type != "On Previous Row Total":
		return None
	idx = cint(vat.row_id)
	# Positional only holds while nothing below `idx` was stripped out.
	if any(r.account_head in accounts for r in tpl if r.idx <= idx):
		return None
	return idx


def dpp_base_for(doc, row=None):
	"""The base a government charge is computed on, from the charge row itself.

	The row states it because the tax table cannot always be trusted to: the PPN
	row is stripped from a government invoice, and an accountant who edits the
	remaining rows by hand leaves the picked template no longer describing the
	invoice. Stating it on the row that carries the tax removes the inference —
	and because this child table is used on the selling template as well as the
	invoice, the same field authors the default and overrides it per invoice.

	`Automatic` keeps the derivation: PPN follows the template's own PPN row,
	while a withholding takes the full billed amount — PPh 22 is taken on the
	purchase price the treasurer actually pays, which includes the freight and
	handling billed alongside the goods. Rows written before this field existed
	come back empty and are read as Automatic, so nothing changes under them."""
	base = (row.get("base") if row else None) or "Automatic"
	if base == "Net Total":
		return flt(doc.base_net_total)
	if base == "Net Total + Charges":
		return _billed_base(doc)
	if (row.get("treatment") if row else None) == PPN_TREATMENT:
		derived = _vat_base(doc)
		if derived is not None:
			return derived
	return _billed_base(doc)


def _derive_pemungut(doc):
	"""Set the flag from the buyer only when there is no decision on record yet.

	An invoice raised directly (no order to inherit it from) still needs the fact,
	but an accountant who deliberately UNticks WAPU must have that stick: the
	stored field can't tell an unticked box from an untouched one, so re-deriving
	on every save would flip it back on — and rebuild the charges with it."""
	from erpbio_indonesia_localization.doc_events.sales_order import is_pemungut_customer, order_answer

	if not doc.get("customer"):
		return
	if doc.is_new():
		if cint(doc.get(BY_HAND)):
			return
		order = order_answer(doc)
		if order:
			doc.eil_is_pemungut = order[0]
			doc.set(BY_HAND, order[1])
			return
		if not doc.get("eil_is_pemungut") and is_pemungut_customer(doc.customer):
			doc.eil_is_pemungut = 1
		return
	# Existing invoice: the flag describes the previous buyer only if the customer
	# changed — otherwise leave whatever is there alone.
	if frappe.db.get_value("Sales Invoice", doc.name, "customer") == doc.customer:
		return
	doc.eil_is_pemungut = 1 if is_pemungut_customer(doc.customer) else 0
	doc.set(BY_HAND, 0)


def _carry_replaced_faktur(doc):
	"""An amendment of an invoice whose faktur Coretax approved is its Faktur
	Pengganti: flag it and carry the approved number it replaces. The faktur
	fields are no_copy, so the amendment used to start blank and export as a
	second Normal faktur for the same sale (T-004)."""
	if not doc.is_new() or not doc.get("amended_from") or doc.get("eil_replaces_faktur_number"):
		return
	if not frappe.get_meta("Sales Invoice").has_field("eil_replaces_faktur_number"):
		return
	original = frappe.db.get_value("Sales Invoice", doc.amended_from, ["eil_faktur_status", "eil_faktur_number"], as_dict=True)
	if original and original.eil_faktur_status == "Approved" and original.eil_faktur_number:
		doc.eil_pengganti = 1
		doc.eil_replaces_faktur_number = original.eil_faktur_number


def pemungut_transaction_code():
	"""The faktur code a sale to a pemungut is filed under, from Indonesia Tax
	Settings -- 02 (instansi pemerintah) unless the site says otherwise."""
	return frappe.get_cached_doc("Indonesia Tax Settings").get("pemungut_transaction_code") or "02"


def _default_pemungut_kode(doc):
	"""A sale to a pemungut is filed under its own transaction code, set when
	the flag is. Left blank it exported as the default 01, declaring the PPN the
	bendahara deposits as PPN we collected (T-002). Only a blank is filled: a
	code the accountant chose -- 03 for a BUMN -- stays. When the flag comes off
	a stored invoice (accounting switched it off, or its customer changed), the
	code goes with it; when it comes on, an ordinary code gives way."""
	from erpbio_indonesia_localization.doc_events.sales_order import collector_code

	was = None if doc.is_new() else cint(frappe.db.get_value("Sales Invoice", doc.name, "eil_is_pemungut"))
	code = doc.get("eil_kode_transaksi")
	collectors = {"02", "03", pemungut_transaction_code()}
	if doc.get("eil_is_pemungut"):
		if not code or (was == 0 and code not in collectors):
			doc.eil_kode_transaksi = collector_code(doc.customer)
	elif was and code in collectors:
		doc.eil_kode_transaksi = None


def validate(doc, method=None):
	"""Runs after the totals are computed, so the DPP base is final.

	A row with a rate is computed from the DPP; a row with no rate keeps whatever
	amount was entered, which is how a one-off figure is overridden."""
	if doc.get("is_return"):
		return
	if not doc.get("eil_is_pemungut"):
		doc.set("eil_govt_charges", [])
		return
	for row in _charges(doc):
		apply_treatment_rules(row)
		if not flt(row.rate):
			# a hand-entered figure from the bukti potong — leave it alone
			if flt(row.amount) > _billed_base(doc):
				frappe.throw(frappe._("{0} cannot be more than the invoice.").format(row.description or row.treatment))
			continue
		base = dpp_base_for(doc, row)
		row.amount = flt(base * flt(row.rate) / 100.0, doc.precision("base_net_total"))
		if not cint(row.clear_on_payment):
			# A withholding may already have been taken when an advance was paid:
			# the bendahara withholds when the money moves, which can be before
			# this invoice exists. Book only what is left, or it is counted twice.
			already = withheld_on_advances(doc, row.account)
			if already:
				row.amount = max(0.0, flt(row.amount) - already)


def withheld_on_advances(doc, account):
	"""How much of `account` the advances allocated to this invoice already took.

	Matched on the ACCOUNT rather than on any new configuration: a deduction that
	posted where this charge would post is the same tax by definition. Whether the
	bendahara withholds at the advance or leaves it to the invoice is their choice,
	so this has to be detected, never assumed.

	Other apps settle advances outside the Advances table — a Partial Invoice's
	termin journal is paid on its own and taken off the invoice by a journal of
	its own — and say what those payments withheld through the
	`eil_withheld_on_advances` hook: fn(doc, account) -> amount."""
	if not account:
		return 0.0
	extra = sum(flt(frappe.get_attr(fn)(doc, account)) for fn in frappe.get_hooks("eil_withheld_on_advances"))
	names = [
		a.reference_name
		for a in (doc.get("advances") or [])
		if a.get("reference_type") == "Payment Entry" and a.get("reference_name")
	]
	if not names:
		return extra
	return extra + sum(
		flt(r.amount)
		for r in frappe.get_all(
			"Payment Entry Deduction",
			filters={"parent": ["in", names], "account": account},
			fields=["amount"],
		)
		if flt(r.amount) > 0
	)


def on_submit(doc, method=None):
	je = _build_reclassification(doc)
	if je:
		doc.db_set("eil_wapu_journal_entry", je, update_modified=False)
		try:
			_expect_bukti_potong(doc)
		except Exception:
			frappe.log_error(title="Bukti Potong auto-create failed", message=frappe.get_traceback())


def on_cancel(doc, method=None):
	"""The reclassification only exists to qualify this invoice — it goes with it."""
	_forget_bukti_potong(doc)
	name = doc.get("eil_wapu_journal_entry")
	if not name or not frappe.db.exists("Journal Entry", name):
		return
	if frappe.db.get_value("Journal Entry", name, "docstatus") == 1:
		frappe.get_doc("Journal Entry", name).cancel()


BP_TAX_TYPES = ("PPh 22", "PPh 23", "PPh 4(2)")


def _expect_bukti_potong(doc):
	"""The PPh a government buyer withholds on this sale is a certificate we
	are owed: one Expected Bukti Potong per withholding row the reclassification
	posted, linked to the invoice. Until now only a Payment Entry deduction made
	one, and a WAPU sale books its PPh 22 here, on the invoice (T-009). What an
	advance already withheld has its own certificate from that payment, and the
	row's amount is already net of it (see validate)."""
	from erpbio_indonesia_localization.doc_events.payment_entry import _withholding_map

	mapping = _withholding_map("Received")
	for row in _charges(doc):
		if cint(row.clear_on_payment) or not row.account or flt(row.amount) <= 0:
			continue
		rule = mapping.get(row.account) or {}
		tax_type = rule.get("tax_type") or next(
			(t for t in BP_TAX_TYPES if t.lower() in (row.description or "").lower()), "PPh 22"
		)
		if frappe.db.exists(
			"Bukti Potong",
			{"sales_invoice": doc.name, "payment_entry": ["is", "not set"], "tax_type": tax_type, "auto_created": 1},
		):
			continue  # amended and resubmitted -- don't double up
		rate = flt(row.rate) or flt(rule.get("rate"))
		bp = frappe.new_doc("Bukti Potong")
		bp.update({
			"company": doc.company,
			"direction": "Received",
			"customer": doc.customer,
			"sales_invoice": doc.name,
			"tax_type": tax_type,
			"tax_object_code": rule.get("tax_object_code"),
			"withholding_date": doc.posting_date,
			"rate": rate,
			"tax_amount": flt(row.amount),
			"gross_amount": flt(row.amount * 100.0 / rate, 2) if rate else flt(dpp_base_for(doc, row)),
			"auto_created": 1,
			"notes": frappe._("Auto-created from Sales Invoice {0}: {1} withheld by the government buyer.").format(
				doc.name, row.description or row.account
			),
		})
		bp.flags.ignore_permissions = True
		bp.insert()


def _forget_bukti_potong(doc):
	"""Unnumbered certificates this invoice expected go with it; a numbered one
	stays -- the paper exists regardless of the invoice."""
	try:
		for name in frappe.get_all(
			"Bukti Potong",
			filters={
				"sales_invoice": doc.name, "payment_entry": ["is", "not set"], "auto_created": 1,
				"status": ["in", ["Expected", "To Report"]],
			},
			pluck="name",
		):
			frappe.delete_doc("Bukti Potong", name, force=1, ignore_permissions=True)
	except Exception:
		frappe.log_error(title="Bukti Potong auto-cleanup failed", message=frappe.get_traceback())


def _postable_rows(doc):
	"""[(row, amount)] to post, capped at what is still in the receivable.

	The entry carves the government-handled portions OUT of the receivable, so it
	can only ever move what the receivable still holds. An advance may already
	have settled most (or all) of the invoice, and then there is nothing left to
	carve — nor anything to carve it FOR: the cash is in, so no PPN claim is
	pending. Without the cap the entry simply fails, because it references the
	invoice and ERPNext refuses a reference larger than the outstanding amount.

	The withholding is taken first. It is genuinely uncollectible — the buyer
	keeps it — whereas the PPN receivable is a presentation of money still to
	arrive, so it is the part that should give way when room runs out."""
	if doc.get("is_return"):
		return []
	rows = [r for r in _charges(doc) if flt(r.amount)]
	if not rows:
		return []

	room = flt(frappe.db.get_value("Sales Invoice", doc.name, "outstanding_amount"))
	out = []
	for r in sorted(rows, key=lambda r: cint(r.clear_on_payment)):
		if room <= 0:
			break
		amount = min(flt(r.amount), room)
		if amount <= 0:
			continue
		out.append((r, flt(amount, doc.precision("base_net_total"))))
		room -= amount
	return out


def govt_notes(doc):
	"""Plain-language reasons the posted figures differ from the nominal rates.

	Both adjustments below are silent arithmetic otherwise: an accountant looking
	at a 0 where they expected 1,500,000 should be told why without having to
	reconstruct it from the advance."""
	notes = []
	fmt = frappe.format_value
	currency = {"fieldtype": "Currency", "options": "currency"}

	for row in _charges(doc):
		if cint(row.clear_on_payment) or not flt(row.rate):
			continue
		already = withheld_on_advances(doc, row.account)
		if already:
			notes.append(
				frappe._("{0}: {1} was already withheld on the advance, so this invoice books {2}.").format(
					row.description or row.treatment,
					fmt(already, currency),
					fmt(flt(row.amount), currency),
				)
			)

	# Only meaningful once posted. A FULLY capped invoice has no entry at all, so
	# an empty `posted` is the interesting case, not a reason to skip.
	if doc.docstatus == 1:
		posted = {}
		je = doc.get("eil_wapu_journal_entry")
		if je and frappe.db.get_value("Journal Entry", je, "docstatus") == 1:
			posted = {
				r.account: flt(r.debit_in_account_currency)
				for r in frappe.get_all(
					"Journal Entry Account",
					filters={"parent": je},
					fields=["account", "debit_in_account_currency"],
				)
			}
		for row in _charges(doc):
			if not cint(row.clear_on_payment):
				continue
			booked = posted.get(row.account, 0.0)
			if booked < flt(row.amount) - 0.5:
				notes.append(
					frappe._(
						"{0}: {1} of {2} carried to the receivable — an advance had already settled the rest of this invoice."
					).format(
						row.description or row.treatment,
						fmt(booked, currency),
						fmt(flt(row.amount), currency),
					)
				)
	return notes


def _build_reclassification(doc):
	rows = _postable_rows(doc)
	if not rows:
		return None

	total = flt(sum(amount for _r, amount in rows), doc.precision("base_net_total"))
	if not total:
		return None

	je = frappe.new_doc("Journal Entry")
	je.company = doc.company
	je.posting_date = doc.posting_date
	je.voucher_type = "Journal Entry"
	je.user_remark = frappe._("Government-collected tax on {0}").format(doc.name)
	for r, amount in rows:
		je.append(
			"accounts",
			{
				"account": r.account,
				"debit_in_account_currency": amount,
				"cost_center": r.get("cost_center") or doc.get("cost_center"),
			},
		)
	je.append(
		"accounts",
		{
			"account": doc.debit_to,
			"credit_in_account_currency": total,
			"party_type": "Customer",
			"party": doc.customer,
			# referencing the invoice is what drops its outstanding to the
			# amount the customer will actually pay
			"reference_type": "Sales Invoice",
			"reference_name": doc.name,
			"cost_center": doc.get("cost_center"),
		},
	)
	je.flags.ignore_permissions = True
	je.insert()
	je.submit()
	return je.name
