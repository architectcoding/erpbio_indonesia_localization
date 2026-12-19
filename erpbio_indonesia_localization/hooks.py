app_name = "erpbio_indonesia_localization"
app_title = "ERPbio Indonesia Localization"
app_publisher = "Architect Coding"
app_description = "Indonesian tax localization (Coretax e-Faktur, PPN, PPh) for the ERPbio suite"
app_email = "jthenadi@gmail.com"
app_license = "mit"

# Apps
# ------------------

# hrms is required because pph21/salary_slip.py is wired in through HRMS's own
# regional_overrides extension point below -- that hook names an hrms.* dotted
# path, so the app cannot function without it.
#
# erpbio_general is deliberately NOT listed: everything in this app -- the
# doctypes, the Coretax export/import, WAPU, PPh 21 and the Desk reports --
# runs on bare ERPNext + HRMS. The /erpbio-tax SPA over it is erpbio_general's
# (its tax-frontend/, moved there 2026-09-23) and exists only where both apps
# are installed; api/tax.py is the API it calls.
required_apps = ["erpnext", "hrms"]

# Installation
# ------------
# Custom fields + seed data. Also re-run on every migrate so field updates
# ship with app updates (everything in setup_eil is idempotent).

after_install = "erpbio_indonesia_localization.setup.install.setup_eil"
after_migrate = "erpbio_indonesia_localization.setup.install.setup_eil"

# Document Events
# ---------------
# Observers only: they create/clean Bukti Potong tracking docs and never touch
# the Payment Entry itself or its GL. Both are fully try/except-guarded.

doc_events = {
	"File": {
		# A tax document attached to a Customer/Supplier from the Desk arrives with
		# attached_to_* set; the SPA path attaches after upload and reaches the same
		# reader through erpbio_general's `erpbio_files_attached` hook below.
		"after_insert": "erpbio_indonesia_localization.api.tax_ocr.on_file_after_insert",
		# A reading links its File, so without this a document that was ever read
		# could not be removed ("File is linked with Tax Document Reading"). Its own
		# module on purpose: a web worker still holding the old tax_ocr would not find
		# the function there and fail EVERY file removal until the restart.
		"on_trash": "erpbio_indonesia_localization.api.tax_document_files.on_file_trash",
	},
	"Payment Entry": {
		# WAPU/Bendahara: auto-clear Piutang PPN Bendahara on receipts against
		# pemungut invoices (negative deduction). See doc_events/payment_entry.py.
		"before_validate": "erpbio_indonesia_localization.doc_events.payment_entry.before_validate",
		"on_submit": "erpbio_indonesia_localization.doc_events.payment_entry.on_submit",
		"on_cancel": "erpbio_indonesia_localization.doc_events.payment_entry.on_cancel",
	},
	"Customer": {
		"before_validate": "erpbio_indonesia_localization.doc_events.customer.before_validate",
	},
	"Sales Order": {
		# Carry the government/pemungut fact from the customer onto the order, so
		# the invoice inherits it without a sales user knowing about WAPU.
		"before_validate": "erpbio_indonesia_localization.doc_events.sales_order.before_validate",
	},
	"Sales Taxes and Charges Template": {
		# The template carries its own government variant; keep the two rates
		# honest with each other. See doc_events/sales_taxes_and_charges_template.py.
		"validate": "erpbio_indonesia_localization.doc_events.sales_taxes_and_charges_template.validate",
	},
	"Employee": {
		# Keep the derived TER category in step with the PTKP status, so it is
		# visible on the form and usable in reports without recomputing.
		"validate": "erpbio_indonesia_localization.doc_events.employee.validate",
	},
	"Sales Invoice": {
		# WAPU/Bendahara: keep government-collected tax rows out of the invoice
		# totals, then carve them out of the receivable with their own entry.
		# See doc_events/sales_invoice.py.
		"before_validate": "erpbio_indonesia_localization.doc_events.sales_invoice.before_validate",
		"validate": "erpbio_indonesia_localization.doc_events.sales_invoice.validate",
		"on_submit": "erpbio_indonesia_localization.doc_events.sales_invoice.on_submit",
		"on_cancel": "erpbio_indonesia_localization.doc_events.sales_invoice.on_cancel",
	},
}

# PPh 21 (employee income tax) hooks into HRMS's regional extension point, which
# runs inside calculate_net_pay() before the totals are finalised. Scoped to an
# Indonesian company by HRMS's own region lookup, so it can never fire elsewhere.
regional_overrides = {
	"Indonesia": {
		"hrms.payroll.doctype.salary_slip.salary_slip.apply_regional_deductions": "erpbio_indonesia_localization.pph21.salary_slip.apply_pph21_deduction",
	},
}

# erpbio_general: files adopted onto a document by the SPAs (doctype, name, [File names]).
# Not a Frappe hook name -- a plain app-to-app hook read with frappe.get_hooks by
# erpbio_general.api.attachments.adopt_files; harmless where erpbio_general is absent.
erpbio_files_attached = ["erpbio_indonesia_localization.api.tax_ocr.on_files_attached"]
# erpbio_general: the Tax Identity card asks whether a tax-document reader exists here.
erpbio_tax_document_ocr = ["erpbio_indonesia_localization.api.tax_ocr.status"]
# erpbio_general: this app's settings join the one consolidated Settings page
# (api/core_settings.registry reads this), beside ERPbio's and ERPNext's own. Same
# kind of plain app-to-app hook as the two above -- inert without erpbio_general.
erpbio_core_settings = [
	{"doctype": "Indonesia Tax Settings", "label": "Indonesian Tax", "icon": "percent", "provider_app": "erpbio_indonesia_localization"},
	{"doctype": "EIL PPh 21 Settings", "label": "PPh 21", "icon": "users", "provider_app": "erpbio_indonesia_localization"},
]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "erpbio_indonesia_localization",
# 		"logo": "/assets/erpbio_indonesia_localization/logo.png",
# 		"title": "ERPbio Indonesia Localization",
# 		"route": "/erpbio_indonesia_localization",
# 		"has_permission": "erpbio_indonesia_localization.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/erpbio_indonesia_localization/css/erpbio_indonesia_localization.css"
# app_include_js = "/assets/erpbio_indonesia_localization/js/erpbio_indonesia_localization.js"

# include js, css files in header of web template
# web_include_css = "/assets/erpbio_indonesia_localization/css/erpbio_indonesia_localization.css"
# web_include_js = "/assets/erpbio_indonesia_localization/js/erpbio_indonesia_localization.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "erpbio_indonesia_localization/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "erpbio_indonesia_localization/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "erpbio_indonesia_localization.utils.jinja_methods",
# 	"filters": "erpbio_indonesia_localization.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "erpbio_indonesia_localization.install.before_install"
# after_install = "erpbio_indonesia_localization.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "erpbio_indonesia_localization.uninstall.before_uninstall"
# after_uninstall = "erpbio_indonesia_localization.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "erpbio_indonesia_localization.utils.before_app_install"
# after_app_install = "erpbio_indonesia_localization.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "erpbio_indonesia_localization.utils.before_app_uninstall"
# after_app_uninstall = "erpbio_indonesia_localization.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "erpbio_indonesia_localization.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "erpbio_indonesia_localization.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"erpbio_indonesia_localization.tasks.all"
# 	],
# 	"daily": [
# 		"erpbio_indonesia_localization.tasks.daily"
# 	],
# 	"hourly": [
# 		"erpbio_indonesia_localization.tasks.hourly"
# 	],
# 	"weekly": [
# 		"erpbio_indonesia_localization.tasks.weekly"
# 	],
# 	"monthly": [
# 		"erpbio_indonesia_localization.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "erpbio_indonesia_localization.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "erpbio_indonesia_localization.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "erpbio_indonesia_localization.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "erpbio_indonesia_localization.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["erpbio_indonesia_localization.utils.before_request"]
# after_request = ["erpbio_indonesia_localization.utils.after_request"]

# Job Events
# ----------
# before_job = ["erpbio_indonesia_localization.utils.before_job"]
# after_job = ["erpbio_indonesia_localization.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"erpbio_indonesia_localization.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

