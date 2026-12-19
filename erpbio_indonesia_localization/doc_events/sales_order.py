# Sales Order — carry the government (pemungut/WAPU) fact forward.
#
# A sales user shouldn't have to know about bendahara VAT mechanics; whether a
# buyer is a government treasurer is a property of the customer, not a decision
# taken per order. So the flag is derived here and travels with the document:
#
#     Customer (flag, or a group listed in Indonesia Tax Settings)
#         -> Sales Order.eil_is_pemungut
#             -> Sales Invoice.eil_is_pemungut  (same fieldname, so ERPNext's
#                own order-to-invoice mapping carries it)
#
# The invoice then materialises the actual charges from a template. Nothing here
# touches totals or GL — it only records what kind of buyer this is.

import frappe
from frappe import _
from frappe.utils import cint

BY_HAND = "eil_pemungut_set_by_hand"
COLLECTOR = "eil_ppn_collector"
WE_COLLECT = "We collect"
TREASURER = "Government treasurer"
OTHER = "Other collector"
# who may say, on one document, that the buyer pays the PPN or does not
SWITCH_ROLES = {"Accounts Manager", "Accounts User", "System Manager"}


def may_switch(user=None):
	return bool(SWITCH_ROLES & set(frappe.get_roles(user)))


def guard_switch(doc):
	"""Only accounting changes who pays the PPN on a saved document. Jobs, mappers and system
	writes pass, as does a change of customer, which settles the question anew."""
	if doc.is_new() or doc.flags.ignore_permissions or not getattr(frappe.local, "request", None) or may_switch():
		return
	stored = frappe.db.get_value(doc.doctype, doc.name, ["eil_is_pemungut", "customer"], as_dict=True)
	if stored and stored.customer == doc.customer and cint(stored.eil_is_pemungut) != cint(doc.get("eil_is_pemungut")):
		frappe.throw(_("Only accounting can change who pays the PPN."), frappe.PermissionError)


def before_validate(doc, method=None):
	if not doc.get("customer"):
		return
	guard_switch(doc)
	if doc.is_new():
		if cint(doc.get(BY_HAND)):
			return
		# Fresh order: derive from the buyer, but never clear a box someone ticked
		# by hand (a non-government buyer can still be a pemungut in practice).
		if not doc.get("eil_is_pemungut") and is_pemungut_customer(doc.customer):
			doc.eil_is_pemungut = 1
		return
	# Existing order: re-derive ONLY when the customer itself changed, because the
	# stored flag then describes the previous buyer. Deriving on every save would
	# silently undo a user who deliberately UNticked the box — an unticked box and
	# an untouched one are indistinguishable once stored.
	if frappe.db.get_value("Sales Order", doc.name, "customer") == doc.customer:
		return
	doc.eil_is_pemungut = 1 if is_pemungut_customer(doc.customer) else 0
	doc.set(BY_HAND, 0)


def is_pemungut_customer(customer):
	"""Whether this buyer pays the PPN to the state itself."""
	return who_pays(customer)[0]


def collector_code(customer):
	"""The faktur code a sale to this tax collector is filed under: 03 for a collector that is
	not a government body, else the site's code for a treasurer (02)."""
	from erpbio_indonesia_localization.doc_events.sales_invoice import pemungut_transaction_code

	return "03" if who_pays(customer)[1] == OTHER else pemungut_transaction_code()


def who_pays(customer):
	"""(the buyer pays, its own answer). The customer's own answer wins, "We collect" included:
	a doctor buying privately whose record sits in a government group. Without one the
	customer group decides. The group list is configuration rather than a hardcoded name, so
	renames, translations and BUMN-style groups don't quietly break the rule."""
	if not customer:
		return False, ""
	own = [COLLECTOR] if frappe.get_meta("Customer").has_field(COLLECTOR) else []
	row = frappe.db.get_value("Customer", customer, ["eil_is_pemungut", "customer_group", *own], as_dict=True)
	if not row:
		return False, ""
	answer = row.get(COLLECTOR) or ""
	if answer:
		return answer != WE_COLLECT, answer
	if row.get("eil_is_pemungut"):  # ticked before there was a question
		return True, TREASURER
	return group_pays(row.get("customer_group")), ""


def group_pays(customer_group):
	if not customer_group:
		return False
	groups = frappe.get_all(
		"EIL Pemungut Customer Group",
		filters={"parenttype": "Indonesia Tax Settings"},
		pluck="customer_group",
	)
	return customer_group in set(groups)


def order_answer(doc):
	"""(flag, set by hand) an invoice takes from its orders, or None to ask the customer. An
	order speaks when accounting decided on it, or when a down payment was already invoiced by
	it: the final invoice must treat the PPN the way that one did."""
	orders = {i.get("sales_order") for i in doc.get("items") or [] if i.get("sales_order")}
	if not orders or not frappe.get_meta("Sales Order").has_field(BY_HAND):
		return None
	rows = frappe.get_all(
		"Sales Order", filters={"name": ["in", list(orders)]}, fields=["name", "customer", "eil_is_pemungut", BY_HAND]
	)
	billed = set()
	if frappe.db.table_exists("Partial Invoice"):
		billed = set(frappe.get_all(
			"Partial Invoice", filters={"sales_order": ["in", list(orders)], "docstatus": 1}, pluck="sales_order"
		))
	answers = {
		(cint(r.eil_is_pemungut), cint(r.get(BY_HAND)))
		for r in rows if r.customer == doc.customer and (cint(r.get(BY_HAND)) or r.name in billed)
	}
	flags = {flag for flag, _hand in answers}
	if len(flags) != 1:
		return None
	return flags.pop(), max(hand for _flag, hand in answers)
