import frappe
from frappe import _

from commera import seo
from commera.core import (
	get_address_docs,
	get_commera_site_config,
	get_contact_name,
	get_session_frc_customer,
)
from commera.localization.address_countries import AddressCountries, get_market_switches
from commera.localization.address_states import get_address_format, get_phone_countries
from commera.sdk import account, checkout, shop
from commera.sdk import STORE_ORDER_TYPE
from commera.sdk.format import url

no_cache = True


def get_context(context):
	is_guest = frappe.session.user == "Guest"
	frc_customer = (
		get_session_frc_customer() if get_commera_site_config("commera_frc_checkout_autofill") else None
	)
	context.countries = shop.list_countries()
	context.other_markets = shop.list_other_market_countries()
	if frc_customer:
		customer = frappe._dict(doctype="Customer", name=frc_customer)
		context.saved_addresses = [
			account.get_address_result(address) for address in get_address_docs(customer, active_only=True)
		]
	else:
		context.saved_addresses = [] if is_guest else account.list_addresses()
	context.pickup_locations = checkout.list_pickup_locations()
	country_titles = {country["name"]: country["title"] for country in context.countries}
	for address in context.saved_addresses:
		country = address["country"]
		country_titles[country] = _(country)
	context.checkout_config = {
		"is_guest": is_guest,
		"email": None if is_guest else frappe.session.user,
		"country": AddressCountries.current().default_country(),
		"country_titles": country_titles,
		"default_address_format": get_address_format(None),
		"phone_countries": get_phone_countries(),
		"saved_addresses": [address["name"] for address in context.saved_addresses],
		"saved_countries": {address["name"]: address["country"] for address in context.saved_addresses},
		"market_switches": get_market_switches(context.other_markets),
		"pickup_titles": {location["id"]: location["title"] for location in context.pickup_locations},
		"sign_in_url": f"{url('/account/login')}?redirect-to={url('/cart/checkout')}",
	}
	if frc_customer:
		context.checkout_config["frc_defaults"] = get_frc_defaults(frc_customer, context.saved_addresses)
	context.seo = seo.build_page_seo(
		{"noindex": 1}, display_name=_("Checkout", context="Storefront checkout")
	)
	return context


def get_frc_defaults(customer: str, addresses: list[dict]) -> dict:
	profile = account.get_profile()
	contact = None
	if name := get_contact_name(frappe.session.user):
		doc = frappe.get_cached_doc("Contact", name)
		if doc.has_link("Customer", customer):
			contact = doc
	preferred = sorted(
		(address for address in addresses if address["is_shipping_address"] or address["is_primary_address"]),
		key=lambda address: (not address["is_shipping_address"], address["name"]),
	)
	address_ids = {address["name"] for address in addresses}
	last_shipping = None
	if address_ids:
		last_shipping = frappe.db.get_value(
			"Sales Order",
			{
				"customer": customer,
				"owner": frappe.session.user,
				"order_type": STORE_ORDER_TYPE,
				"docstatus": ("<", 2),
				"shipping_address_name": ("in", sorted(address_ids)),
			},
			"shipping_address_name",
			order_by="creation desc, name desc",
		)
	return {
		"first_name": (contact and contact.first_name) or profile["first_name"],
		"last_name": (contact and contact.last_name) or profile["last_name"],
		"phone": (contact and (contact.mobile_no or contact.phone)) or profile["phone"],
		"shipping_address_id": (
			last_shipping if last_shipping in address_ids else preferred[0]["name"] if preferred else None
		),
	}
