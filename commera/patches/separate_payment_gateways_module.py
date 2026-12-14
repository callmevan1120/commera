import frappe
from frappe.model.rename_doc import get_link_fields, update_link_field_values

from commera.patches.move_bwh_payments_into_commera import MODULE


def execute():
	old_module = "Payment Gateways"
	if frappe.db.get_value("Module Def", old_module, "app_name") != "commera":
		return

	if not frappe.db.exists("Module Def", MODULE):
		frappe.get_doc(
			{"doctype": "Module Def", "module_name": MODULE, "app_name": "commera"}
		).insert(ignore_permissions=True)

	update_link_field_values(get_link_fields("Module Def"), old_module, MODULE, "Module Def")
	frappe.db.delete("Module Def", old_module)
