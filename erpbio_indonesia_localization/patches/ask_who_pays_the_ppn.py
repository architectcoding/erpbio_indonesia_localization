"""The customer's tick box "Government (Pemungut / WAPU)" becomes the question "Who pays the PPN?".
A ticked customer is a government treasurer; everybody else follows the customer group, as before."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from erpbio_indonesia_localization.setup.install import CUSTOM_FIELDS


def execute():
	# the fields otherwise arrive after the patches, with after_migrate
	create_custom_fields({dt: CUSTOM_FIELDS[dt] for dt in ("Customer", "Sales Order", "Sales Invoice")}, ignore_validate=True)
	for name in frappe.get_all(
		"Customer", filters={"eil_is_pemungut": 1, "eil_ppn_collector": ["is", "not set"]}, pluck="name"
	):
		frappe.db.set_value("Customer", name, "eil_ppn_collector", "Government treasurer", update_modified=False)
