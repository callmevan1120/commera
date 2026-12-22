import frappe
from commera.bwh_payments_core.currency import to_minor_units
from frappe import _
from frappe.utils.data import flt, fmt_money

from commera import telemetry
from commera.api.payments import (
	FRC_MIDTRANS_USER_FIELD,
	MIDTRANS_SETTINGS,
	get_charge_amount,
	is_frc_direct_submit_enabled,
	place_order,
)
from commera.notifications import send_payment_failed_email
from commera.payment_gateways.connectors import PROFILE_DOCTYPE


def on_payment_request_update(doc, method=None):
	"""Turn a paid gateway request into a Sales Order, exactly once per payment."""
	try:
		send_payment_failed_email(doc)
	except Exception:
		frappe.log_error(
			title="Could not send the payment_failed email",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
	capture_payment_failure(doc)

	if doc.status != "Paid" or doc.ref_doctype != "Quotation":
		return
	if doc.get(FRC_MIDTRANS_USER_FIELD):
		frappe.enqueue(place_frc_midtrans_order, payment_request=doc.name, enqueue_after_commit=True)
		return

	# docstatus under for_update is the idempotency token: a replayed webhook and a confirm_payment poll race.
	if frappe.db.get_value("Quotation", doc.ref_docname, "docstatus", for_update=True) != 0:
		return

	quotation = frappe.get_doc("Quotation", doc.ref_docname)
	validate_charged_amount_matches_cart(quotation, doc)
	sales_order = place_order(
		quotation,
		payment_mode=doc.gateway,
		gateway_amount=flt(doc.amount),
		gateway_reference=doc.order_ref,
	)

	# Repointed with db_set rather than save() so this hook does not re-enter on its own write.
	doc.db_set({"ref_doctype": "Sales Order", "ref_docname": sales_order.name}, update_modified=False)


@frappe.whitelist(methods=["POST"])
def retry_frc_midtrans_order(payment_request: str):
	frappe.only_for(("System Manager", "Accounts Manager"))
	request = frappe.get_doc("Gateway Payment Request", payment_request)
	request.check_permission("read")
	if not request.get(FRC_MIDTRANS_USER_FIELD) or request.status != "Paid":
		raise frappe.PermissionError
	frappe.enqueue(place_frc_midtrans_order, payment_request=request.name, enqueue_after_commit=True)


def place_frc_midtrans_order(payment_request: str):
	"""Place a paid FRC Midtrans order submitted, without an invoice: Finance bills it later."""
	request = frappe.get_doc("Gateway Payment Request", payment_request)
	if request.ref_doctype != "Quotation":
		return
	if frappe.db.get_value("Quotation", request.ref_docname, "docstatus", for_update=True) != 0:
		return

	request.lock_row()
	shopper = request.get(FRC_MIDTRANS_USER_FIELD)
	if (
		request.status != "Paid"
		or request.ref_doctype != "Quotation"
		or not shopper
		or not request.gateway_transaction_ref
		or frappe.get_cached_value(PROFILE_DOCTYPE, request.gateway, "gateway_settings") != MIDTRANS_SETTINGS
	):
		raise frappe.PermissionError

	quotation = frappe.get_doc("Quotation", request.ref_docname)
	if (
		quotation.contact_email != shopper
		or quotation.party_name != request.customer_ref
		or not quotation.custom_is_commera_cart
	):
		raise frappe.PermissionError

	validate_charged_amount_matches_cart(quotation, request)
	direct = is_frc_direct_submit_enabled()
	sales_order = place_order(
		quotation,
		payment_mode=request.gateway,
		gateway_amount=flt(request.amount),
		gateway_reference=request.gateway_transaction_ref,
		as_draft=not direct,
		invoice_on_place=not direct,
		validate_checkout=not direct,
	)
	request.db_set({"ref_doctype": "Sales Order", "ref_docname": sales_order.name}, update_modified=False)


# Old names stay callable for jobs queued before the rename.
place_frc_midtrans_draft = place_frc_midtrans_order
retry_frc_midtrans_draft = retry_frc_midtrans_order


def capture_payment_failure(payment_request):
	if payment_request.status != "Not Paid" or payment_request.ref_doctype != "Quotation":
		return
	before_save = payment_request.get_doc_before_save()
	if before_save and before_save.status == "Not Paid":
		return
	gateway_settings = frappe.get_cached_value(PROFILE_DOCTYPE, payment_request.gateway, "gateway_settings")
	telemetry.capture("checkout_payment_failed", {"provider": telemetry.get_provider(gateway_settings)})


def validate_charged_amount_matches_cart(quotation, payment_request):
	"""Refuse a cart that no longer costs what the gateway charged - ref_docname is a live editable draft."""
	currency = payment_request.currency_code
	validate_charged_currency_matches_cart(quotation, currency)
	cart_amount = get_charge_amount(quotation)
	charged_amount = flt(payment_request.amount)
	# Minor units, because two float totals that render identically are routinely not `==`.
	if to_minor_units(cart_amount, currency) == to_minor_units(charged_amount, currency):
		return

	frappe.throw(
		_(
			"Order {0} now totals {1} but only {2} was collected. The order has not been placed;"
			" reconcile or refund the payment before releasing any goods."
		).format(
			quotation.name,
			fmt_money(cart_amount, currency=currency),
			fmt_money(charged_amount, currency=currency),
		),
		title=_("Paid Amount Does Not Match The Order"),
	)


def validate_charged_currency_matches_cart(quotation, currency: str):
	"""The same number in another currency is another amount."""
	if currency == quotation.currency:
		return

	frappe.throw(
		_(
			"Order {0} is priced in {1} but the payment was collected in {2}. The order has not been placed;"
			" reconcile or refund the payment before releasing any goods."
		).format(quotation.name, quotation.currency, currency),
		title=_("Paid Currency Does Not Match The Order"),
	)
