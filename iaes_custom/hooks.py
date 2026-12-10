app_name = "iaes_custom"
app_title = "IAES Custom"
app_publisher = "Alex"
app_description = "Custom filters for IAES"
app_email = "alex@iaestz.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "iaes_custom",
# 		"logo": "/assets/iaes_custom/logo.png",
# 		"title": "IAES Custom",
# 		"route": "/iaes_custom",
# 		"has_permission": "iaes_custom.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/iaes_custom/css/iaes_custom.css"
# app_include_js = "/assets/iaes_custom/js/iaes_custom.js"

# include js, css files in header of web template
# web_include_css = "/assets/iaes_custom/css/iaes_custom.css"
# web_include_js = "/assets/iaes_custom/js/iaes_custom.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "iaes_custom/public/scss/website"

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
# app_include_icons = "iaes_custom/public/icons.svg"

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

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "iaes_custom.utils.jinja_methods",
# 	"filters": "iaes_custom.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "iaes_custom.install.before_install"
# after_install = "iaes_custom.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "iaes_custom.uninstall.before_uninstall"
# after_uninstall = "iaes_custom.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "iaes_custom.utils.before_app_install"
# after_app_install = "iaes_custom.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "iaes_custom.utils.before_app_uninstall"
# after_app_uninstall = "iaes_custom.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "iaes_custom.notifications.get_notification_config"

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

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
    "Purchase Invoice": {
        "on_submit": "iaes_custom.iaes_custom.hooks_pinv_task.on_pinv_submit",
        "on_cancel":  "iaes_custom.iaes_custom.hooks_pinv_task.on_pinv_cancel",
    },
    # Import Costing: let a Quotation made from a Costing Sheet be cancelled
    "Quotation": {
        "on_cancel": "iaes_custom.import_costing.quotation.on_cancel",
    },
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"iaes_custom.tasks.all"
# 	],
# 	"daily": [
# 		"iaes_custom.tasks.daily"
# 	],
# 	"hourly": [
# 		"iaes_custom.tasks.hourly"
# 	],
# 	"weekly": [
# 		"iaes_custom.tasks.weekly"
# 	],
# 	"monthly": [
# 		"iaes_custom.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "iaes_custom.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "iaes_custom.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "iaes_custom.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["iaes_custom.utils.before_request"]
# after_request = ["iaes_custom.utils.after_request"]

# Job Events
# ----------
# before_job = ["iaes_custom.utils.before_job"]
# after_job = ["iaes_custom.utils.after_job"]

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
# 	"iaes_custom.auth.validate"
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



fixtures = [
    {"doctype": "Report", "filters": [["report_name", "=", "Project Financial Report"]]},
    {"dt": "Custom Field", "filters": [["module", "=", "IAES Custom"]]},
    {"dt": "Client Script", "filters": [["module", "=", "IAES Custom"]]},
]

app_include_js = [
    "/assets/iaes_custom/js/filter_v5.js",
    "/assets/iaes_custom/js/iaes_listview_utils.js?v=8",
]

doctype_js = {
    "Payment Entry": "public/js/payment_entry_pull_by_id.js",
    # Visit Management: "Create > Visit" buttons
    "Customer": "public/js/customer_visit_button.js",
    "Lead": "public/js/lead_visit_button.js",
    # Import Costing: "Create > Costing Sheet"
    "Opportunity": "public/js/opportunity_costing_button.js",
    # Import Costing: refresh a draft Quotation from its Costing Sheet
    "Quotation": "public/js/quotation_costing.js",
    # Import Costing: no default VAT row on a new Supplier Quotation
    "Supplier Quotation": "public/js/supplier_quotation_no_default_vat.js",
}


# Visit Management module
# -----------------------
# Scheduled jobs, Customer/Lead dashboard sections, and idempotent
# dashboard/card setup. All plain Python inside this app - no Server
# Script records, so everything works unchanged on Frappe Cloud.

scheduler_events = {
    "cron": {
        # 06:30 daily - refresh overdue flags, remind assignees of today's visits
        "30 6 * * *": [
            "iaes_custom.visit_management.tasks.flag_overdue_visits",
            "iaes_custom.visit_management.tasks.send_visit_reminders",
        ],
        # 07:00 daily - overdue digest to the sales manager
        "0 7 * * *": [
            "iaes_custom.visit_management.tasks.send_overdue_digest",
        ],
        # 08:00 Mondays - weekly performance summary
        "0 8 * * 1": [
            "iaes_custom.visit_management.tasks.send_weekly_performance_digest",
        ],
    }
}

override_doctype_dashboards = {
    "Customer": "iaes_custom.visit_management.dashboards.get_customer_dashboard_data",
    "Lead": "iaes_custom.visit_management.dashboards.get_lead_dashboard_data",
    # Import Costing: Costing Sheet on the Opportunity's Connections tab
    "Opportunity": "iaes_custom.import_costing.dashboards.get_opportunity_dashboard_data",
    # Import Costing: Costing Sheet on the Quotation's Connections tab
    "Quotation": "iaes_custom.import_costing.dashboards.get_quotation_dashboard_data",
}

after_install = [
    "iaes_custom.visit_management.setup.after_install",
    "iaes_custom.import_costing.setup.after_install",
]
after_migrate = [
    "iaes_custom.visit_management.setup.after_migrate",
    "iaes_custom.import_costing.setup.after_migrate",
]


# ── ZKTeco biometric device (ADMS push) ──────────────────────────────────
# MB360 Plus posts to a fixed path /iclock/cdata which cannot be changed
# on the device. This rule maps that path onto www/iclock.py.
website_route_rules = [
    {"from_route": "/iclock/<path:iclock_path>", "to_route": "iclock"},
]

# ZKTeco device traffic — intercept /iclock/* before template resolution
page_renderer = ["iaes_custom.iclock_renderer.IClockRenderer"]
