# Customer — "Who pays the PPN?" is one question with four answers (owner, 20 Dec 2026). The old
# tick box stays as its shadow, so lists, filters and reports that read it keep working.

from frappe.utils import cint

from erpbio_indonesia_localization.doc_events.sales_order import COLLECTOR, OTHER, TREASURER


def before_validate(doc, method=None):
	if not doc.meta.has_field(COLLECTOR):
		return
	before = doc.get_doc_before_save() if not doc.is_new() else None
	pays = doc.get(COLLECTOR) in (TREASURER, OTHER)
	asked = (doc.get(COLLECTOR) or "") != ((before.get(COLLECTOR) if before else "") or "")
	if asked or cint(doc.get("eil_is_pemungut")) == int(pays):
		doc.eil_is_pemungut = int(pays)
		return
	# the tick box itself was changed: an import, or a page that does not know the question
	if cint(doc.get("eil_is_pemungut")):
		doc.set(COLLECTOR, TREASURER)
	else:
		doc.set(COLLECTOR, "")
