from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

from commera.core import get_commera_site_config, get_session_frc_customer
from commera.utils import get_available_stocks

SOURCE_FIELD = "custom_commera_frc_source_warehouse"
AUTO_SOURCE = "auto"


class SourceWarehouseError(frappe.ValidationError):
	pass


def get_frc_source_warehouses() -> tuple[str, ...]:
	configured = get_commera_site_config("commera_frc_checkout_warehouses")
	if not isinstance(configured, list) or not configured or not get_session_frc_customer():
		return ()
	company = frappe.get_cached_value("Commera Settings", "Commera Settings", "company")
	eligible = set(
		frappe.get_all(
			"Warehouse",
			filters={"name": ("in", configured), "company": company, "is_group": 0, "disabled": 0},
			pluck="name",
		)
	)
	return tuple(name for name in dict.fromkeys(configured) if name in eligible)


def get_shopper_stocks(item_codes, default_warehouse):
	warehouses = get_frc_source_warehouses()
	if warehouses:
		return get_frc_available_stocks(item_codes, warehouses)
	return get_available_stocks(item_codes, default_warehouse)


def get_frc_available_stocks(item_codes: list[str], warehouses: tuple[str, ...]) -> dict:
	item_codes = list(item_codes)
	available = {}
	for warehouse in warehouses:
		for code, stock in get_available_stocks(item_codes, warehouse).items():
			if code not in available or stock["stock_qty"] > available[code]["stock_qty"]:
				available[code] = stock
	return available


def resolve_frc_source_warehouses(lines, source: str, warehouses: tuple[str, ...]) -> dict[str, str]:
	if not warehouses or (source != AUTO_SOURCE and source not in warehouses):
		frappe.throw(_("Choose an approved source warehouse."), SourceWarehouseError)
	candidates = warehouses if source == AUTO_SOURCE else (source,)
	demand = defaultdict(float)
	for row in lines:
		demand[row.item_code] += flt(row.qty) * (flt(getattr(row, "conversion_factor", None)) or 1)
	stocks = {warehouse: get_available_stocks(list(demand), warehouse) for warehouse in candidates}
	selected = {}
	shortages = []
	for code, qty in demand.items():
		for warehouse in candidates:
			stock = stocks[warehouse][code]
			if stock.get("unlimited") or stock["stock_qty"] >= qty:
				selected[code] = warehouse
				break
		else:
			shortages.append(code)
	if shortages:
		frappe.throw(_("Not enough stock for: {0}.").format(", ".join(shortages)), SourceWarehouseError)
	return selected


def apply_frc_source(quotation, *, source: str | None = None, strict: bool = True) -> bool:
	if quotation.custom_is_store_pickup or quotation.custom_guest_cart_key:
		return False
	warehouses = get_frc_source_warehouses()
	if not warehouses or get_session_frc_customer() != quotation.party_name:
		if source is not None or (strict and quotation.get(SOURCE_FIELD)):
			raise frappe.PermissionError
		return False
	source = source or quotation.get(SOURCE_FIELD) or AUTO_SOURCE
	try:
		selected = resolve_frc_source_warehouses(quotation.items, source, warehouses)
	except SourceWarehouseError:
		if strict:
			raise
		frappe.clear_last_message()
		return False
	changed = source != quotation.get(SOURCE_FIELD)
	for row in quotation.items:
		warehouse = selected[row.item_code]
		changed |= row.warehouse != warehouse
		row.warehouse = warehouse
	quotation.set(SOURCE_FIELD, source)
	return changed


def apply_frc_order_warehouses(sales_order, quotation):
	if not quotation.get(SOURCE_FIELD) or quotation.custom_is_store_pickup:
		return
	warehouses = {row.name: row.warehouse for row in quotation.items}
	for row in sales_order.items:
		row.warehouse = warehouses[row.quotation_item]
	sources = {row.warehouse for row in sales_order.items}
	sales_order.set_warehouse = next(iter(sources)) if len(sources) == 1 else None


def validate_frc_paid_stock(quotation):
	if not quotation.get(SOURCE_FIELD) or quotation.custom_is_store_pickup:
		return
	lines_by_warehouse = defaultdict(list)
	for row in quotation.items:
		lines_by_warehouse[row.warehouse].append(row)
	for warehouse, lines in lines_by_warehouse.items():
		if not warehouse:
			frappe.throw(_("The order has an item without a source warehouse."), SourceWarehouseError)
		resolve_frc_source_warehouses(lines, warehouse, (warehouse,))
