app_name = 'ksa_compliance'
app_title = 'KSA Compliance'
app_publisher = 'LavaLoon'
app_description = 'KSA Compliance app for E-invoice'
app_email = 'info@lavaloon.com'
app_license = 'GNU Affero General Public License (v3)'
# required_apps = []

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/ksa_compliance/css/ksa_compliance.css"
app_include_js = 'ksa_compliance.bundle.js'
# include js, css files in header of web template
# web_include_css = "/assets/ksa_compliance/css/ksa_compliance.css"
# web_include_js = "/assets/ksa_compliance/js/ksa_compliance.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "ksa_compliance/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype": "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

doctype_js = {
    'Customer': 'public/js/customer.js',
    'Branch': 'public/js/branch.js',
    'Sales Invoice': 'public/js/sales_invoice.js',
    'Payment Entry': 'public/js/payment_entry.js',
}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "ksa_compliance/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# "Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
jinja = {
    'methods': [
        'ksa_compliance.jinja.get_zatca_phase_1_qr_for_invoice',
        'ksa_compliance.invoice.charges_beside_vat',
        'frappe.utils.data.rounded',
        'ksa_compliance.jinja.get_phase_2_print_format_details',
        'ksa_compliance.jinja.get_item_wise_tax_details',
        'ksa_compliance.output_models.charges.declared_charges',
    ],
}

# Installation
# ------------

# before_install = "ksa_compliance.install.before_install"
after_install = 'ksa_compliance.setup.after_install'

# Uninstallation
# ------------

# before_uninstall = "ksa_compliance.uninstall.before_uninstall"
# after_uninstall = "ksa_compliance.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "ksa_compliance.utils.before_app_install"
# after_app_install = "ksa_compliance.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "ksa_compliance.utils.before_app_uninstall"
# after_app_uninstall = "ksa_compliance.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "ksa_compliance.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# "Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# "Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# "ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# "*": {
# "on_update": "method",
# "on_cancel": "method",
# "on_trash": "method"
# }
# }

doc_events = {
    'Sales Invoice': {
        'before_submit': [
            'ksa_compliance.openings.refuse_tax_rows',
            'ksa_compliance.return_reason.require_on_invoice',
        ],
        'on_submit': 'ksa_compliance.standard_doctypes.sales_invoice.create_sales_invoice_additional_fields_doctype',
        'validate': 'ksa_compliance.standard_doctypes.sales_invoice.validate_sales_invoice',
        'before_cancel': 'ksa_compliance.standard_doctypes.sales_invoice.prevent_cancellation_of_sales_invoice',
    },
    'POS Invoice': {
        'before_submit': [
            'ksa_compliance.openings.refuse_tax_rows',
            'ksa_compliance.return_reason.require_on_invoice',
        ],
        'on_submit': 'ksa_compliance.standard_doctypes.sales_invoice.create_sales_invoice_additional_fields_doctype',
        'validate': 'ksa_compliance.standard_doctypes.sales_invoice.validate_sales_invoice',
        'before_cancel': 'ksa_compliance.standard_doctypes.sales_invoice.prevent_cancellation_of_sales_invoice',
    },
    'Delivery Note': {
        'before_submit': 'ksa_compliance.return_reason.require_on_delivery_note',
    },
    'Payment Entry': {
        'validate': 'ksa_compliance.standard_doctypes.payment_entry.payment_entry.validate_payment_entry',
        'on_submit': 'ksa_compliance.standard_doctypes.payment_entry.payment_entry.create_prepayment_invoice_additional_fields_doctype',
        'before_cancel': 'ksa_compliance.standard_doctypes.payment_entry.payment_entry.prevent_cancellation_of_prepayment_invoice',
    },
    'Branch': {
        'validate': 'ksa_compliance.standard_doctypes.branch.validate_branch',
    },
    # New credentials (onboarding, a production CSID, a renewal, a corrected secret) end a refused sender's back-off
    # (validate flags them while a new secret is still plain text; Frappe masks Password fields before on_update)
    'ZATCA Business Settings': {
        'validate': 'ksa_compliance.zatca_sending.flag_new_credentials',
        'on_update': 'ksa_compliance.zatca_sending.clear_backoff_on_new_credentials',
    },
    'ZATCA EGS': {
        'validate': 'ksa_compliance.zatca_sending.flag_new_credentials',
        'on_update': 'ksa_compliance.zatca_sending.clear_backoff_on_new_credentials',
    },
}

# Scheduled Tasks
# ---------------

scheduler_events = {
    'hourly_long': ['ksa_compliance.background_jobs.sync_e_invoices'],
    'cron': {
        # Cheap check that starts a company's run when its set time or 24 hours have come
        '*/5 * * * *': ['ksa_compliance.zatca_sending.dispatch_scheduled_sending'],
        # Alert before ZATCA's 24 hour reporting limit for simplified invoices
        '*/30 * * * *': ['ksa_compliance.zatca_sending.alert_near_reporting_limit'],
        # Alert on a standard (B2B) tax invoice ZATCA has not cleared an hour after its issue (once per invoice)
        '*/10 * * * *': ['ksa_compliance.zatca_sending.alert_uncleared_standard'],
    },
}
# "all": [
# "ksa_compliance.tasks.all"
# ],
# "daily": [
# "ksa_compliance.tasks.daily"
# ],
# "hourly": [
# "ksa_compliance.tasks.hourly"
# ],
# "weekly": [
# "ksa_compliance.tasks.weekly"
# ],
# "monthly": [
# "ksa_compliance.tasks.monthly"
# ],
# }

# Testing
# -------

# before_tests = "ksa_compliance.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# "frappe.desk.doctype.event.event.get_events": "ksa_compliance.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# "Task": "ksa_compliance.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["ksa_compliance.utils.before_request"]
# after_request = ["ksa_compliance.utils.after_request"]

# Job Events
# ----------
# before_job = ["ksa_compliance.utils.before_job"]
# after_job = ["ksa_compliance.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# {
# "doctype": "{doctype_1}",
# "filter_by": "{filter_by}",
# "redact_fields": ["{field_1}", "{field_2}"],
# "partial": 1,
# },
# {
# "doctype": "{doctype_2}",
# "filter_by": "{filter_by}",
# "partial": 1,
# },
# {
# "doctype": "{doctype_3}",
# "strict": False,
# },
# {
# "doctype": "{doctype_4}"
# }
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# "ksa_compliance.auth.validate"
# ]

# fixtures = [
# ]

# Auto generate type annotations for doctypes
# Reference: https://github.com/frappe/frappe/pull/21776
export_python_type_annotations = True

# Which ZATCA unit signs an invoice (ksa_compliance/zatca_unit.py, K1). Another app may answer for the invoices it
# knows (zerone_business: a till bound to a unit) by declaring
#   zatca_unit_for_invoice = ['<app>.<module>.<fn>']
# fn(invoice) gets the Sales Invoice, POS Invoice or Payment Entry (at validate, possibly not saved yet) and returns the
# name of an Active ZATCA Business Settings of the invoice's company, or None to leave it to the company's default unit.
# The last app's answer wins. It is asked only before the invoice is prepared: the unit is then stored on the additional
# fields and never asked again (one prepared before K1 stays the company's), and a credit note takes its original's.
# ksa_compliance declares none itself.
# Who may move a company's default unit (zatca_unit.set_default_unit), or pass it to the replacement of its revoked
# default beside another Active unit: an app declares
#   zatca_may_move_default_unit = ['<app>.<module>.<fn>']
# fn() -> bool for the session (zerone_business: the platform owner only). Any yes allows; with none declared, nobody may.

# A charge that a Phase 2 invoice's XML declares prints before the VAT on zerone_print's papers too (D-20261224-904)
zerone_print_declared_charges = ['ksa_compliance.output_models.charges.declared_charges']

# Every table ksa_compliance defines changes only through its document (ZR-2187, ZerOne): the buyer's IDs on a Customer
# (custom_additional_ids: the CR zerone_business checks, the IDs ZATCA's XML and the print read), the seller's IDs on a
# Branch and on ZATCA Business Settings, the additional fields' buyer IDs and a return's references on a Sales Invoice.
# Their rules live in the document's validate and doc events, which a row written on its own (REST on the child DocType,
# frappe.client.save, bulk delete) skipped. zerone_tenant's fleet-wide row guard (child_rows.py) refuses any standalone
# write of a table listed here, whatever its document's docstatus; the document's own save, frappe.client's insert,
# delete and set_value of a row (through the document) and frappe.db.set_value are untouched. Without zerone_tenant the
# list does nothing. tests/test_zerone_rows_through_parent.py fails when a new table is not listed.
zerone_rows_through_parent = [
    'Additional Buyer IDs',
    'Additional Seller IDs',
    'ZATCA Return Against Reference',
]
