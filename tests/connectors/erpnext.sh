# Sourced by trial.sh: the first-run questions of ERPNext, and access for the connector.
run() { docker compose exec -T erpnext bench --site acme.localhost execute "$@"; }
year=$(($(date +%Y) - ($(date +%-m) < 7))) # the business year in Pakistan starts in July
run frappe.desk.page.setup_wizard.setup_wizard.setup_complete --kwargs "{'args': {
  'language': 'English', 'country': 'Pakistan', 'timezone': 'Asia/Karachi', 'currency': 'PKR',
  'company_name': 'Acme', 'company_abbr': 'A', 'chart_of_accounts': 'Standard',
  'fy_start_date': '$year-07-01', 'fy_end_date': '$((year + 1))-06-30'}}"
export ERPNEXT_SECRET ERPNEXT_KEY
ERPNEXT_SECRET=$(run frappe.core.doctype.user.user.generate_keys --args "['Administrator']" | sed -nE 's/.*"api_secret": "([^"]+)".*/\1/p')
ERPNEXT_KEY=$(run frappe.db.get_value --args "['User', 'Administrator', 'api_key']" | tr -dc '0-9a-z')
