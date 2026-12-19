# Everything here is additive and idempotent: create_custom_fields upserts by
# (dt, fieldname), and the seeds insert only what's missing. Runs after install
# and after every migrate, so field updates ship with the app. No core doctype
# behavior is overridden anywhere in this app — installing it changes nothing
# about how ERPNext posts documents.

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# All fieldnames carry the eil_ prefix so they can never collide with ERPNext
# core fields or another app's custom fields (erpbio_general also customizes
# Sales Invoice on some sites).
CUSTOM_FIELDS = {
	"Company": [
		{
			"fieldname": "eil_nitku",
			"label": "NITKU",
			"fieldtype": "Data",
			"insert_after": "tax_id",
			"description": "Nomor Identitas Tempat Kegiatan Usaha (22 digit). Blank = NPWP + 000000 (pusat).",
		},
	],
	"Customer": [
		{
			"fieldname": "eil_tax_section",
			"label": "Indonesia Tax (Coretax)",
			"fieldtype": "Section Break",
			"insert_after": "tax_id",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_id_type",
			"label": "Buyer ID Type",
			"fieldtype": "Select",
			"options": "TIN\nNIK\nPassport\nOther",
			"default": "TIN",
			"insert_after": "eil_tax_section",
			"description": "TIN = NPWP. The NPWP/NIK itself goes in Tax ID above.",
		},
		{
			"fieldname": "eil_document_number",
			"label": "Buyer Document Number",
			"fieldtype": "Data",
			"insert_after": "eil_id_type",
			"depends_on": "eval:['Passport','Other'].includes(doc.eil_id_type)",
		},
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "eil_document_number",
			"description": "The registered name exactly as it appears on the Faktur Pajak (KTP name for an individual). Goes out as BuyerName; blank = the Customer Name.",
		},
		{
			"fieldname": "eil_tax_address",
			"label": "Tax Address (Alamat NPWP)",
			"fieldtype": "Small Text",
			"insert_after": "eil_tax_name",
			"description": "The address as registered with the tax office, one line. Goes out as BuyerAdress; blank = the invoice's billing address.",
		},
		{
			"fieldname": "eil_tax_col",
			"fieldtype": "Column Break",
			"insert_after": "eil_document_number",
		},
		{
			"fieldname": "eil_nitku",
			"label": "Buyer NITKU / ID TKU",
			"fieldtype": "Data",
			"insert_after": "eil_tax_col",
			"description": "Blank = buyer NPWP + 000000.",
		},
		{
			"fieldname": "eil_tax_email",
			"label": "Tax Email",
			"fieldtype": "Data",
			"options": "Email",
			"insert_after": "eil_nitku",
		},
		{
			"fieldname": "eil_country_code",
			"label": "Buyer Country Code",
			"fieldtype": "Data",
			"default": "IDN",
			"insert_after": "eil_tax_email",
		},
		{
			"fieldname": "eil_is_pemungut",
			"label": "Government (Pemungut / WAPU)",
			"fieldtype": "Check",
			"insert_after": "eil_country_code",
			"description": "Follows Who Pays The PPN. Ticked when the customer itself is set to a tax collector; a customer group listed in Indonesia Tax Settings is not shown here.",
			"read_only": 1,
		},
		{
			"fieldname": "eil_ppn_collector",
			"label": "Who Pays The PPN",
			"fieldtype": "Select",
			"options": "\nWe collect\nGovernment treasurer\nOther collector",
			"insert_after": "eil_country_code",
			"description": "Blank = the same as the customer group. Government treasurer: faktur code 02. Other collector, such as a state company: 03.",
		},
	],
	# The seller's registered identity, for matching an incoming faktur (Pajak
	# Masukan) to the bill and for the NPWP-card reader. Same fieldnames as on
	# the Customer so one reader and one card serve both parties.
	"Supplier": [
		{
			"fieldname": "eil_tax_section",
			"label": "Indonesia Tax (Coretax)",
			"fieldtype": "Section Break",
			"insert_after": "tax_id",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "eil_tax_section",
			"description": "The registered name exactly as it appears on the supplier's Faktur Pajak.",
		},
		{
			"fieldname": "eil_tax_address",
			"label": "Tax Address (Alamat NPWP)",
			"fieldtype": "Small Text",
			"insert_after": "eil_tax_name",
			"description": "The address as registered with the tax office, one line.",
		},
	],
	"Item": [
		{
			"fieldname": "eil_tax_section",
			"label": "Indonesia Tax (Coretax)",
			"fieldtype": "Section Break",
			"insert_after": "is_stock_item",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_barang_jasa",
			"label": "Coretax Classification",
			"fieldtype": "Select",
			"options": "\nA - Barang\nB - Jasa",
			"insert_after": "eil_tax_section",
			"description": "Blank = derived from Maintain Stock (stock item → Barang).",
		},
		{
			"fieldname": "eil_goods_code",
			"label": "Kode Barang/Jasa",
			"fieldtype": "Data",
			"default": "000000",
			"insert_after": "eil_barang_jasa",
			"description": "6-digit DJP goods/services code. 000000 is accepted for general items.",
		},
		{
			"fieldname": "eil_coretax_unit",
			"label": "Coretax Unit",
			"fieldtype": "Link",
			"options": "Coretax Unit",
			"insert_after": "eil_goods_code",
			"description": "Blank = looked up from a Coretax Unit mapped to this item's stock UOM.",
		},
	],
	"Purchase Invoice": [
		{
			"fieldname": "eil_efaktur_section",
			"label": "e-Faktur Masukan (Input VAT)",
			"fieldtype": "Section Break",
			"insert_after": "tax_id",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_faktur_number",
			"label": "Nomor Faktur Pajak (Supplier)",
			"fieldtype": "Data",
			"insert_after": "eil_efaktur_section",
			"description": "The faktur number on the supplier's e-Faktur — the evidence for the input-VAT credit.",
		},
		{
			"fieldname": "eil_faktur_date",
			"label": "Tanggal Faktur Pajak",
			"fieldtype": "Date",
			"insert_after": "eil_faktur_number",
		},
		{
			"fieldname": "eil_efaktur_col",
			"fieldtype": "Column Break",
			"insert_after": "eil_faktur_date",
		},
		{
			"fieldname": "eil_ppn_amount",
			"label": "PPN Masukan Override",
			"fieldtype": "Currency",
			"insert_after": "eil_efaktur_col",
			"description": "Blank = the invoice's total taxes. Set it when the faktur's PPN differs.",
		},
		{
			"fieldname": "eil_creditable",
			"label": "Creditable (Dapat Dikreditkan)",
			"fieldtype": "Check",
			"default": "1",
			"insert_after": "eil_ppn_amount",
		},
		{
			"fieldname": "eil_exclude",
			"label": "Exclude from PPN Masukan",
			"fieldtype": "Check",
			"insert_after": "eil_creditable",
		},
	],
	"Sales Invoice": [
		{
			"fieldname": "eil_efaktur_section",
			"label": "e-Faktur (Coretax)",
			"fieldtype": "Section Break",
			"insert_after": "tax_id",
			"collapsible": 1,
		},
		# The buyer's identity as it should appear on THIS faktur. The number
		# already lives on the document (`tax_id`), and until these two joined it
		# there, a NIK typed on an invoice whose customer is set to TIN exported
		# mislabelled — see _buyer_bits, which prefers the document over the
		# customer for all three. Blank means "whatever the Customer says".
		{
			"fieldname": "eil_id_type",
			"label": "Buyer ID Type",
			"fieldtype": "Select",
			"options": "\nTIN\nNIK\nPassport\nOther",
			"insert_after": "eil_efaktur_section",
			"description": "Blank = take the Customer's. TIN = NPWP. The number itself is the Tax ID above.",
		},
		{
			"fieldname": "eil_document_number",
			"label": "Buyer Document Number",
			"fieldtype": "Data",
			"insert_after": "eil_id_type",
			"depends_on": "eval:['Passport','Other'].includes(doc.eil_id_type)",
		},
		{
			"fieldname": "eil_kode_transaksi",
			"label": "Kode Transaksi",
			"fieldtype": "Link",
			"options": "Coretax Transaction Code",
			"insert_after": "eil_efaktur_section",
			"description": "01 normal sale · 02 government treasurer (bendahara) · 07/08 facilities.",
		},
		{
			"fieldname": "eil_pengganti",
			"label": "Replacement Invoice (Faktur Pengganti)",
			"fieldtype": "Check",
			"insert_after": "eil_kode_transaksi",
		},
		# The approved faktur a Pengganti replaces. Set when an invoice whose faktur
		# Coretax approved is cancelled and amended (T-004); typed by hand when the
		# replacement is raised another way. no_copy: an amendment of a Pengganti
		# replaces THAT faktur, not the one it replaced.
		{
			"fieldname": "eil_replaces_faktur_number",
			"label": "Replaces Faktur Number",
			"fieldtype": "Data",
			"insert_after": "eil_pengganti",
			"depends_on": "eval:doc.eil_pengganti",
			"no_copy": 1,
			"description": "The approved faktur this Faktur Pengganti replaces.",
		},
		# A facility faktur (kode 07 PPN tidak dipungut, 08 dibebaskan) states the
		# facility it rests on. Both are codes from Coretax's own reference list,
		# typed as Coretax shows them; the export refuses a 07/08 invoice without
		# them rather than filing a facility nobody named (T-003).
		{
			"fieldname": "eil_add_info",
			"label": "Keterangan Tambahan (Facility)",
			"fieldtype": "Data",
			"insert_after": "eil_pengganti",
			"depends_on": "eval:['07','08'].includes(doc.eil_kode_transaksi)",
			"description": "Required for kode 07/08: the facility reference code from Coretax's list.",
		},
		{
			"fieldname": "eil_facility_stamp",
			"label": "Cap Fasilitas",
			"fieldtype": "Data",
			"insert_after": "eil_add_info",
			"depends_on": "eval:['07','08'].includes(doc.eil_kode_transaksi)",
			"description": "Required for kode 07/08: the facility stamp code from Coretax's list.",
		},
		{
			"fieldname": "eil_exclude",
			"label": "Exclude from e-Faktur Export",
			"fieldtype": "Check",
			"insert_after": "eil_pengganti",
		},
		{
			"fieldname": "eil_efaktur_col",
			"fieldtype": "Column Break",
			"insert_after": "eil_exclude",
		},
		{
			"fieldname": "eil_faktur_status",
			"label": "e-Faktur Status",
			"fieldtype": "Select",
			"options": "\nNot Exported\nExported\nApproved\nRejected\nCancelled",
			"read_only": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
			"insert_after": "eil_efaktur_col",
			"in_standard_filter": 1,
		},
		{
			"fieldname": "eil_faktur_number",
			"label": "Nomor Faktur Pajak",
			"fieldtype": "Data",
			"read_only": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
			"insert_after": "eil_faktur_status",
		},
		{
			"fieldname": "eil_faktur_date",
			"label": "Tanggal Faktur Pajak",
			"fieldtype": "Date",
			"read_only": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
			"insert_after": "eil_faktur_number",
		},
		{
			"fieldname": "eil_ppn_bendahara_section",
			"label": "PPN Bendahara (WAPU)",
			"fieldtype": "Section Break",
			"insert_after": "eil_faktur_date",
			"depends_on": "eval:doc.eil_kode_transaksi=='02'",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_bukti_setor_status",
			"label": "Bukti Setor Status",
			"fieldtype": "Select",
			"options": "\nBelum Diterima\nDiterima",
			"insert_after": "eil_ppn_bendahara_section",
			"allow_on_submit": 1,
			"in_standard_filter": 1,
		},
		{
			"fieldname": "eil_bukti_setor_no",
			"label": "No. Bukti Setor / SSP",
			"fieldtype": "Data",
			"insert_after": "eil_bukti_setor_status",
			"allow_on_submit": 1,
		},
		{
			"fieldname": "eil_bukti_setor_date",
			"label": "Tgl Bukti Setor",
			"fieldtype": "Date",
			"insert_after": "eil_bukti_setor_no",
			"allow_on_submit": 1,
		},
		{
			"fieldname": "eil_wapu_journal_entry",
			"label": "WAPU Reclassification Entry",
			"fieldtype": "Link",
			"options": "Journal Entry",
			"insert_after": "eil_bukti_setor_date",
			"read_only": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
		},
		# Government (pemungut/WAPU) charges. These deliberately live OUTSIDE
		# `taxes`: they must not move the invoice totals, so keeping them out of
		# ERPNext's tax engine lets them carry their real rate and amount instead
		# of a neutralised row plus shadow fields.
		{
			"fieldname": "eil_govt_section",
			"label": "Government Tax (WAPU)",
			"fieldtype": "Section Break",
			"insert_after": "eil_wapu_journal_entry",
			"depends_on": "eil_is_pemungut",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_is_pemungut",
			"label": "Government (Pemungut / WAPU)",
			"fieldtype": "Check",
			"insert_after": "eil_govt_section",
			"description": "The buyer deposits the PPN itself and withholds PPh 22. Defaults from the customer / the source order, and can be set on an invoice raised by hand.",
			# Set alongside the charges, which are themselves allow_on_submit.
			"allow_on_submit": 1,
		},
		{
			"fieldname": "eil_pemungut_set_by_hand",
			"label": "Who Pays The PPN Was Set By Accounting",
			"fieldtype": "Check",
			"insert_after": "eil_is_pemungut",
			"read_only": 1,
			"hidden": 1,
			"print_hide": 1,
			"description": "Accounting decided for this document; the customer's setting no longer does. Same name on the order and the invoice, so the order's answer is carried over.",
		},
		{
			# The PPN row the buyer pays, taken out of Taxes and Charges so it is not
			# counted: with its place, so it can be shown there and put back there.
			"fieldname": "eil_collected_rows",
			"label": "PPN Row Paid By The Buyer",
			"fieldtype": "Long Text",
			"insert_after": "eil_pemungut_set_by_hand",
			"read_only": 1,
			"hidden": 1,
			"print_hide": 1,
		},
		{
			"fieldname": "eil_govt_charges",
			"label": "Government Tax Charges",
			"fieldtype": "Table",
			"options": "EIL Govt Tax Charge",
			"insert_after": "eil_collected_rows",
			"depends_on": "eil_is_pemungut",
			# The withheld PPh 22 is often only known exactly when the bukti potong
			# arrives, which is after the invoice is submitted. Editing is therefore
			# allowed post-submit, but only through update_invoice_govt_charges,
			# which re-posts the reclassification entry so the ledger cannot drift
			# away from this table.
			"allow_on_submit": 1,
			"description": "Populated from the template, then editable per invoice. A row with a rate recomputes its amount from the net total; a row with no rate keeps the amount you type. Carved out of the receivable by the reclassification entry, never added to the totals.",
		},
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "tax_id",
			"description": "Registered name for the Faktur Pajak on THIS document. Blank = the Customer's Tax Name, else the Customer Name.",
		},
		{
			"fieldname": "eil_tax_address",
			"label": "Tax Address (Alamat NPWP)",
			"fieldtype": "Small Text",
			"insert_after": "eil_tax_name",
			"description": "Registered address for the Faktur Pajak on THIS document. Blank = the Customer's Tax Address, else the billing address.",
		},
		# The faktur made out to another party than the invoice's customer: the
		# hospital whose NPWP a doctor's purchase is reported under, the person
		# whose NIK goes on it. The customer still owes the money; only the buyer
		# identity on THIS faktur changes. erpbio_general copies the party's
		# identity onto the fields above; _buyer_bits reads its NITKU and email.
		{
			"fieldname": "eil_buyer_customer",
			"label": "Faktur To (Other Party)",
			"fieldtype": "Link",
			"options": "Customer",
			"ignore_user_permissions": 1,
			"insert_after": "eil_tax_address",
			"description": "Blank = the customer. Set only when this document's faktur goes to someone else; the customer still owes the amount.",
		},
	],
	# Government (pemungut/WAPU) sales. The flag travels with the document so a
	# sales user only ever answers "is this a government customer?"; the charges
	# themselves are derived on the invoice from Indonesia Tax Settings.
	"Sales Order": [
		{
			"fieldname": "eil_is_pemungut",
			"label": "Government (Pemungut / WAPU)",
			"fieldtype": "Check",
			"insert_after": "taxes_and_charges",
			"description": "The buyer deposits the PPN itself and withholds PPh 22. Defaults from the customer; the accountant applies the actual charges on the invoice.",
			# an order posts no tax: accounting may change it until its first invoice
			"allow_on_submit": 1,
		},
		{
			"fieldname": "eil_pemungut_set_by_hand",
			"label": "Who Pays The PPN Was Set By Accounting",
			"fieldtype": "Check",
			"insert_after": "eil_is_pemungut",
			"read_only": 1,
			"hidden": 1,
			"print_hide": 1,
			"allow_on_submit": 1,
			"description": "Accounting decided for this document; the customer's setting no longer does. Same name on the order and the invoice, so the order's answer is carried over.",
		},
		# Same two fields as on the invoice, same fieldnames on purpose:
		# get_mapped_doc copies by name, so an identity captured when the order
		# was taken rides onto the invoice with no code.
		{
			"fieldname": "eil_id_type",
			"label": "Buyer ID Type",
			"fieldtype": "Select",
			"options": "\nTIN\nNIK\nPassport\nOther",
			"insert_after": "tax_id",
			"description": "Blank = take the Customer's. TIN = NPWP. The number itself is the Tax ID above.",
		},
		{
			"fieldname": "eil_document_number",
			"label": "Buyer Document Number",
			"fieldtype": "Data",
			"insert_after": "eil_id_type",
			"depends_on": "eval:['Passport','Other'].includes(doc.eil_id_type)",
		},
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "tax_id",
			"description": "Registered name for the Faktur Pajak on THIS document. Blank = the Customer's Tax Name, else the Customer Name.",
		},
		# The faktur made out to another party than the invoice's customer: the
		# hospital whose NPWP a doctor's purchase is reported under, the person
		# whose NIK goes on it. The customer still owes the money; only the buyer
		# identity on THIS faktur changes. erpbio_general copies the party's
		# identity onto the fields above; _buyer_bits reads its NITKU and email.
		{
			"fieldname": "eil_buyer_customer",
			"label": "Faktur To (Other Party)",
			"fieldtype": "Link",
			"options": "Customer",
			"ignore_user_permissions": 1,
			"insert_after": "eil_tax_name",
			"description": "Blank = the customer. Set only when this document's faktur goes to someone else; the customer still owes the amount.",
		},
	],
	# The government treatment lives on the SAME master the sales team already
	# picks. A template that charges PPN 12% carries the 12% government variant
	# beside it, so the rate a customer was quoted and the rate on their faktur
	# cannot drift apart — which they could when the two were separate masters.
	"Sales Taxes and Charges Template": [
		{
			"fieldname": "eil_govt_section",
			"label": "Government (Pemungut / WAPU)",
			"fieldtype": "Section Break",
			"insert_after": "taxes",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_govt_charges",
			"label": "Government Tax Charges",
			"fieldtype": "Table",
			"options": "EIL Govt Tax Charge",
			"insert_after": "eil_govt_section",
			"description": "Applied instead of the output VAT above when the buyer is a government treasurer (pemungut/WAPU). The PPN row should carry the same rate as the output-VAT row in this template. Other charges here — freight, handling — are unaffected and still apply.",
		},
	],
	# ---------------------------------------------------------------- PPh 21
	# Employee income tax. The employee carries the identity the calculation needs;
	# the salary component carries how each pay element is treated.
	"Employee": [
		{
			"fieldname": "eil_pph21_section",
			"label": "Indonesia Tax (PPh 21)",
			"fieldtype": "Section Break",
			"insert_after": "salary_mode",
			"collapsible": 1,
		},
		{
			"fieldname": "eil_ptkp_status",
			"label": "PTKP Status",
			"fieldtype": "Select",
			"options": "\nTK/0\nTK/1\nTK/2\nTK/3\nK/0\nK/1\nK/2\nK/3",
			"insert_after": "eil_pph21_section",
			"description": "Marital status and dependants at the start of the tax year. "
			"TK = tidak kawin, K = kawin; the digit is the number of dependants. "
			"Decides both the PTKP allowance and the TER category.",
		},
		{
			"fieldname": "eil_ter_category",
			"label": "TER Category",
			"fieldtype": "Data",
			"read_only": 1,
			"insert_after": "eil_ptkp_status",
			"description": "Derived from the PTKP status, as PMK 168 maps it.",
		},
		{
			"fieldname": "eil_pph21_scheme",
			"label": "PPh 21 Scheme",
			"fieldtype": "Select",
			"options": "Permanent\nNon-permanent\nExpatriate\nPensioner",
			"default": "Permanent",
			"insert_after": "eil_ter_category",
			"description": "Only Permanent (pegawai tetap) is calculated today; the others "
			"throw rather than borrow the wrong scheme's arithmetic.",
		},
		{
			"fieldname": "eil_pph21_col",
			"fieldtype": "Column Break",
			"insert_after": "eil_pph21_scheme",
		},
		{
			"fieldname": "eil_npwp",
			"label": "NPWP",
			"fieldtype": "Data",
			"insert_after": "eil_pph21_col",
		},
		{
			"fieldname": "eil_nik",
			"label": "NIK",
			"fieldtype": "Data",
			"insert_after": "eil_npwp",
			"description": "Now serves as the NPWP for individuals.",
		},
	],
	"Salary Component": [
		{
			"fieldname": "eil_pph21_treatment",
			"label": "PPh 21 Treatment",
			"fieldtype": "Select",
			"options": "\nGaji\nTeratur\nTidak Teratur\nNatura\nPremi Pemberi Kerja\nIuran Pensiun\nZakat\nExcluded",
			"insert_after": "statistical_component",
			"description": "How the annual calculation treats this component. Gaji = basic salary or "
			"periodic pension; Teratur = other regular pay (allowances, overtime); Tidak Teratur = "
			"bonus, THR, tantiem, gratifikasi; Natura = benefits in kind; Iuran Pensiun and Zakat are "
			"deductions; Excluded is left out entirely. Blank means earnings count as Teratur and "
			"deductions are ignored. Gaji and Teratur are taxed identically — they differ only in "
			"which line of the annual certificate they print on.",
		},
	],
	"Quotation": [
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "tax_id",
			"description": "Registered name for the Faktur Pajak on THIS document. Blank = the Customer's Tax Name, else the Customer Name.",
		},
	],
	"Delivery Note": [
		{
			"fieldname": "eil_tax_name",
			"label": "Tax Name (Nama Wajib Pajak)",
			"fieldtype": "Data",
			"insert_after": "tax_id",
			"description": "Registered name for the Faktur Pajak on THIS document. Blank = the Customer's Tax Name, else the Customer Name.",
		},
	],
}

# The nine standard DJP transaction codes. Stable since the e-Faktur era and
# carried into Coretax; descriptions are the official short labels.
TRANSACTION_CODES = [
	("01", "Kepada pihak yang bukan pemungut PPN (penyerahan normal)"),
	("02", "Kepada pemungut bendaharawan / instansi pemerintah"),
	("03", "Kepada pemungut PPN lainnya (selain instansi pemerintah)"),
	("04", "DPP nilai lain (Pasal 8A ayat 1)"),
	("05", "Besaran tertentu (Pasal 9A ayat 1)"),
	("06", "Penyerahan lainnya"),
	("07", "Penyerahan yang PPN-nya tidak dipungut"),
	("08", "Penyerahan yang PPN-nya dibebaskan"),
	("09", "Penyerahan aktiva (Pasal 16D)"),
]


def setup_eil():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
	seed_transaction_codes()
	seed_settings_defaults()
	seed_tax_user_role()
	seed_pph21_rates()
	seed_pph21_print_formats()


def seed_pph21_rates():
	"""Load the statutory PPh 21 rate tables shipped with the app.

	Runs on every migrate rather than as a one-shot patch: it is additive and
	idempotent, so it self-heals if the tables are missing, and it cannot end up
	recorded as "already executed" while having done nothing.
	"""
	if not frappe.db.exists("DocType", "EIL TER Bracket") or not frappe.db.exists("DocType", "EIL PPh 21 Rate Set"):
		return  # first install: model sync has not created the doctypes yet
	from erpbio_indonesia_localization.pph21.rate_sets import adopt_unlinked_rows
	from erpbio_indonesia_localization.pph21.rates_loader import load_rates

	# Rows loaded before rate sets existed join a set first -- Verified if the
	# site had ticked the old site-wide flag -- so the loader below finds the
	# shipped fixture's set already there and verified, and leaves it alone.
	adopt_unlinked_rows()
	load_rates()


def seed_pph21_print_formats():
	if not frappe.db.exists("DocType", "EIL Bukti Potong A1"):
		return
	from erpbio_indonesia_localization.pph21.bpa1_print_format import seed_print_format

	seed_print_format()
	seed_pph21_component()


def seed_pph21_component():
	"""The deduction row this app writes.

	Deliberately NOT flagged variable_based_on_taxable_salary: that hands the
	calculation to HRMS's annualised slab engine, which cannot express TER. It is
	also not prorated for unpaid days — a month's tax follows that month's gross,
	which already reflects any unpaid days.
	"""
	if not frappe.db.exists("DocType", "Salary Component"):
		return
	if not frappe.db.exists("Salary Component", "PPh 21"):
		frappe.get_doc(
			{
				"doctype": "Salary Component",
				"salary_component": "PPh 21",
				"salary_component_abbr": "PPh21",
				"type": "Deduction",
				"depends_on_payment_days": 0,
				"variable_based_on_taxable_salary": 0,
				"description": "Employee income tax withheld under PP 58/2023. The amount is "
				"computed by erpbio_indonesia_localization; do not set a formula.",
			}
		).insert(ignore_permissions=True)

	settings = frappe.get_single("EIL PPh 21 Settings")
	if not settings.pph21_component and frappe.db.exists("Salary Component", "PPh 21"):
		settings.pph21_component = "PPh 21"
		settings.flags.ignore_permissions = True
		settings.save()


def seed_transaction_codes():
	for code, description in TRANSACTION_CODES:
		if not frappe.db.exists("Coretax Transaction Code", code):
			frappe.get_doc(
				{
					"doctype": "Coretax Transaction Code",
					"code": code,
					"description": description,
				}
			).insert(ignore_permissions=True)


def seed_settings_defaults():
	settings = frappe.get_single("Indonesia Tax Settings")
	changed = False
	if not settings.default_transaction_code and frappe.db.exists("Coretax Transaction Code", "01"):
		settings.default_transaction_code = "01"
		changed = True
	# A single's field default never reaches a record that already exists.
	if (
		settings.meta.has_field("pemungut_transaction_code")
		and not settings.get("pemungut_transaction_code")
		and frappe.db.exists("Coretax Transaction Code", "02")
	):
		settings.pemungut_transaction_code = "02"
		changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.save()


TAX_USER_ROLE = "Tax User"
# What the tax books are drawn from: a tax user reads the invoices and the
# parties' identities without holding the accounting or sales roles (T-012).
# Writes stay in the tax app's own field-restricted endpoints.
TAX_USER_READS = ("Sales Invoice", "Purchase Invoice", "Customer", "Supplier")


def seed_tax_user_role():
	"""The Tax User role, and its read on the documents the tax books list.

	The tax doctypes carry their own Tax User permissions; these four are
	ERPNext's, so they get a Custom DocPerm row -- added once, never widened on
	a later migrate, so an administrator who narrows it keeps the change."""
	if not frappe.db.exists("Role", TAX_USER_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": TAX_USER_ROLE, "desk_access": 1}).insert(ignore_permissions=True)
	from frappe.permissions import add_permission, update_permission_property

	for doctype in TAX_USER_READS:
		if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": TAX_USER_ROLE, "permlevel": 0}):
			continue
		add_permission(doctype, TAX_USER_ROLE, 0)
		for ptype in ("report", "print", "export"):
			update_permission_property(doctype, TAX_USER_ROLE, 0, ptype, 1, validate=False)
