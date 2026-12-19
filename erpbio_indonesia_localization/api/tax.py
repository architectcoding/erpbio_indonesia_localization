# Whitelisted API for the /erpbio-tax SPA. Thin wrappers over the Coretax
# doctypes so the frontend never needs the generic frappe.client surface.
# Permission model: everything here requires rights on the underlying doctype
# (Accounts Manager per the doctype permissions).

import re

import frappe

from erpbio_indonesia_localization.api.list_utils import (
	capped_total,
	list_meta,
	resolve_order_by,
	to_getlist_filters,
)
from frappe import _, _lt
from frappe.utils import cint, flt


def _check(doctype, ptype="read", name=None):
	"""Doctype-level by default; pass `name` wherever one document is read or
	written, so user permissions and owner-only rules apply to it and not just
	to the doctype as a whole."""
	if not frappe.has_permission(doctype, ptype, doc=name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


TAX_USER_ROLE = "Tax User"


def _can_write_tax_identity(doctype, name=None):
	"""A party's tax identity is kept by whoever may edit the party -- and by a
	Tax User, who reads parties and edits only these fields, only through the
	save endpoints below (T-012)."""
	if frappe.has_permission(doctype, "write", doc=name):
		return True
	return TAX_USER_ROLE in frappe.get_roles() and frappe.has_permission(doctype, "read", doc=name)


def _check_tax_identity_write(doctype, name):
	if not _can_write_tax_identity(doctype, name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


EXPORT_FILTER_FIELDS = {"name", "company", "status"}
EXPORT_ORDER_FIELDS = {"name", "company", "from_date", "to_date", "status", "generated_on", "creation"}
IMPORT_FILTER_FIELDS = {"name", "status"}
IMPORT_ORDER_FIELDS = {"name", "status", "creation"}


@frappe.whitelist()
def get_context():
	"""Everything the shell needs on load."""
	_check("Coretax Faktur Export")
	company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)
	return {
		"companies": frappe.get_all("Company", pluck="name", order_by="name"),
		"transaction_codes": frappe.get_all(
			"Coretax Transaction Code", fields=["name", "description"], order_by="name"
		),
		"can_write": frappe.has_permission("Coretax Faktur Export", "write"),
		# So amounts render the way Desk renders them (Indonesian 1.234.567,89
		# rather than the JS default). Read from core settings — nothing here
		# depends on erpbio_general.
		"number_format": frappe.db.get_single_value("System Settings", "number_format") or "#.###,##",
		"float_precision": frappe.db.get_single_value("System Settings", "float_precision") or 2,
		"currency": (frappe.get_cached_value("Company", company, "default_currency") if company else "IDR"),
		# For the sidebar account menu (avatar + name). Rides this existing call
		# rather than adding a round-trip at boot.
		"user": frappe.db.get_value(
			"User", frappe.session.user, ["name", "full_name", "user_image"], as_dict=True
		),
	}


def _page(rows, page_length, total, **extra):
	"""One page for the shared ListView from a query that fetched page_length + 1
	rows: the extra row, not the capped total, says whether there is a next page
	(the total stops counting at 1001, and paging must not stop with it)."""
	page_length = int(page_length)
	return {
		"items": rows[:page_length],
		"total": total,
		"has_next": len(rows) > page_length,
		"meta": extra,
		**list_meta(),
	}


# ------------------------------------------------------------------- exports
@frappe.whitelist()
def list_exports(txt=None, filters=None, order_by=None, start=0, page_length=20):
	"""Exports for the shared ListView: panel/quick filters, sortable headers and
	a capped total so the footer can show "N of M"."""
	_check("Coretax Faktur Export")
	flt_list = to_getlist_filters(filters, EXPORT_FILTER_FIELDS)
	or_filters = {"name": ["like", f"%{txt}%"]} if txt else None
	rows = frappe.get_list(
		"Coretax Faktur Export",
		filters=flt_list,
		or_filters=or_filters,
		fields=["name", "company", "from_date", "to_date", "status", "export_file", "generated_on"],
		order_by=resolve_order_by(order_by, EXPORT_ORDER_FIELDS, "creation desc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	total = capped_total("Coretax Faktur Export", filters=flt_list, or_filters=or_filters)
	return _page(rows, page_length, total)


@frappe.whitelist()
def get_export(name):
	_check("Coretax Faktur Export", name=name)
	doc = frappe.get_doc("Coretax Faktur Export", name)
	# The stored grand_total is the invoice's OWN currency total (si.grand_total,
	# not base), so the frontend needs each row's currency or a foreign-currency
	# invoice gets labelled with the company's — a USD 1,200 reading "IDR 1.200".
	# Derived here rather than stored: it's the invoice's own field, always current.
	names = [r.sales_invoice for r in doc.invoices if r.sales_invoice]
	currencies = (
		dict(
			frappe.get_all(
				"Sales Invoice", filters={"name": ["in", names]}, fields=["name", "currency"], as_list=True
			)
		)
		if names
		else {}
	)
	return {
		"doc": {
			"name": doc.name,
			"company": doc.company,
			"npwp_penjual": doc.npwp_penjual,
			"from_date": doc.from_date,
			"to_date": doc.to_date,
			"status": doc.status,
			"export_file": doc.export_file,
			"generated_on": doc.generated_on,
		},
		"invoices": [
			{
				# a source document's row (a DP invoice's faktur uang muka) names its doctype
				"sales_invoice": r.sales_invoice or r.reference_name,
				"doctype": r.reference_doctype if r.reference_name and not r.sales_invoice else "Sales Invoice",
				"customer": r.customer,
				"posting_date": r.posting_date,
				"grand_total": flt(r.grand_total),
				"currency": currencies.get(r.sales_invoice)
				or (r.reference_name and frappe.db.get_value(r.reference_doctype, r.reference_name, "currency")),
				"kode_transaksi": r.kode_transaksi,
				"ok": r.ok,
				"message": r.message,
			}
			for r in doc.invoices
		],
	}


@frappe.whitelist(methods=["POST"])
def create_export(company, from_date, to_date):
	_check("Coretax Faktur Export", "create")
	doc = frappe.new_doc("Coretax Faktur Export")
	doc.company = company
	doc.from_date = from_date
	doc.to_date = to_date
	doc.insert()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def fetch_export_invoices(name):
	_check("Coretax Faktur Export", "write", name)
	return frappe.get_doc("Coretax Faktur Export", name).fetch_invoices()


@frappe.whitelist(methods=["POST"])
def generate_export(name):
	_check("Coretax Faktur Export", "write", name)
	return frappe.get_doc("Coretax Faktur Export", name).generate()


@frappe.whitelist(methods=["POST"])
def release_export(name):
	"""Coretax rejected the file: put its still-Exported invoices back so they
	can be corrected and exported again (T-005)."""
	_check("Coretax Faktur Export", "write", name)
	released = frappe.get_doc("Coretax Faktur Export", name).release()
	return {"released": released, "count": len(released)}


@frappe.whitelist()
def fakturs_to_cancel(company=None):
	"""Approved fakturs whose invoice was cancelled here and that nothing
	replaces: each has to be cancelled in Coretax (Pembatalan), or replaced by
	amending the invoice (Faktur Pengganti). Until then DJP holds output VAT for
	a sale the books no longer have (T-004). A faktur leaves the list once an
	import brings its CANCELED status back, or a live invoice replaces it."""
	_check("Coretax Faktur Export")
	filters = {"docstatus": 2, "eil_faktur_status": "Approved", "eil_faktur_number": ["is", "set"]}
	if company:
		filters["company"] = company
	rows = frappe.get_all(
		"Sales Invoice", filters=filters,
		fields=["name", "company", "customer", "customer_name", "posting_date", "grand_total", "currency", "eil_faktur_number"],
		order_by="posting_date desc",
	)
	if not rows or not frappe.get_meta("Sales Invoice").has_field("eil_replaces_faktur_number"):
		return rows
	replaced = dict(frappe.get_all(
		"Sales Invoice",
		filters={"docstatus": ["<", 2], "eil_replaces_faktur_number": ["in", [r.eil_faktur_number for r in rows]]},
		fields=["eil_replaces_faktur_number", "name"], as_list=True,
	))
	amended = dict(frappe.get_all(
		"Sales Invoice", filters={"amended_from": ["in", [r.name for r in rows]], "docstatus": ["<", 2]},
		fields=["amended_from", "name"], as_list=True,
	))
	out = []
	for r in rows:
		if r.eil_faktur_number in replaced:
			continue
		r["amended_to"] = amended.get(r.name)  # a draft amendment will replace it once exported
		out.append(r)
	return out


@frappe.whitelist(methods=["POST"])
def generate_export_xml(name):
	_check("Coretax Faktur Export", "write", name)
	return frappe.get_doc("Coretax Faktur Export", name).generate_xml()


# ------------------------------------------------------------------- reports
@frappe.whitelist()
def ppn_keluaran(company, from_date, to_date):
	_check("Sales Invoice")
	from erpbio_indonesia_localization.erpbio_indonesia_localization.report.ppn_keluaran.ppn_keluaran import (
		get_columns,
		get_data,
	)

	filters = frappe._dict({"company": company, "from_date": from_date, "to_date": to_date})
	return {"columns": get_columns(), "data": get_data(filters)}


@frappe.whitelist()
def ppn_masukan(company, from_date, to_date):
	_check("Purchase Invoice")
	from erpbio_indonesia_localization.erpbio_indonesia_localization.report.ppn_masukan.ppn_masukan import (
		get_columns,
		get_data,
	)

	filters = frappe._dict({"company": company, "from_date": from_date, "to_date": to_date})
	return {"columns": get_columns(), "data": get_data(filters)}


# SPT Masa PPN groups the month's fakturs by who settles the PPN. Only what we
# collected ourselves is payable; what a pemungut collects (02/03), what is not
# collected (07) and what is exempt (08) is reported but never owed (T-007).
SPT_LINES = (
	("self", _lt("PPN dipungut sendiri"), ("01", "04", "05", "06", "09", "10"), True),
	("pemungut", _lt("PPN dipungut oleh Pemungut"), ("02", "03"), False),
	("not_collected", _lt("PPN tidak dipungut"), ("07",), False),
	("exempt", _lt("Dibebaskan dari PPN"), ("08",), False),
)


def _spt_line(row, pemungut_invoices):
	"""Which SPT line a PPN Keluaran row belongs to. An invoice flagged as a
	pemungut sale counts as one whatever its code says: invoices raised before
	the code was derived from the flag carry the default 01 (T-002)."""
	if row.get("sales_invoice") in pemungut_invoices:
		return "pemungut"
	code = str(row.get("kode_transaksi") or "").strip()[:2]
	return next((key for key, _label, codes, _payable in SPT_LINES if code in codes), "unclassified")


@frappe.whitelist()
def spt_masa(company, from_date, to_date):
	"""The month's PPN position: PPN we collected ourselves − creditable Masukan
	= kurang (pay) / lebih (carry forward) bayar. The other lines are what the
	SPT reports without owing it."""
	_check("Sales Invoice")
	_check("Purchase Invoice")
	keluaran = ppn_keluaran(company, from_date, to_date)["data"]
	masukan = ppn_masukan(company, from_date, to_date)["data"]
	names = [r.get("sales_invoice") for r in keluaran if r.get("sales_invoice")]
	pemungut_invoices = set(
		frappe.get_all("Sales Invoice", filters={"name": ["in", names], "eil_is_pemungut": 1}, pluck="name")
	) if names else set()

	# str(): `_()` hands a lazy label back unchanged, and the JSON response
	# cannot serialize one -- the page got a 500 instead of the SPT
	lines = {
		key: {"key": key, "label": str(label), "codes": list(codes), "payable": payable, "count": 0, "dpp": 0.0, "ppn": 0.0}
		for key, label, codes, payable in SPT_LINES
	}
	# a code outside the table is still PPN on a faktur: counted as payable and
	# shown on its own line, so it is looked at rather than quietly dropped
	lines["unclassified"] = {"key": "unclassified", "label": _("Other / unknown code"), "codes": [], "payable": True, "count": 0, "dpp": 0.0, "ppn": 0.0}
	for r in keluaran:
		line = lines[_spt_line(r, pemungut_invoices)]
		line["count"] += 1
		line["dpp"] += flt(r.get("dpp"))
		line["ppn"] += flt(r.get("ppn"))

	payable = sum(line["ppn"] for line in lines.values() if line["payable"])
	total_masukan = sum(flt(r["ppn"]) for r in masukan if r.get("creditable"))
	return {
		"keluaran": flt(payable, 2),
		"keluaran_count": sum(line["count"] for line in lines.values() if line["payable"]),
		"keluaran_lines": [line for line in lines.values() if line["count"] or line["key"] != "unclassified"],
		"masukan": total_masukan,
		"masukan_count": len(masukan),
		"net": flt(payable - total_masukan, 2),
		# The month's invoices still to export. From the rows already loaded, so
		# the ERPbio Home tax card needs no second pass over every invoice.
		"not_exported": not_exported_count(keluaran),
	}


def not_exported_count(keluaran_rows):
	"""Sales Invoices on a PPN Keluaran register that carry no faktur number yet."""
	return sum(
		1 for r in keluaran_rows if r.get("voucher_type") == "Sales Invoice" and not r.get("faktur_number")
	)


# -------------------------------------------------------------- bukti potong
@frappe.whitelist()
def list_bukti_potong(direction=None, start=0, page_length=50):
	_check("Bukti Potong")
	filters = {"direction": direction} if direction else {}
	return frappe.get_list(
		"Bukti Potong",
		filters=filters,
		fields=[
			"name",
			"direction",
			"customer",
			"supplier",
			"tax_type",
			"tax_object_code",
			"sales_invoice",
			"payment_entry",
			"withholding_date",
			"gross_amount",
			"rate",
			"tax_amount",
			"bp_number",
			"bp_date",
			"bp_file",
			"status",
		],
		order_by="creation desc",
		start=int(start),
		page_length=int(page_length),
	)


# The Bukti Potong list for the shared ListView. `direction` is a fixed argument
# (the page's Received / Issued switch), not a user filter.
BP_FILTER_FIELDS = {
	"name", "company", "customer", "supplier", "tax_type", "tax_object_code", "status",
	"withholding_date", "bp_number", "bp_date", "sales_invoice", "payment_entry",
}
BP_ORDER_FIELDS = {
	"name", "customer", "supplier", "tax_type", "tax_object_code", "withholding_date",
	"gross_amount", "tax_amount", "bp_number", "status", "creation",
}
BP_LIST_FIELDS = [
	"name", "direction", "customer", "supplier", "tax_type", "tax_object_code", "sales_invoice",
	"payment_entry", "withholding_date", "gross_amount", "rate", "tax_amount", "bp_number",
	"bp_date", "bp_file", "status",
]


def _bp_query(direction, txt, filters):
	flt_list = to_getlist_filters(filters, BP_FILTER_FIELDS)
	if direction in ("Received", "Issued"):
		flt_list.append(["direction", "=", direction])
	or_filters = None
	if (txt or "").strip():
		like = f"%{txt.strip()}%"
		or_filters = {"name": ["like", like], "customer": ["like", like], "supplier": ["like", like],
			"bp_number": ["like", like]}
	return flt_list, or_filters


@frappe.whitelist()
def bukti_potong_list(direction=None, txt=None, filters=None, order_by=None, start=0, page_length=20):
	_check("Bukti Potong")
	flt_list, or_filters = _bp_query(direction, txt, filters)
	rows = frappe.get_list(
		"Bukti Potong",
		filters=flt_list,
		or_filters=or_filters,
		fields=BP_LIST_FIELDS,
		order_by=resolve_order_by(order_by, BP_ORDER_FIELDS, "creation desc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	return _page(rows, page_length, capped_total("Bukti Potong", filters=flt_list, or_filters=or_filters))


@frappe.whitelist()
def bukti_potong_summary(direction=None, txt=None, filters=None):
	"""Totals for everything the list's search and filters match, not just the
	page on screen -- plus the withholding-date span, which is the period an
	e-Bupot export of this selection covers."""
	_check("Bukti Potong")
	flt_list, or_filters = _bp_query(direction, txt, filters)
	rows = frappe.get_list(
		"Bukti Potong",
		filters=flt_list,
		or_filters=or_filters,
		fields=["status", "tax_amount", "withholding_date"],
		page_length=0,
	)
	by_status = {}
	for r in rows:
		by_status[r.status] = by_status.get(r.status, 0) + flt(r.tax_amount)
	dates = sorted(str(r.withholding_date) for r in rows if r.withholding_date)
	return {
		"count": len(rows),
		"total": sum(by_status.values()),
		"by_status": by_status,
		"from_date": dates[0] if dates else None,
		"to_date": dates[-1] if dates else None,
	}

@frappe.whitelist(methods=["POST"])
def save_bukti_potong(payload):
	payload = frappe.parse_json(payload)
	name = payload.pop("name", None)
	if name:
		_check("Bukti Potong", "write", name)
		doc = frappe.get_doc("Bukti Potong", name)
	else:
		_check("Bukti Potong", "create")
		doc = frappe.new_doc("Bukti Potong")
		if not payload.get("company"):
			payload["company"] = frappe.defaults.get_user_default("Company") or frappe.get_all(
				"Company", pluck="name", limit=1
			)[0]
	for field in (
		"company",
		"direction",
		"customer",
		"supplier",
		"tax_type",
		"tax_object_code",
		"sales_invoice",
		"payment_entry",
		"withholding_date",
		"gross_amount",
		"rate",
		"tax_amount",
		"bp_number",
		"bp_date",
		"bp_file",
		"notes",
	):
		if field in payload:
			doc.set(field, payload[field])
	doc.save()
	return {"name": doc.name, "status": doc.status, "tax_amount": flt(doc.tax_amount)}


BP_FIELDS = (
	"company",
	"direction",
	"customer",
	"supplier",
	"tax_type",
	"tax_object_code",
	"sales_invoice",
	"payment_entry",
	"withholding_date",
	"status",
	"gross_amount",
	"rate",
	"tax_amount",
	"bp_number",
	"bp_date",
	"bp_file",
	"notes",
	"auto_created",
)


def _bp_attachments(name):
	"""Every file filed against the certificate — the scan itself plus whatever
	else came with it (a corrected bupot, proof of payment)."""
	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Bukti Potong", "attached_to_name": name},
		fields=["name", "file_name", "file_url", "is_private", "file_size", "creation"],
		order_by="creation asc",
	)


@frappe.whitelist()
def get_bukti_potong(name):
	_check("Bukti Potong", name=name)
	doc = frappe.get_doc("Bukti Potong", name)
	out = {"name": doc.name, "docstatus": doc.docstatus}
	for field in BP_FIELDS:
		value = doc.get(field)
		out[field] = flt(value) if field in ("gross_amount", "rate", "tax_amount") else value
	return {
		"doc": out,
		"attachments": _bp_attachments(name),
		"can_write": frappe.has_permission("Bukti Potong", "write", doc=doc),
	}


@frappe.whitelist(methods=["POST"])
def remove_bukti_potong_attachment(name, file):
	"""Detach a file. Gated on write of the *certificate*, not of File, so the
	frontend never needs the generic delete surface."""
	_check("Bukti Potong", "write", name)
	row = frappe.db.get_value(
		"File",
		{"name": file, "attached_to_doctype": "Bukti Potong", "attached_to_name": name},
		["name", "file_url"],
		as_dict=True,
	)
	if not row:
		frappe.throw(_("That file is not attached to {0}.").format(name))
	# Don't leave bp_file pointing at a file that no longer exists.
	if frappe.db.get_value("Bukti Potong", name, "bp_file") == row.file_url:
		frappe.db.set_value("Bukti Potong", name, "bp_file", None)
	frappe.delete_doc("File", row.name, ignore_permissions=True)
	return {"attachments": _bp_attachments(name), "bp_file": frappe.db.get_value("Bukti Potong", name, "bp_file")}


@frappe.whitelist(methods=["POST"])
def set_bukti_potong_certificate(name, file_url=None):
	"""Promote one of the attached files to *the* certificate (what prints and
	what the list flags)."""
	_check("Bukti Potong", "write", name)
	if file_url and not frappe.db.exists(
		"File", {"file_url": file_url, "attached_to_doctype": "Bukti Potong", "attached_to_name": name}
	):
		frappe.throw(_("That file is not attached to {0}.").format(name))
	frappe.db.set_value("Bukti Potong", name, "bp_file", file_url or None)
	return {"bp_file": file_url or None}


@frappe.whitelist()
def bukti_potong_lookups():
	_check("Bukti Potong")
	return {
		"customers": frappe.get_all("Customer", filters={"disabled": 0}, pluck="name", order_by="name"),
		"suppliers": frappe.get_all("Supplier", filters={"disabled": 0}, pluck="name", order_by="name"),
		# common statutory rates offered as defaults; the user can override
		"default_rates": {"PPh 22": 1.5, "PPh 23": 2.0, "PPh 4(2)": 10.0},
	}


@frappe.whitelist(methods=["POST"])
def export_ebupot(from_date, to_date, company=None):
	"""The period's ISSUED certificates as a working Excel for Coretax's e-Bupot
	(SPT Masa PPh Unifikasi) bulk entry — one row per certificate with the NPWP,
	object code, DPP, rate and PPh. Map it onto DJP's current template; like the
	faktur side, validate the first real filing carefully."""
	_check("Bukti Potong")
	import io

	import openpyxl

	filters = {"direction": "Issued", "withholding_date": ["between", [from_date, to_date]]}
	if company:
		filters["company"] = company
	rows = frappe.get_all(
		"Bukti Potong",
		filters=filters,
		fields=[
			"name",
			"company",
			"supplier",
			"tax_type",
			"tax_object_code",
			"withholding_date",
			"gross_amount",
			"rate",
			"tax_amount",
			"bp_number",
			"payment_entry",
		],
		order_by="withholding_date asc, name asc",
	)
	if not rows:
		frappe.throw(_("No issued Bukti Potong in this period."))

	wb = openpyxl.Workbook()
	ws = wb.active
	ws.title = "eBupot"
	ws.append(
		[
			"NPWP Pemotong",
			"Masa Pajak",
			"NPWP Dipotong",
			"Nama Dipotong",
			"Jenis Pajak",
			"Kode Objek Pajak",
			"DPP",
			"Tarif (%)",
			"PPh Dipotong",
			"Tanggal Pemotongan",
			"Nomor Bukti Potong",
			"Referensi",
		]
	)
	for r in rows:
		npwp_pemotong = re.sub(r"\D", "", frappe.db.get_value("Company", r.company, "tax_id") or "")
		npwp_dipotong = re.sub(r"\D", "", frappe.db.get_value("Supplier", r.supplier, "tax_id") or "")
		masa = r.withholding_date.strftime("%m-%Y") if r.withholding_date else ""
		ws.append(
			[
				npwp_pemotong,
				masa,
				npwp_dipotong,
				r.supplier,
				r.tax_type,
				r.tax_object_code or "",
				flt(r.gross_amount, 2),
				flt(r.rate, 2),
				flt(r.tax_amount, 2),
				r.withholding_date.strftime("%d/%m/%Y") if r.withholding_date else "",
				r.bp_number or "",
				r.payment_entry or r.name,
			]
		)

	buf = io.BytesIO()
	wb.save(buf)
	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"ebupot-{from_date}-to-{to_date}.xlsx",
			"is_private": 1,
			"content": buf.getvalue(),
		}
	).insert(ignore_permissions=True)
	return {"file_url": file_doc.file_url, "rows": len(rows)}


# ------------------------------------------------------------------- imports
@frappe.whitelist()
def list_imports(txt=None, filters=None, order_by=None, start=0, page_length=20):
	"""Imports for the shared ListView — same contract as list_exports."""
	_check("Coretax Faktur Import")
	flt_list = to_getlist_filters(filters, IMPORT_FILTER_FIELDS)
	or_filters = {"name": ["like", f"%{txt}%"]} if txt else None
	rows = frappe.get_list(
		"Coretax Faktur Import",
		filters=flt_list,
		or_filters=or_filters,
		fields=["name", "import_file", "status", "summary", "creation"],
		order_by=resolve_order_by(order_by, IMPORT_ORDER_FIELDS, "creation desc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	total = capped_total("Coretax Faktur Import", filters=flt_list, or_filters=or_filters)
	return _page(rows, page_length, total)


@frappe.whitelist()
def get_import(name):
	_check("Coretax Faktur Import", name=name)
	doc = frappe.get_doc("Coretax Faktur Import", name)
	return {
		"doc": {
			"name": doc.name,
			"import_file": doc.import_file,
			"status": doc.status,
			"summary": doc.summary,
		},
		"rows": [
			{
				"referensi": r.referensi,
				"sales_invoice": r.sales_invoice or r.reference_name,
				"doctype": r.reference_doctype if r.reference_name and not r.sales_invoice else "Sales Invoice",
				"faktur_number": r.faktur_number,
				"faktur_date": r.faktur_date,
				"djp_status": r.djp_status,
				"mapped_status": r.mapped_status,
				"ok": r.ok,
				"message": r.message,
			}
			for r in doc.rows
		],
	}


@frappe.whitelist(methods=["POST"])
def create_import(file_url):
	_check("Coretax Faktur Import", "create")
	doc = frappe.new_doc("Coretax Faktur Import")
	doc.import_file = file_url
	doc.insert()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def preview_import(name):
	_check("Coretax Faktur Import", "write", name)
	return frappe.get_doc("Coretax Faktur Import", name).preview()


@frappe.whitelist(methods=["POST"])
def apply_import(name):
	_check("Coretax Faktur Import", "write", name)
	return frappe.get_doc("Coretax Faktur Import", name).apply()


# ------------------------------------------------------------------ settings
@frappe.whitelist()
def get_settings():
	_check("Indonesia Tax Settings")
	s = frappe.get_single("Indonesia Tax Settings")
	return {
		"default_transaction_code": s.default_transaction_code,
		"default_buyer_country": s.default_buyer_country,
		"tarif_ppn": flt(s.tarif_ppn),
		"use_dpp_nilai_lain": s.use_dpp_nilai_lain,
		"dpp_numerator": s.dpp_numerator,
		"dpp_denominator": s.dpp_denominator,
		"withholding_accounts": [
			{
				"account": r.account,
				"direction": r.direction or "Received",
				"tax_type": r.tax_type,
				"rate": flt(r.rate),
				"tax_object_code": r.tax_object_code or "",
			}
			for r in (s.withholding_accounts or [])
		],
	}


@frappe.whitelist(methods=["POST"])
def save_settings(payload):
	_check("Indonesia Tax Settings", "write")
	payload = frappe.parse_json(payload)
	s = frappe.get_single("Indonesia Tax Settings")
	for field in (
		"default_transaction_code",
		"default_buyer_country",
		"tarif_ppn",
		"use_dpp_nilai_lain",
		"dpp_numerator",
		"dpp_denominator",
	):
		if field in payload:
			s.set(field, payload[field])
	if "withholding_accounts" in payload:
		s.set("withholding_accounts", [])
		for row in payload["withholding_accounts"]:
			if row.get("account"):
				s.append(
					"withholding_accounts",
					{
						"account": row["account"],
						"direction": row.get("direction") or "Received",
						"tax_type": row.get("tax_type") or "PPh 22",
						"rate": row.get("rate"),
						"tax_object_code": row.get("tax_object_code"),
					},
				)
	s.save()
	return get_settings()


@frappe.whitelist()
def account_options():
	"""Non-group accounts for the withholding-account picker."""
	_check("Indonesia Tax Settings")
	return frappe.get_all(
		"Account",
		filters={"is_group": 0, "disabled": 0},
		pluck="name",
		order_by="name",
		limit_page_length=0,
	)


# --- Government (pemungut/WAPU) charges on a Sales Invoice ---------------------
#
# Exposed for the accounting SPA, which has no other way to show WHY a pemungut
# invoice's outstanding is lower than its grand total. Editing is allowed after
# submit because the withheld PPh 22 is frequently only known exactly once the
# bukti potong arrives — but every write re-posts the reclassification entry, so
# the table and the ledger cannot drift apart.


@frappe.whitelist()
def get_invoice_govt_charges(sales_invoice):
	"""The invoice's government charges plus what the UI needs to decide whether
	they may still be edited."""
	from erpbio_indonesia_localization.doc_events.sales_invoice import (
		PPN_TREATMENT,
		dpp_base_for,
		govt_notes,
	)

	if not sales_invoice or not frappe.db.exists("Sales Invoice", sales_invoice):
		return None
	if not frappe.has_permission("Sales Invoice", "read", sales_invoice):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)

	doc = frappe.get_doc("Sales Invoice", sales_invoice)
	blocker = _edit_blocker(doc)
	# Returned even when the invoice isn't flagged, so an accountant can add
	# government tax to an invoice raised by hand — the buyer being a bendahara
	# isn't always known when the customer record was set up.
	return {
		"sales_invoice": doc.name,
		"currency": doc.currency,
		"is_pemungut": cint(doc.get("eil_is_pemungut")),
		"treatments": _govt_treatments(),
		"defaults": govt_tax_defaults(doc.company),
		"journal_entry": doc.get("eil_wapu_journal_entry"),
		"docstatus": doc.docstatus,
		"net_total": flt(doc.base_net_total),
		"grand_total": flt(doc.base_grand_total),
		# The two bases a rate can apply to, so the panel previews the figure the
		# server will actually save. See dpp_base_for().
		"vat_base": flt(dpp_base_for(doc, {"treatment": PPN_TREATMENT})),
		"billed_base": flt(dpp_base_for(doc, {"base": "Net Total + Charges"})),
		"bases": _govt_bases(),
		"outstanding": flt(doc.outstanding_amount),
		"can_edit": not blocker and frappe.has_permission("Sales Invoice", "write", sales_invoice),
		"blocked_reason": blocker,
		"notes": govt_notes(doc),
		"charges": [
			{
				"name": r.name,
				"treatment": r.treatment,
				"account": r.account,
				"rate": flt(r.rate),
				"amount": flt(r.amount),
				"base": r.base or "Automatic",
				"show_on_print": cint(r.show_on_print),
				"clear_on_payment": cint(r.clear_on_payment),
				"description": r.description,
				"charge_preset": r.get("charge_preset"),
			}
			for r in doc.get("eil_govt_charges") or []
		],
	}


def _govt_bases():
	f = frappe.get_meta("EIL Govt Tax Charge").get_field("base")
	return [o for o in (f.options or "").split("\n") if o]


def _govt_treatments():
	"""The accounting behaviours, read off the field rather than hardcoded here."""
	f = frappe.get_meta("EIL Govt Tax Charge").get_field("treatment")
	return [o for o in ((f.options or "").split("\n") if f else []) if o]


@frappe.whitelist()
def govt_tax_defaults(company=None):
	"""Per-company default account/rate per treatment, from Indonesia Tax Settings.
	These only pre-fill a new charge row; the invoice keeps its own copy, so
	changing a default never rewrites tax already booked."""
	rows = frappe.get_all(
		"EIL Govt Tax Default",
		filters={"parenttype": "Indonesia Tax Settings"},
		fields=["company", "treatment", "description", "account", "rate"],
		order_by="idx asc",
	)
	if company:
		rows = [r for r in rows if r.company == company]
	return rows


def _edit_blocker(doc):
	"""Why the charges are frozen, or None when they can still be changed.

	A receipt already cleared the PPN receivable using these figures, so changing
	them afterwards would leave the payment pointing at an amount that no longer
	exists. The payment has to be cancelled first."""
	if doc.docstatus == 2:
		return frappe._("This invoice is cancelled.")
	if doc.docstatus == 1:
		paid = frappe.get_all(
			"Payment Entry Reference",
			filters={"reference_doctype": "Sales Invoice", "reference_name": doc.name, "docstatus": 1},
			limit=1,
		)
		if paid:
			return frappe._(
				"A payment has already been applied to this invoice. Cancel it before changing the government tax."
			)
	return None


@frappe.whitelist(methods=["POST"])
def update_invoice_govt_charges(sales_invoice, charges):
	"""Replace the charges and, on a submitted invoice, re-post the
	reclassification entry so the ledger follows the table."""
	from erpbio_indonesia_localization.doc_events.sales_invoice import _build_reclassification

	if not frappe.has_permission("Sales Invoice", "write", sales_invoice):
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	doc = frappe.get_doc("Sales Invoice", sales_invoice)
	blocker = _edit_blocker(doc)
	if blocker:
		frappe.throw(blocker)

	rows = frappe.parse_json(charges) if isinstance(charges, str) else (charges or [])
	# Adding charges to an invoice raised by hand is how an accountant flags a
	# bendahara sale the customer record didn't know about; clearing them all
	# turns the invoice back into an ordinary one.
	was_pemungut = cint(doc.get("eil_is_pemungut"))
	if doc.docstatus == 1:
		_refuse_booked_ppn(doc, rows)
	doc.eil_is_pemungut = 1 if rows else 0
	from erpbio_indonesia_localization.doc_events.sales_invoice import (
		apply_treatment_rules,
		dpp_base_for,
		restore_output_vat,
	)

	if was_pemungut and not rows:
		# Back to an ordinary sale: give it back the output VAT the government
		# strip removed, or it goes out carrying no tax at all.
		restored = restore_output_vat(doc)
		if restored:
			frappe.msgprint(
				_("Restored {0} to Taxes and Charges: this is no longer a government sale, so the PPN applies normally.").format(
					", ".join(sorted(restored))
				),
				title=_("Ordinary sale"),
				indicator="blue",
			)

	# Saving a SUBMITTED invoice does not re-run the validate hook, so this path
	# has to apply the invoice's own rules itself rather than rely on them.
	doc.set("eil_govt_charges", [])
	for r in rows:
		if not r.get("account"):
			continue
		amount = flt(r.get("amount"))
		rate = flt(r.get("rate"))
		base = dpp_base_for(doc, r)
		# Same rule as the invoice hook: a rate recomputes the amount, a blank rate
		# keeps the figure that was typed (which is how an actual bukti potong is
		# entered when it differs from the standard rate).
		if rate:
			amount = flt(base * rate / 100.0, doc.precision("base_net_total"))
		row = doc.append(
			"eil_govt_charges",
			{
				"treatment": r.get("treatment") or "PPN Dipungut Pemungut",
				"account": r["account"],
				"rate": rate,
				"base": r.get("base") or "Automatic",
				"amount": amount,
				"show_on_print": cint(r.get("show_on_print")),
				"description": r.get("description"),
				"charge_preset": r.get("charge_preset"),
			},
		)
		apply_treatment_rules(row)

	if doc.docstatus == 0:
		doc.save()
	else:
		# allow_on_submit: write the rows, then rebuild the entry they justify.
		doc.flags.ignore_validate_update_after_submit = True
		doc.save(ignore_permissions=True)
		_repost_reclassification(doc)

	return get_invoice_govt_charges(sales_invoice)


def _refuse_booked_ppn(doc, rows):
	"""The invoice itself booked who pays the PPN, or that nobody here does. Changing it
	afterwards left invoice, ledger and faktur saying three things. What the buyer withheld may
	still be corrected: the bukti potong is often only known later."""
	from erpbio_indonesia_localization.doc_events.sales_invoice import PPN_TREATMENT

	def ppn(found):
		return sorted(
			(r.get("account") or "", flt(r.get("rate"), 4), r.get("base") or "Automatic")
			for r in found if (r.get("treatment") or PPN_TREATMENT) == PPN_TREATMENT
		)

	if bool(rows) != bool(doc.get("eil_is_pemungut")) or ppn(rows) != ppn(doc.get("eil_govt_charges") or []):
		frappe.throw(_("Locked because the invoice is booked. To change it, cancel and amend."))


def _repost_reclassification(doc):
	"""Cancel the existing entry and post a fresh one. The cancelled entry is left
	in place: it is the audit trail for what the invoice used to claim."""
	from erpbio_indonesia_localization.doc_events.sales_invoice import _build_reclassification

	old = doc.get("eil_wapu_journal_entry")
	if old and frappe.db.exists("Journal Entry", old):
		# Drop the link before cancelling: while the submitted invoice still points
		# at the entry, Frappe's link check refuses to cancel it (LinkExistsError).
		doc.db_set("eil_wapu_journal_entry", None, update_modified=False)
		if frappe.db.get_value("Journal Entry", old, "docstatus") == 1:
			frappe.get_doc("Journal Entry", old).cancel()
	doc.reload()
	new = _build_reclassification(doc)
	doc.db_set("eil_wapu_journal_entry", new, update_modified=False)
	return new


# ----------------------------------------------------- hover previews + DocActions
#
# Backends for the shared DocPreview directive and DocActions menu. Both are
# parameterised by module on the frontend, so they point here rather than at
# erpbio_general — this app keeps working with that app absent.

# Allowlisted so a link can never be used to read an arbitrary doctype.
_PREVIEW_DOCTYPES = {
	"Sales Invoice",
	"Purchase Invoice",
	"Customer",
	"Supplier",
	"Coretax Faktur Export",
	"Coretax Faktur Import",
	"Bukti Potong",
}


@frappe.whitelist()
def get_doc_preview(doctype, name):
	"""Small hover card for a document link — the tax-relevant fields for each."""
	if doctype not in _PREVIEW_DOCTYPES:
		frappe.throw(_("Preview not available for {0}").format(doctype))
	if not frappe.has_permission(doctype, "read", doc=name):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	meta = frappe.get_meta(doctype)
	title_field = meta.title_field if meta.title_field else None
	base = frappe.db.get_value(doctype, name, ["name"] + ([title_field] if title_field else []), as_dict=True)
	if not base:
		frappe.throw(_("{0} not found").format(doctype), frappe.DoesNotExistError)

	fields = []
	if doctype == "Sales Invoice":
		# The faktur fields are the whole point of a preview here.
		d = frappe.db.get_value(
			doctype, name,
			["status", "grand_total", "currency", "eil_faktur_number", "eil_faktur_status", "eil_kode_transaksi"],
			as_dict=True,
		)
		fields = [
			("Status", d.status),
			("Total", f"{d.currency} {flt(d.grand_total):,.2f}"),
			("Kode", d.eil_kode_transaksi),
			("Faktur", d.eil_faktur_number),
			("e-Faktur", d.eil_faktur_status),
		]
	elif doctype == "Purchase Invoice":
		d = frappe.db.get_value(doctype, name, ["status", "grand_total", "currency", "bill_no"], as_dict=True)
		fields = [("Status", d.status), ("Total", f"{d.currency} {flt(d.grand_total):,.2f}"), ("Supplier Bill", d.bill_no)]
	elif doctype in ("Customer", "Supplier"):
		party_field = "customer_name" if doctype == "Customer" else "supplier_name"
		d = frappe.db.get_value(doctype, name, [party_field, "tax_id"], as_dict=True)
		fields = [("Name", d.get(party_field)), ("NPWP", d.tax_id)]
	elif doctype == "Coretax Faktur Export":
		d = frappe.db.get_value(doctype, name, ["company", "from_date", "to_date", "status"], as_dict=True)
		fields = [("Company", d.company), ("Period", f"{d.from_date} → {d.to_date}"), ("Status", d.status)]
	elif doctype == "Coretax Faktur Import":
		d = frappe.db.get_value(doctype, name, ["status", "summary"], as_dict=True)
		fields = [("Status", d.status), ("Result", d.summary)]
	elif doctype == "Bukti Potong":
		d = frappe.db.get_value(
			doctype, name, ["direction", "tax_type", "tax_amount", "bp_number", "status"], as_dict=True
		)
		fields = [
			("Direction", d.direction),
			("Type", d.tax_type),
			("Withheld", f"{flt(d.tax_amount):,.2f}"),
			("No", d.bp_number),
			("Status", d.status),
		]

	return {
		"doctype": doctype,
		"name": name,
		"title": (base.get(title_field) if title_field else None) or name,
		"image": None,
		"fields": [{"label": label, "value": value} for label, value in fields if value],
	}


# Only the app's own documents are printable/emailable from here.
DOCACTION_DOCTYPES = {"Coretax Faktur Export", "Coretax Faktur Import", "Bukti Potong"}


@frappe.whitelist()
def get_print_formats(doctype):
	"""Enabled print formats for a doctype, the default first, then Standard."""
	if doctype not in DOCACTION_DOCTYPES:
		frappe.throw(_("Unsupported doctype"))
	frappe.has_permission(doctype, "read", throw=True)
	default = (
		frappe.db.get_value(
			"Property Setter", {"doc_type": doctype, "property": "default_print_format"}, "value"
		)
		or frappe.get_meta(doctype).default_print_format
	)
	formats = frappe.get_all(
		"Print Format", filters={"doc_type": doctype, "disabled": 0}, pluck="name", order_by="name asc"
	)
	ordered = ([default] if default and default in formats else []) + [f for f in formats if f != default]
	# Frappe's built-in renderer, so there's always something to print.
	return ordered + ["Standard"]


@frappe.whitelist(methods=["POST"])
def email_document(doctype, name, recipient, subject=None, message=None, print_format=None):
	"""Email the document as a PDF attachment — e.g. sending a counterparty their
	bukti potong."""
	if doctype not in DOCACTION_DOCTYPES:
		frappe.throw(_("Unsupported doctype"))
	frappe.has_permission(doctype, "email", doc=name, throw=True)
	if not (recipient or "").strip():
		frappe.throw(_("Recipient is required"))
	frappe.sendmail(
		recipients=[recipient.strip()],
		subject=subject or f"{doctype} {name}",
		message=message or _("Please find {0} {1} attached.").format(_(doctype), name),
		reference_doctype=doctype,
		reference_name=name,
		attachments=[frappe.attach_print(doctype, name, print_format=print_format or None)],
	)
	return {"sent": True, "to": recipient.strip()}


# ------------------------------------------------------------------ notifications
# The bell reads core's own Notification Log — deliberately NOT erpbio_general's
# equivalent endpoint, which would make this app depend at runtime on that app
# being installed. Scoped to the session user, so no doctype permission applies.
@frappe.whitelist()
def get_notifications(limit=20):
	"""The user's recent Notification Log entries + unread count."""
	rows = frappe.get_all(
		"Notification Log",
		filters={"for_user": frappe.session.user},
		fields=["name", "subject", "type", "document_type", "document_name", "read", "creation", "from_user"],
		order_by="creation desc",
		limit=cint(limit) or 20,
	)
	unread = frappe.db.count("Notification Log", {"for_user": frappe.session.user, "read": 0})
	return {"items": rows, "unread": unread}


@frappe.whitelist(methods=["POST"])
def mark_notifications_read(names=None):
	"""Mark the given notifications (or all unread) as read."""
	if isinstance(names, str):
		names = frappe.parse_json(names or "null")
	filters = {"for_user": frappe.session.user, "read": 0}
	if names:
		filters["name"] = ["in", names]
	for n in frappe.get_all("Notification Log", filters=filters, pluck="name"):
		frappe.db.set_value("Notification Log", n, "read", 1, update_modified=False)
	return {"ok": True}


# ------------------------------------------------------------------- language
# Ported from erpbio_general.api.i18n rather than called, for the same reason as
# the notification endpoints: the mechanism is pure core (an enabled Language
# record + User.language, which frappe/translate.py::get_user_lang reads), so
# this app can offer the switch without depending on that app being installed.
# The preference follows the user everywhere they sign in, Desk included.
SUPPORTED_LANGUAGES = ("en", "id")


@frappe.whitelist()
def get_languages():
	"""What the switcher offers, in UI order — skipping any not enabled on the
	site, so we never offer a language with no catalog."""
	rows = frappe.get_all(
		"Language",
		filters={"name": ("in", SUPPORTED_LANGUAGES), "enabled": 1},
		fields=["name", "language_name"],
	)
	by_name = {r.name: r.language_name for r in rows}
	return [{"value": code, "label": by_name[code]} for code in SUPPORTED_LANGUAGES if code in by_name]


@frappe.whitelist(methods=["POST"])
def set_language(lang):
	"""Set the session user's UI language. The caller must reload afterwards —
	the catalog is baked into the server-rendered boot.

	Whitelisted because a plain user cannot write User.language themselves (that
	needs System Manager); this is scoped to frappe.session.user, so it only ever
	changes the caller's own preference.
	"""
	lang = (lang or "").strip()
	if not frappe.db.exists("Language", {"name": lang, "enabled": 1}):
		frappe.throw(_("{0} is not an enabled language.").format(frappe.bold(lang or "?")))
	# set_value, not get_doc().save(): User.on_update reacts to a language change
	# by overwriting the user's date_format/time_format/number_format defaults from
	# the Language record. Those are empty on the records shipped today, but a value
	# added there later would silently change how every amount renders.
	frappe.db.set_value("User", frappe.session.user, "language", lang)
	return {"lang": lang}


# ------------------------------------------------------------------- customers
# Buyer tax identity lives on the Customer (tax_id + the eil_ fields), and a
# faktur is rejected without it — but until now the only place to see or fix it
# was Desk, one customer at a time, after an export had already flagged the gap.
CUSTOMER_TAX_FIELDS = (
	"eil_id_type",
	"tax_id",
	"eil_document_number",
	"eil_nitku",
	"eil_tax_email",
	"eil_country_code",
	"eil_is_pemungut",
	"eil_ppn_collector",
	"eil_tax_name",
	"eil_tax_address",
)
CUSTOMER_LIST_FIELDS = ("name", "customer_name", "customer_group", "customer_type", "disabled") + CUSTOMER_TAX_FIELDS
CUSTOMER_FILTER_FIELDS = {"name", "customer_name", "customer_group", "eil_id_type", "eil_is_pemungut", "disabled"}
CUSTOMER_ORDER_FIELDS = {"name", "customer_name", "customer_group", "eil_id_type", "tax_id", "eil_nitku", "creation", "modified"}


def _present(doctype, fields):
	"""The fields this site actually has. The eil_* custom fields arrive with a
	migrate; a site that has not run one yet must still list its customers."""
	meta = frappe.get_meta(doctype)
	return [f for f in fields if f in ("name",) or meta.has_field(f) or f in frappe.model.default_fields]


def _check_number(id_type, tax_id):
	"""A NIK is 16 digits; an NPWP 15 (old) or 16. Checked only when a number is
	given, so a party still waiting for their card can be saved without one."""
	if not tax_id or id_type not in ("TIN", "NIK"):
		return
	digits = _digits(tax_id)
	if id_type == "NIK" and len(digits) != 16:
		frappe.throw(_("A NIK has 16 digits; this one has {0}.").format(len(digits)))
	if id_type == "TIN" and len(digits) not in (15, 16):
		frappe.throw(_("An NPWP has 15 or 16 digits; this one has {0}.").format(len(digits)))


def _digits(value):
	return re.sub(r"\D", "", value or "")


def _pemungut_groups():
	"""Customer groups configured as pemungut in Indonesia Tax Settings."""
	return set(
		frappe.get_all(
			"EIL Pemungut Customer Group",
			filters={"parenttype": "Indonesia Tax Settings"},
			pluck="customer_group",
		)
	)


def _tax_status(row, pemungut_groups):
	"""What the faktur would say about this buyer today.

	"Blocked" mirrors CoretaxFakturExport._validate_invoice exactly — a TIN/NIK
	buyer with no Tax ID is the one buyer-side problem that fails an export.
	"Incomplete" is advisory: the export substitutes a placeholder rather than
	failing, but Coretax may still reject it.
	"""
	id_type = row.get("eil_id_type") or "TIN"
	if id_type in ("TIN", "NIK") and not _digits(row.get("tax_id")):
		return "Blocked", _("No NPWP/NIK — the faktur cannot be exported")
	if id_type in ("Passport", "Other") and not (row.get("eil_document_number") or "").strip():
		return "Incomplete", _("No document number — the faktur would send \"-\"")
	# Advisory, like the rest of Incomplete: the export sends the number as
	# typed and Coretax is what refuses it -- a Tax ID holding a company name
	# used to read "Ready" here.
	digits = _digits(row.get("tax_id"))
	if id_type == "NIK" and len(digits) != 16:
		return "Incomplete", _("The NIK has {0} digits; a NIK has 16").format(len(digits))
	if id_type == "TIN" and len(digits) not in (15, 16):
		return "Incomplete", _("The NPWP has {0} digits; an NPWP has 15 or 16").format(len(digits))
	return "Ready", _("Ready")


def _effective_pemungut(row, pemungut_groups):
	"""(is_pemungut, source) — the flag on the customer wins, otherwise the
	customer group decides. Surfaced separately because a customer treated as
	government purely through its group looks unflagged, which reads as a bug."""
	if row.get("eil_ppn_collector"):
		return row["eil_ppn_collector"] != "We collect", "flag"
	if row.get("eil_is_pemungut"):
		return True, "flag"
	if row.get("customer_group") and row["customer_group"] in pemungut_groups:
		return True, "group"
	return False, ""


def _customer_filters(filters):
	"""Real DB filters, plus the one derived filter worth offering: "missing Tax
	ID" is the actionable half of the readiness status and — unlike the status
	itself — is expressible as a filter, so it paginates and counts correctly."""
	filters = frappe.parse_json(filters) if isinstance(filters, str) else (filters or [])
	missing = None
	kept = []
	for f in filters:
		if isinstance(f, dict) and f.get("field") == "missing_tax_id":
			missing = str(f.get("value") or "").lower() in ("1", "yes", "true")
			continue
		kept.append(f)
	# Stay a LIST of [field, operator, value] the whole way: to_getlist_filters
	# always returns that shape, and dict() on it raises ValueError as soon as a
	# real filter sits alongside "missing Tax ID" (each row has three elements,
	# not two) -- which crashed the list whenever the two were combined.
	flt_list = to_getlist_filters(kept, CUSTOMER_FILTER_FIELDS)
	if missing is not None:
		flt_list.append(["tax_id", "is", "not set" if missing else "set"])
	return flt_list


@frappe.whitelist()
def list_customers(txt=None, filters=None, order_by=None, start=0, page_length=20):
	"""Customers with their Coretax buyer identity, for the shared ListView."""
	_check("Customer")
	flt_list = _customer_filters(filters)
	or_filters = (
		{"name": ["like", f"%{txt}%"], "customer_name": ["like", f"%{txt}%"], "tax_id": ["like", f"%{txt}%"]}
		if txt
		else None
	)
	rows = frappe.get_list(
		"Customer",
		filters=flt_list,
		or_filters=or_filters,
		fields=_present("Customer", CUSTOMER_LIST_FIELDS),
		order_by=resolve_order_by(order_by, CUSTOMER_ORDER_FIELDS, "customer_name asc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	has_next = len(rows) > int(page_length)
	rows = rows[: int(page_length)]
	groups = _pemungut_groups()
	for r in rows:
		r["tax_status"], r["tax_message"] = _tax_status(r, groups)
		r["is_pemungut"], r["pemungut_source"] = _effective_pemungut(r, groups)
	total = capped_total("Customer", filters=flt_list, or_filters=or_filters)
	return {
		"items": rows,
		"total": total,
		"has_next": has_next,
		"meta": {"can_write": _can_write_tax_identity("Customer")},
		**list_meta(),
	}


@frappe.whitelist()
def customer_tax_summary(filters=None):
	"""How many buyers are export-ready — the counts the list header shows.
	Deliberately unpaginated: the point is the size of the backlog."""
	_check("Customer")
	flt_list = _customer_filters(filters)
	rows = frappe.get_list("Customer", filters=flt_list, fields=_present("Customer", CUSTOMER_LIST_FIELDS), page_length=0)
	groups = _pemungut_groups()
	out = {"total": len(rows), "Ready": 0, "Incomplete": 0, "Blocked": 0, "pemungut": 0}
	for r in rows:
		status, _msg = _tax_status(r, groups)
		out[status] += 1
		if _effective_pemungut(r, groups)[0]:
			out["pemungut"] += 1
	return out


@frappe.whitelist()
def get_customer_tax(name):
	_check("Customer", name=name)
	row = frappe.db.get_value("Customer", name, _present("Customer", CUSTOMER_LIST_FIELDS), as_dict=True)
	if not row:
		frappe.throw(_("Customer {0} not found.").format(name))
	groups = _pemungut_groups()
	status, message = _tax_status(row, groups)
	is_pemungut, source = _effective_pemungut(row, groups)
	npwp = _digits(row.get("tax_id"))
	default_country = frappe.db.get_single_value("Indonesia Tax Settings", "default_buyer_country") or "IDN"
	return {
		"doc": row,
		"tax_status": status,
		"tax_message": message,
		"is_pemungut": is_pemungut,
		"pemungut_source": source,
		# "Who pays the PPN?": absent until migrate has added the question
		"asks_who_pays": frappe.get_meta("Customer").has_field("eil_ppn_collector"),
		"group_pays": row.get("customer_group") in groups,
		# Exactly what CoretaxFakturExport._buyer_bits would put on the faktur —
		# shown so the blank-means-derived fields aren't a mystery.
		"faktur_preview": {
			"npwp": npwp,
			"id_type": row.get("eil_id_type") or "TIN",
			"document_number": row.get("eil_document_number") or "-",
			"country": row.get("eil_country_code") or default_country,
			"email": row.get("eil_tax_email") or "",
			"idtku": _digits(row.get("eil_nitku")) or (npwp + "000000" if npwp else ""),
			# BuyerName / BuyerAdress: the registered values, else what each
			# invoice carries (its customer name / billing address).
			"name": row.get("eil_tax_name") or row.get("customer_name") or name,
			"address": " ".join((row.get("eil_tax_address") or "").split()),
		},
		"can_write": _can_write_tax_identity("Customer", name),
	}


@frappe.whitelist(methods=["POST"])
def save_customer_tax(payload):
	"""Write only the buyer tax identity. Nothing else on the Customer is
	touched, so an accountant maintaining NPWPs can't disturb sales data."""
	payload = frappe.parse_json(payload)
	name = payload.get("name")
	if not name:
		frappe.throw(_("Customer is required."))
	_check_tax_identity_write("Customer", name)
	doc = frappe.get_doc("Customer", name)
	# the gate above is this endpoint's; only tax fields are written below
	doc.flags.ignore_permissions = True
	before = (doc.tax_id, doc.get("eil_id_type"))
	for field in _present("Customer", CUSTOMER_TAX_FIELDS):
		if field in payload:
			doc.set(field, payload[field])
	# Only a number (or its type) being changed is checked: an old, malformed
	# Tax ID must not stop someone correcting the address beside it.
	if (doc.tax_id, doc.get("eil_id_type")) != before:
		_check_number(doc.get("eil_id_type") or "TIN", doc.tax_id)
	doc.save()
	return get_customer_tax(name)

# ------------------------------------------------------------------ suppliers
# A supplier's tax identity is what e-Bupot reports a withholding against and
# what PPN Masukan shows beside each faktur. Supplier has no ID-type field, so a
# 16-digit number reads as NPWP16 (which is also how a NIK is registered now).
SUPPLIER_TAX_FIELDS = ("tax_id", "eil_tax_name", "eil_tax_address")
SUPPLIER_LIST_FIELDS = ("name", "supplier_name", "supplier_group", "supplier_type", "country", "disabled") + SUPPLIER_TAX_FIELDS
SUPPLIER_FILTER_FIELDS = {"name", "supplier_name", "supplier_group", "supplier_type", "country", "disabled"}
SUPPLIER_ORDER_FIELDS = {"name", "supplier_name", "supplier_group", "country", "tax_id", "eil_tax_name", "creation", "modified"}


def _is_foreign(row):
	"""A supplier whose country is set and is not Indonesia has no Indonesian NPWP
	to give. Read from the supplier's own country, not its group: sites file
	foreign suppliers under "International" and under "Intercompany" alike. A
	blank country stays domestic -- the side that asks for an NPWP."""
	country = (row.get("country") or "").strip()
	return bool(country) and country != "Indonesia"


def _supplier_status(row):
	if _is_foreign(row):
		return "Foreign", _("Foreign supplier — no Indonesian NPWP to collect")
	digits = _digits(row.get("tax_id"))
	if not digits:
		return "Blocked", _("No NPWP — e-Bupot cannot report a withholding against this supplier")
	if len(digits) not in (15, 16):
		return "Incomplete", _("The NPWP has {0} digits; an NPWP has 15 or 16").format(len(digits))
	return "Ready", _("Ready")


def _supplier_filters(filters):
	kept, missing = [], None
	for f in frappe.parse_json(filters) if isinstance(filters, str) else (filters or []):
		if f.get("field") == "missing_tax_id":
			missing = str(f.get("value") or "").lower() in ("1", "yes", "true")
			continue
		kept.append(f)
	flt_list = to_getlist_filters(kept, SUPPLIER_FILTER_FIELDS)
	if missing is not None:
		flt_list.append(["tax_id", "is", "not set" if missing else "set"])
		if missing:
			# "Missing" means an NPWP we should have: a foreign supplier is not
			# missing one. "" keeps a blank country in (Frappe IFNULLs an `in`).
			flt_list.append(["country", "in", ["Indonesia", ""]])
	return flt_list


@frappe.whitelist()
def list_suppliers(txt=None, filters=None, order_by=None, start=0, page_length=20):
	"""Suppliers with their tax identity, for the shared ListView."""
	_check("Supplier")
	flt_list = _supplier_filters(filters)
	or_filters = (
		{"name": ["like", f"%{txt}%"], "supplier_name": ["like", f"%{txt}%"], "tax_id": ["like", f"%{txt}%"]}
		if txt
		else None
	)
	rows = frappe.get_list(
		"Supplier",
		filters=flt_list,
		or_filters=or_filters,
		fields=_present("Supplier", SUPPLIER_LIST_FIELDS),
		order_by=resolve_order_by(order_by, SUPPLIER_ORDER_FIELDS, "supplier_name asc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	for r in rows:
		r["tax_status"], r["tax_message"] = _supplier_status(r)
	return _page(rows, page_length, capped_total("Supplier", filters=flt_list, or_filters=or_filters))


@frappe.whitelist()
def supplier_tax_summary(filters=None):
	_check("Supplier")
	rows = frappe.get_list(
		"Supplier", filters=_supplier_filters(filters), fields=["tax_id", "country"], page_length=0
	)
	out = {"total": len(rows), "Ready": 0, "Incomplete": 0, "Blocked": 0, "Foreign": 0}
	for r in rows:
		out[_supplier_status(r)[0]] += 1
	return out


@frappe.whitelist()
def get_supplier_tax(name):
	_check("Supplier", name=name)
	row = frappe.db.get_value("Supplier", name, _present("Supplier", SUPPLIER_LIST_FIELDS), as_dict=True)
	if not row:
		frappe.throw(_("Supplier {0} not found.").format(name))
	status, message = _supplier_status(row)
	return {
		"doc": row,
		"tax_status": status,
		"tax_message": message,
		"can_write": _can_write_tax_identity("Supplier", name),
	}


@frappe.whitelist(methods=["POST"])
def save_supplier_tax(payload):
	"""Write only the supplier's tax identity."""
	payload = frappe.parse_json(payload)
	name = payload.get("name")
	if not name:
		frappe.throw(_("Supplier is required."))
	_check_tax_identity_write("Supplier", name)
	doc = frappe.get_doc("Supplier", name)
	doc.flags.ignore_permissions = True  # the gate above; only tax fields follow
	before = doc.tax_id
	for field in _present("Supplier", SUPPLIER_TAX_FIELDS):
		if field in payload:
			doc.set(field, (payload[field] or "").strip() or None)
	# A foreign supplier's number is its own country's TIN, not a 15/16-digit NPWP.
	if doc.tax_id != before and not _is_foreign(doc):
		_check_number("TIN", doc.tax_id)
	doc.save()
	return get_supplier_tax(name)



# --------------------------------------------------------------- app selector
@frappe.whitelist()
def get_launcher_apps():
	"""The other ERPbio apps this user may open, for the account menu's app
	selector.

	Delegates to erpbio_general, which owns the app registry, the role gating and
	the configurable titles — duplicating that here would drift. Unlike the
	notification and language endpoints this one cannot be ported, because the
	answer *is* "which sibling apps exist": with erpbio_general absent there is
	nothing to switch to, so it returns nothing and the selector hides itself.
	That keeps this app installable on its own, the difference being a soft
	dependency (the feature disappears) rather than a hard one (the app breaks).
	"""
	if frappe.session.user == "Guest":
		return []
	try:
		from erpbio_general.api.home import get_launcher_apps as launcher_apps
	except ImportError:
		return []
	try:
		return launcher_apps()
	except Exception:
		# A sibling app's misconfiguration must not take this app's shell down.
		return []


# ----------------------------------------------------------------------- PPh 21
# The PPh 21 Setup page: the switches, the rate set in force (and any upcoming
# one) with its tables verbatim, and what the structural checks say about them.
RATE_SET = "EIL PPh 21 Rate Set"


def _rate_set_card(row):
	if not row:
		return None
	return {
		"name": row.name,
		"effective_from": str(row.effective_from),
		"regulation": row.regulation,
		"status": row.status,
		"verified_by": frappe.utils.get_fullname(row.verified_by) if row.get("verified_by") else None,
		"verified_on": str(row.verified_on) if row.get("verified_on") else None,
		"source_file": row.get("source_file"),
	}


def _set_tables(name):
	from erpbio_indonesia_localization.pph21 import rate_sets

	rows = rate_sets.rows_of(name) if name else {"ter": [], "ptkp": [], "pasal17": []}
	ter = {c: [r for r in rows["ter"] if r.category == c] for c in ("A", "B", "C", "Harian")}
	return ter, rows["ptkp"], rows["pasal17"]


@frappe.whitelist()
def get_pph21_tables():
	_check("EIL PPh 21 Settings")
	from erpbio_indonesia_localization.pph21 import rate_sets
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	settings = frappe.get_single("EIL PPh 21 Settings")
	current = rate_sets.in_force()
	ter, ptkp, pasal17 = _set_tables(current.name if current else None)
	return {
		"settings": {
			"enabled": cint(settings.enabled),
			# live, not the stored mirror: a Draft set can come into force overnight
			"tables_verified": 1 if current and current.status == "Verified" else 0,
			"tables_source": settings.tables_source,
			"pph21_component": settings.pph21_component,
			"biaya_jabatan_percent": flt(settings.biaya_jabatan_percent),
			"biaya_jabatan_monthly_cap": flt(settings.biaya_jabatan_monthly_cap),
		},
		"rate_set": _rate_set_card(current),
		"upcoming": [_rate_set_card(r) for r in rate_sets.upcoming()],
		"ter": ter,
		"ptkp": ptkp,
		"pasal_17": pasal17,
		# Reported rather than hidden: a table that fails these is wrong whatever
		# its source, and the reader should see that before verifying anything.
		"problems": pph21_tables.validate_tables(rate_set=current.name) if current else [],
		"can_write": frappe.has_permission("EIL PPh 21 Settings", "write"),
		"enabled_change": _pph21_last_change("enabled"),
		"employees": _pph21_employee_counts(),
	}


def _pph21_last_change(field):
	"""The newest Version row that changed `field` on EIL PPh 21 Settings."""
	for v in frappe.get_all(
		"Version",
		filters={"ref_doctype": "EIL PPh 21 Settings", "docname": "EIL PPh 21 Settings"},
		fields=["owner", "creation", "data"],
		order_by="creation desc",
		limit=100,
	):
		for row in (frappe.parse_json(v.data or "{}") or {}).get("changed") or []:
			if row and row[0] == field:
				return {"by": frappe.utils.get_fullname(v.owner), "on": str(v.creation), "value": cint(row[2])}
	return None


def _pph21_employee_counts():
	"""The readiness numbers the Employees list shows, for the page's enable
	switch -- skipped quietly for someone who cannot read Employee."""
	try:
		return employee_pph21_summary()
	except frappe.PermissionError:
		frappe.clear_last_message()
		return None


PPH21_SETTING_FIELDS = ("enabled", "pph21_component", "biaya_jabatan_percent", "biaya_jabatan_monthly_cap")


@frappe.whitelist(methods=["POST"])
def save_pph21_settings(values):
	"""The PPh 21 switches the tax app's page edits. Saved through the document,
	so its validate -- component and enabling rules -- applies."""
	_check("EIL PPh 21 Settings", "write")
	values = frappe.parse_json(values) or {}
	s = frappe.get_single("EIL PPh 21 Settings")
	for field in PPH21_SETTING_FIELDS:
		if field in values:
			s.set(field, values[field])
	s.save(ignore_version=False)
	frappe.clear_cache(doctype="EIL PPh 21 Settings")
	return get_pph21_tables()


@frappe.whitelist()
def preview_pph21(ptkp_status, monthly_gross, rate_set=None):
	"""One ordinary month's withholding for a gross and PTKP status -- from the set
	in force, or from `rate_set` (a draft being checked). The same calculator a
	salary slip uses, so reading the answer against the regulation's own examples
	is how a set gets checked."""
	_check("EIL PPh 21 Settings")
	from erpbio_indonesia_localization.pph21 import calculator, rate_sets
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	target = frappe.db.get_value(RATE_SET, rate_set, ["name", "status"], as_dict=True) if rate_set else rate_sets.in_force()
	if not target:
		frappe.throw(_("No PPh 21 rate set to calculate with."))
	gross = flt(monthly_gross)
	with pph21_tables.preview_unverified(rate_set=target.name):
		category = pph21_tables.ter_category(ptkp_status)
		rate = flt(pph21_tables.ter_rate(category, gross))
		withholding = flt(calculator.monthly_withholding(ptkp_status, gross))
	return {
		"category": category,
		"rate": rate,
		"withholding": withholding,
		"rate_set": target.name,
		"verified": 1 if target.status == "Verified" else 0,
	}


# ------------------------------------------------------------------ PPh 21 rate sets
# Thin wrappers: every rule (frozen verified sets, verify needs clean checks +
# the regulation PDF + four-eyes when on, no unlock once payroll used a set)
# lives in pph21/rate_sets.py and the doctypes' controllers.
RATE_SET_ORDER_FIELDS = {"effective_from", "regulation", "status", "verified_on", "creation"}


@frappe.whitelist()
def list_rate_sets(txt=None, filters=None, order_by=None, start=0, page_length=20):
	_check(RATE_SET)
	from erpbio_indonesia_localization.pph21 import rate_sets

	flt_list = to_getlist_filters(filters, {"status", "regulation", "effective_from"})
	or_filters = {"regulation": ["like", f"%{txt}%"], "name": ["like", f"%{txt}%"]} if txt else None
	rows = frappe.get_list(
		RATE_SET,
		filters=flt_list,
		or_filters=or_filters,
		fields=["name", "effective_from", "regulation", "status", "verified_by", "verified_on", "source_file"],
		order_by=resolve_order_by(order_by, RATE_SET_ORDER_FIELDS, "effective_from desc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	current = rate_sets.in_force()
	for r in rows:
		r["in_force"] = bool(current and r.name == current.name)
		r["verified_by_name"] = frappe.utils.get_fullname(r.verified_by) if r.verified_by else None
	return _page(rows, page_length, capped_total(RATE_SET, filters=flt_list, or_filters=or_filters))


@frappe.whitelist()
def get_rate_set(name):
	_check(RATE_SET, name=name)
	from erpbio_indonesia_localization.pph21 import rate_sets
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	doc = frappe.get_doc(RATE_SET, name)
	rows = rate_sets.rows_of(name)
	current = rate_sets.in_force()
	return {
		"doc": {
			"name": doc.name,
			"effective_from": str(doc.effective_from),
			"regulation": doc.regulation,
			"status": doc.status,
			"notes": doc.notes,
			"source_file": doc.source_file,
			"verified_by": frappe.utils.get_fullname(doc.verified_by) if doc.verified_by else None,
			"verified_on": str(doc.verified_on) if doc.verified_on else None,
			"last_edited_by": frappe.utils.get_fullname(doc.last_edited_by) if doc.last_edited_by else None,
			"last_edited_by_me": doc.last_edited_by == frappe.session.user,
			"unlock_reason": doc.unlock_reason,
		},
		"rows": rows,
		"problems": pph21_tables.validate_tables(rate_set=name),
		"in_force": bool(current and current.name == name),
		"usage": rate_sets.usage(name),
		"four_eyes": cint(frappe.db.get_single_value("EIL PPh 21 Settings", "require_four_eyes")),
		"can_write": frappe.has_permission(RATE_SET, "write", doc=name),
	}


@frappe.whitelist(methods=["POST"])
def create_rate_set(effective_from, regulation, copy_from=None, notes=None):
	from erpbio_indonesia_localization.pph21 import rate_sets

	return {"name": rate_sets.create(effective_from, regulation, copy_from=copy_from, notes=notes).name}


@frappe.whitelist(methods=["POST"])
def save_rate_set(name, values=None, rows=None):
	"""Regulation / notes, and -- on a Draft -- the rows wholesale (the editor's grids)."""
	_check(RATE_SET, "write", name)
	from erpbio_indonesia_localization.pph21 import rate_sets

	values = frappe.parse_json(values) or {}
	doc = frappe.get_doc(RATE_SET, name)
	changed = False
	for field in ("regulation", "notes"):
		if field in values and (doc.get(field) or "") != (values[field] or ""):
			doc.set(field, values[field])
			changed = True
	if changed:
		doc.save(ignore_version=False)
	if rows is not None:
		rate_sets.replace_rows(name, frappe.parse_json(rows) or {})
	return get_rate_set(name)


@frappe.whitelist(methods=["POST"])
def check_rate_rows(rows):
	"""The structural checks on an editor's unsaved rows."""
	_check(RATE_SET)
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	return {"problems": pph21_tables.validate_rows(frappe.parse_json(rows) or {})}


@frappe.whitelist(methods=["POST"])
def verify_rate_set(name):
	from erpbio_indonesia_localization.pph21 import rate_sets

	rate_sets.verify(name)
	return get_rate_set(name)


@frappe.whitelist(methods=["POST"])
def unlock_rate_set(name, reason):
	from erpbio_indonesia_localization.pph21 import rate_sets

	rate_sets.unlock(name, reason)
	return get_rate_set(name)


@frappe.whitelist(methods=["POST"])
def delete_rate_set(name):
	_check(RATE_SET, "delete", name)
	frappe.delete_doc(RATE_SET, name)
	return {"deleted": name}


@frappe.whitelist(methods=["POST"])
def set_rate_set_source(name, file_url=None):
	"""Name the attached regulation PDF (upload_file records the attachment but
	never stamps the field on a first upload)."""
	_check(RATE_SET, "write", name)
	if file_url and not frappe.db.exists(
		"File", {"file_url": file_url, "attached_to_doctype": RATE_SET, "attached_to_name": name}
	):
		frappe.throw(_("That file is not attached to {0}.").format(name))
	doc = frappe.get_doc(RATE_SET, name)
	doc.source_file = file_url or None
	doc.save(ignore_version=False)
	return get_rate_set(name)


# ------------------------------------------------------- PPh 21 employee setup
# PPh 21 refuses to calculate for an employee with no PTKP status, and throws for
# any scheme but Permanent. Both are invisible until a payroll run hits them, so
# this is the same idea as the buyer readiness list: show the backlog before it
# becomes a blocked payroll.
EMPLOYEE_PPH21_FIELDS = (
	"name",
	"employee_name",
	"company",
	"department",
	"designation",
	"status",
	"eil_ptkp_status",
	"eil_ter_category",
	"eil_pph21_scheme",
	"eil_npwp",
	"eil_nik",
)
EMPLOYEE_TAX_FIELDS = ("eil_ptkp_status", "eil_pph21_scheme", "eil_npwp", "eil_nik")
EMPLOYEE_FILTER_FIELDS = {"name", "employee_name", "company", "department", "status",
                          "eil_ptkp_status", "eil_pph21_scheme"}
EMPLOYEE_ORDER_FIELDS = {"name", "employee_name", "company", "department", "status",
                         "eil_ptkp_status", "eil_pph21_scheme", "eil_npwp", "modified"}


def _live_ter_category(status):
	"""Derive the TER category now rather than trusting the stored field.

	The stored one is written on save, so it stays blank on every employee saved
	before the rate tables were verified. The calculation never reads it — it asks
	the tables directly — so only the display would be wrong, which is exactly the
	kind of discrepancy that makes people distrust the whole page.
	"""
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	return pph21_tables.ter_category_or_none(status)


def _employee_pph21_status(row):
	# Asks the calculator which schemes it implements rather than repeating the
	# list, so this page cannot claim a scheme is unsupported after it is built.
	from erpbio_indonesia_localization.pph21.calculator import SUPPORTED_SCHEMES

	scheme = row.get("eil_pph21_scheme") or "Permanent"
	if scheme not in SUPPORTED_SCHEMES:
		return "Unsupported", _("The {0} scheme is not calculated yet").format(scheme)
	if not row.get("eil_ptkp_status"):
		return "Blocked", _("No PTKP status — PPh 21 cannot be calculated")
	return "Ready", _("Ready")


def _employees_in_scope(names):
	"""Which of these employees are actually on a salary structure that carries
	the PPh 21 component. Someone with no PTKP status but no PPh 21 on their
	structure is not holding anything up."""
	component = frappe.db.get_single_value("EIL PPh 21 Settings", "pph21_component")
	if not component or not names:
		return set()
	structures = frappe.get_all(
		"Salary Detail",
		filters={"parenttype": "Salary Structure", "parentfield": "deductions",
		         "salary_component": component},
		pluck="parent",
	)
	if not structures:
		return set()
	return set(
		frappe.get_all(
			"Salary Structure Assignment",
			filters={"employee": ("in", names), "salary_structure": ("in", structures), "docstatus": 1},
			pluck="employee",
		)
	)


@frappe.whitelist()
def list_employees_pph21(txt=None, filters=None, order_by=None, start=0, page_length=20):
	_check("Employee")
	flt_list = to_getlist_filters(filters, EMPLOYEE_FILTER_FIELDS)
	or_filters = {"name": ["like", f"%{txt}%"], "employee_name": ["like", f"%{txt}%"]} if txt else None
	rows = frappe.get_list(
		"Employee",
		filters=flt_list,
		or_filters=or_filters,
		fields=list(EMPLOYEE_PPH21_FIELDS),
		order_by=resolve_order_by(order_by, EMPLOYEE_ORDER_FIELDS, "employee_name asc"),
		start=int(start),
		page_length=int(page_length) + 1,
	)
	has_next = len(rows) > int(page_length)
	rows = rows[: int(page_length)]
	in_scope = _employees_in_scope([r["name"] for r in rows])
	for r in rows:
		r["pph21_status"], r["pph21_message"] = _employee_pph21_status(r)
		r["in_scope"] = r["name"] in in_scope
		r["eil_ter_category"] = _live_ter_category(r.get("eil_ptkp_status")) or r.get("eil_ter_category")
	total = capped_total("Employee", filters=flt_list, or_filters=or_filters)
	return {
		"items": rows,
		"total": total,
		"has_next": has_next,
		"meta": {"can_write": frappe.has_permission("Employee", "write")},
		**list_meta(),
	}


@frappe.whitelist()
def employee_pph21_summary(filters=None):
	_check("Employee")
	flt_list = to_getlist_filters(filters, EMPLOYEE_FILTER_FIELDS)
	rows = frappe.get_list("Employee", filters=flt_list, fields=list(EMPLOYEE_PPH21_FIELDS), page_length=0)
	in_scope = _employees_in_scope([r["name"] for r in rows])
	out = {"total": len(rows), "Ready": 0, "Blocked": 0, "Unsupported": 0, "in_scope": 0,
	       "blocked_in_scope": 0}
	for r in rows:
		status, _msg = _employee_pph21_status(r)
		out[status] += 1
		if r["name"] in in_scope:
			out["in_scope"] += 1
			if status != "Ready":
				# The ones that will actually stop a payroll run.
				out["blocked_in_scope"] += 1
	return out


@frappe.whitelist()
def get_employee_pph21(name):
	_check("Employee", name=name)
	row = frappe.db.get_value("Employee", name, list(EMPLOYEE_PPH21_FIELDS), as_dict=True)
	if not row:
		frappe.throw(_("Employee {0} not found.").format(name))
	status, message = _employee_pph21_status(row)
	row["eil_ter_category"] = _live_ter_category(row.get("eil_ptkp_status")) or row.get("eil_ter_category")
	from erpbio_indonesia_localization.pph21 import tables as pph21_tables

	# None when the tables are unverified or unloaded; the page says so rather
	# than pretending the employee is misconfigured.
	ptkp = pph21_tables.ptkp_annual_or_none(row.get("eil_ptkp_status"))
	return {
		"doc": row,
		"pph21_status": status,
		"pph21_message": message,
		"ptkp_annual": ptkp,
		"in_scope": row["name"] in _employees_in_scope([row["name"]]),
		"can_write": frappe.has_permission("Employee", "write", doc=name),
	}


@frappe.whitelist(methods=["POST"])
def save_employee_pph21(payload):
	"""Write only the PPh 21 identity fields.

	Employee write is an HR permission and stays one — nothing here bypasses it.
	Salary, personal and contract data are never touched.
	"""
	payload = frappe.parse_json(payload)
	name = payload.get("name")
	if not name:
		frappe.throw(_("Employee is required."))
	_check("Employee", "write", name)
	doc = frappe.get_doc("Employee", name)
	for field in EMPLOYEE_TAX_FIELDS:
		if field in payload:
			doc.set(field, payload[field])
	# Existing records often have unrelated HR gaps (no gender, no date of birth).
	# Those are HR's to fill, and blocking a PTKP status on them would just push
	# the tax user back to Desk to fix data that is none of their business. Only
	# the mandatory *check* is skipped; every other validation still runs.
	doc.flags.ignore_mandatory = True
	doc.save()
	return get_employee_pph21(name)
