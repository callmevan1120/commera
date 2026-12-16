from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt

from commera.api.payments import (
	REVIEWED_CHECKOUT_FIELD,
	CheckoutPriceChangedError,
	_generate_quotation_for_cart,
	cart_write_lock,
	clear_delivery_option,
	get_checkout_cart,
	get_checkout_payment_methods,
	get_checkout_version,
	get_cod_total_key,
	get_open_gateway_payment_request,
	get_quotation_for_cart,
	is_frc_regular_payment_allowed,
	open_checkout,
	resolve_checkout_payment,
	save_cart_quotation,
	save_guest_cart,
	save_quotation_address,
	set_charges,
	validate_cart_is_not_in_checkout,
)
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import get_session_cart
from commera.api.shipping import get_cart_shipping_options, get_priced_checkout_summary, save_delivery_option
from commera.core import (
	COD_PAYMENT_MODE,
	FRC_REGULAR_PAYMENT_MODE,
	get_commera_site_config,
	get_session_frc_customer,
	is_cod,
	is_frc_regular_payment_mode,
	is_shoppers_address,
)
from commera.frc_warehouses import AUTO_SOURCE, SOURCE_FIELD, apply_frc_source, get_frc_source_warehouses
from commera.guest import is_guest, validate_guest_checkout_enabled
from commera.sdk.cart import get_open_cart_quotation
from commera.sdk.lines import LineProducts
from commera.sdk.types import (
	CheckoutResult,
	CheckoutState,
	PaymentMethod,
	PaymentSession,
	PickupLocation,
	ShippingOption,
	ShippingOptions,
)
from commera.utils import get_directions_url, get_pickup_addresses, get_pickup_warehouses
from commera.www.cart.checkout import cart_needs_refresh

__all__ = [
	"complete",
	"get",
	"list_payment_methods",
	"list_pickup_locations",
	"list_shipping_options",
	"set_addresses",
	"set_shipping_option",
	"set_store_pickup",
	"start_payment",
]

ADDRESS_FIELDS = (
	"address_title",
	"address_line1",
	"address_line2",
	"city",
	"state",
	"pincode",
	"country",
	"phone",
)
CHECKOUT_ADDRESS_KEYS = {
	"address_line1": "full_address",
	"address_line2": "landmark",
	"city": "city",
	"state": "state",
	"pincode": "po_box",
	"country": "country",
	"phone": "phone_number",
	"first_name": "first_name",
	"last_name": "last_name",
}
NO_OPTIONS_REASONS = ("store_pickup", "connector_missing", "address_missing", "unavailable")


def get() -> CheckoutState | None:
	quotation = get_open_checkout()
	if not quotation:
		return None
	# The cart may have changed since this quotation was built (items added in another tab, say).
	# Rebuild it now, as picking a delivery option does, so the buyer reviews the current cart
	# instead of being refused at payment with nowhere to re-pick an option.
	with cart_write_lock(quotation):
		if cart_needs_refresh(quotation) and get_session_cart().get_selected_lines():
			try:
				validate_cart_is_not_in_checkout(quotation.name)
			except frappe.ValidationError:
				frappe.clear_last_message()
			else:
				get_quotation_for_cart(get_checkout_cart({}), quotation)
	return get_checkout_state(quotation)


def set_addresses(
	billing_address: dict | str, shipping_address: dict | str | None = None, email: str | None = None
) -> CheckoutState:
	email = get_checkout_email(email)
	address = {
		"is_store_pickup": False,
		"billing_address": get_address_input(billing_address, email),
		"shipping_same_as_billing": shipping_address is None,
	}
	if shipping_address is not None:
		address["shipping_address"] = get_address_input(shipping_address, email)
	return save_checkout_address(address, email)


def set_store_pickup(warehouse: str, email: str | None = None) -> CheckoutState:
	email = get_checkout_email(email)
	address = {
		"is_store_pickup": True,
		"store_pickup_warehouse": cstr(warehouse),
		"billing_address": {"email": email},
	}
	return save_checkout_address(address, email)


def set_source_warehouse(source: str) -> CheckoutState:
	if not source or not get_frc_source_warehouses():
		raise frappe.PermissionError
	quotation = get_checkout_quotation()
	with cart_write_lock(quotation):
		if quotation.custom_is_store_pickup:
			raise frappe.PermissionError
		if frappe.cache.get_value(get_cod_total_key(quotation.name)) is not None:
			frappe.throw(_("Finish or cancel this checkout before changing the source warehouse."))
		validate_cart_is_not_in_checkout(quotation.name)
		if cart_needs_refresh(quotation):
			get_quotation_for_cart(get_checkout_cart({}), quotation)
		if apply_frc_source(quotation, source=source):
			clear_delivery_option(quotation, recalculate=False)
			set_charges(quotation)
			save_cart_quotation(quotation)
		return get_checkout_state(quotation)


def list_pickup_locations() -> list[PickupLocation]:
	if not frappe.get_cached_value("Commera Settings", "Commera Settings", "store_pickup_enabled"):
		return []
	return [
		{
			"id": warehouse,
			"title": address.address_title or warehouse,
			**{
				fieldname: address.get(fieldname)
				for fieldname in ADDRESS_FIELDS
				if fieldname != "address_title"
			},
			"directions_url": get_directions_url(address.custom_store_location) or None,
		}
		for warehouse, address in get_pickup_addresses(get_pickup_warehouses()).items()
	]


def save_checkout_address(address: dict, email: str | None) -> CheckoutState:
	from commera.core import get_open_cart_quotation_meta

	if meta := get_open_cart_quotation_meta(["name"]):
		quotation = frappe.get_doc("Quotation", meta.name)
		with cart_write_lock(quotation):
			if is_guest():
				quotation = save_guest_cart(
					{},
					email,
					defer_save=True,
					billing_address=address.get("billing_address"),
					existing_quotation=quotation,
				)
			else:
				quotation = _generate_quotation_for_cart({}, defer_save=True, existing_quotation=quotation)
			save_quotation_address(quotation, address)
			return get_checkout_state(quotation)

	if is_guest():
		quotation = save_guest_cart(
			{},
			email,
			defer_save=True,
			billing_address=address.get("billing_address"),
		)
	else:
		quotation = _generate_quotation_for_cart({}, defer_save=True)
	save_quotation_address(quotation, address)
	return get_checkout_state(quotation)


def get_checkout_email(email: str | None) -> str | None:
	return (cstr(email).strip() or None) if is_guest() else frappe.session.user


def get_address_input(address: dict | str, email: str | None) -> dict:
	if isinstance(address, str):
		if not is_guest() and not is_shoppers_address(address):
			frappe.throw(_("Address {0} not found").format(address), frappe.DoesNotExistError)
		return {"is_saved": True, "address_id": address, "email": email}
	if not isinstance(address, dict):
		frappe.throw(_("Send an address as an object or as the name of a saved address."))
	return {
		**{checkout_key: address.get(fieldname) for fieldname, checkout_key in CHECKOUT_ADDRESS_KEYS.items()},
		"email": email,
	}


def list_shipping_options() -> ShippingOptions:
	quotation = get_open_checkout()
	if not quotation:
		return {"options": [], "selected": None, "reason": "address_missing"}
	result = get_cart_shipping_options(quotation)
	return {
		"options": [get_shipping_option(option) for option in result["options"]],
		"selected": result.get("selected") or None,
		"reason": next((reason for reason in NO_OPTIONS_REASONS if result.get(reason)), None),
	}


def get_shipping_option(option: dict) -> ShippingOption:
	return {
		"id": option["title"],
		"title": option["title"],
		"description": option.get("description") or None,
		"provider": option.get("provider"),
		"amount": flt(option["amount"]),
		"original_amount": flt(option["original_amount"]) if option.get("original_amount") else None,
		"is_free": not flt(option["amount"]),
		"min_delivery_date": option.get("min_delivery_date"),
		"max_delivery_date": option.get("max_delivery_date"),
		"phone_required": bool(option.get("phone_required")),
	}


def set_shipping_option(option_id: str | None) -> CheckoutState:
	quotation = get_checkout_quotation()
	with cart_write_lock(quotation):
		validate_cart_is_not_in_checkout(quotation.name)
		if cart_needs_refresh(quotation):
			get_quotation_for_cart(get_checkout_cart({}), quotation)
	save_delivery_option(quotation, cstr(option_id) or None)
	return get_checkout_state(quotation)


def list_payment_methods() -> list[PaymentMethod]:
	from commera.core import get_open_cart_quotation_meta
	from commera.plugin_events import get_handlers

	quotation = None
	if not get_handlers("commera_hooks", "payment_methods") and is_guest():
		quotation = get_open_cart_quotation_meta(
			[
				"name",
				"currency",
				"custom_is_store_pickup",
				"custom_delivery_option",
				"shipping_address_name",
			]
		)
	else:
		quotation = get_open_checkout()
	return [
		{
			"id": payment_method,
			"title": _payment_title(payment_method),
			"is_cash_on_delivery": is_cod(payment_method),
			"is_regular_payment": is_frc_regular_payment_mode(payment_method),
		}
		for payment_method in get_checkout_payment_methods(quotation)
	]


def _payment_title(payment_method: str) -> str:
	if not is_cod(payment_method):
		return _(payment_method)
	# On the FRC portal the COD flow is presented simply as a regular payment for now.
	if get_session_frc_customer():
		return _(FRC_REGULAR_PAYMENT_MODE)
	return _("Cash on Delivery (COD)")


def start_payment(
	payment_method: str, expected_total: float | None = None, expected_version: str | None = None
) -> PaymentSession:
	"""`expected_version` is the checkout version the buyer reviewed; any change since is refused."""
	quotation = get_checkout_quotation()
	with cart_write_lock(quotation):
		if cart_needs_refresh(quotation):
			frappe.throw(
				_("Your cart has changed. Please choose your delivery again before placing your order."),
				title=_("Cart Changed"),
				exc=CheckoutPriceChangedError,
			)
		if expected_version is not None and expected_version != get_checkout_version(quotation):
			frappe.throw(
				_("Your checkout has changed. Please review it before placing your order."),
				title=_("Checkout Changed"),
				exc=CheckoutPriceChangedError,
			)
		session = open_checkout(
			quotation,
			cstr(payment_method),
			quotation.custom_delivery_option,
			expected_total,
			is_reviewed=expected_version is not None,
		)
	return {"redirect_url": session["order_url"], "reference_id": quotation.name}


def complete(reference_id: str | None = None) -> CheckoutResult:
	reference_id = cstr(reference_id) or get_checkout_quotation().name
	result = resolve_checkout_payment(reference_id, get_payment_mode(reference_id))
	order = None
	if result.get("order_link"):
		# Root-relative so the button stays on the host the shopper came in on; get_url() bakes in the
		# site name, which differs from a tunnel or proxy hostname.
		link = urlsplit(result["order_link"])
		order = {
			"name": result["order_name"],
			"link": link.path + (f"?{link.query}" if link.query else ""),
			"grand_total": flt(result["grand_total"]),
			"currency": result["currency"],
		}
	return {"status": result["status"], "order": order}


def get_payment_mode(reference_id: str) -> str | None:
	if get_open_gateway_payment_request(reference_id):
		return None
	reviewed = frappe.cache.get_value(get_cod_total_key(reference_id)) is not None or frappe.db.get_value(
		"Quotation", reference_id, REVIEWED_CHECKOUT_FIELD
	)
	# A reviewed start keeps its marker on the quotation, so a lost cache key still finds the reviewed mode.
	if reviewed and cint(get_commera_site_config("commera_catalog_only")) and is_frc_regular_payment_allowed():
		return FRC_REGULAR_PAYMENT_MODE
	if reviewed:
		return COD_PAYMENT_MODE
	return None


def get_open_checkout():
	if is_guest():
		validate_guest_checkout_enabled()
	return get_open_cart_quotation()


def get_checkout_quotation():
	quotation = get_open_checkout()
	if not quotation:
		frappe.throw(_("Enter your address first."), frappe.DoesNotExistError)
	return quotation


def get_checkout_state(quotation) -> CheckoutState:
	address_names = [name for name in (quotation.customer_address, quotation.shipping_address_name) if name]
	addresses = {}
	if address_names:
		addresses = {
			address.name: address
			for address in frappe.get_all(
				"Address", filters={"name": ("in", address_names)}, fields=["name", *ADDRESS_FIELDS]
			)
		}
	state = {
		"cart": quotation.name,
		"version": get_checkout_version(quotation, addresses=addresses),
		"currency": quotation.currency,
		"items": get_checkout_lines(quotation.items),
		"email": quotation.contact_email,
		"billing_address": addresses.get(quotation.customer_address),
		"shipping_address": addresses.get(quotation.shipping_address_name),
		"is_store_pickup": bool(quotation.custom_is_store_pickup),
		"store": quotation.custom_store or None,
		"shipping_option": quotation.custom_delivery_option or None,
		"summary": get_priced_checkout_summary(quotation),
	}
	if not quotation.custom_is_store_pickup and (warehouses := get_frc_source_warehouses()):
		state["source_warehouse"] = quotation.get(SOURCE_FIELD) or AUTO_SOURCE
		state["source_warehouses"] = list(warehouses)
	return state


def get_checkout_lines(items) -> list[dict]:
	products = LineProducts([row.item_code for row in items])
	return [
		{
			"item_code": row.item_code,
			"title": products.get_title(row.item_code, row.item_name),
			"qty": flt(row.qty),
		}
		for row in items
	]
