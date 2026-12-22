import json
import re
from decimal import Decimal
from hashlib import sha512
from hmac import compare_digest
from urllib.parse import urlsplit

import frappe
import requests
from commera.bwh_payments_core.contract import PaymentGatewayBase
from commera.bwh_payments_core.models import CheckoutSession, RefundResult, WebhookEvent
from frappe.model.document import Document

DOCTYPE = "Midtrans Gateway Settings"
ORDER_ID_PATTERN = re.compile(r"[a-zA-Z0-9._~-]{1,50}")
PAYMENT_STATUSES = {
	"settlement": "Paid",
	"expire": "Expired",
	"cancel": "Cancelled",
	"deny": "Not Paid",
	"failure": "Not Paid",
}


class MidtransGatewaySettings(Document, PaymentGatewayBase):
	label = "Midtrans"
	credential_fields = ("server_key", "test_mode")
	description = "Accept QRIS and bank transfer by Virtual Account in Indonesia."
	docs_url = "https://docs.midtrans.com/docs/snap-integration-guide"
	reusable_checkout = True

	def supported_currencies(self) -> tuple[str, ...]:
		return ("IDR",)

	def create_session(
		self,
		amount: float,
		currency: str,
		reference: str | None = None,
		customer: dict | None = None,
		return_url: str | None = None,
	) -> CheckoutSession:
		if not reference or not ORDER_ID_PATTERN.fullmatch(reference):
			raise ValueError("Invalid Midtrans order ID")
		if currency != "IDR" or not float(amount).is_integer() or amount <= 0:
			raise ValueError("Midtrans requires a positive whole-rupiah amount")

		payload = {
			"transaction_details": {"order_id": reference, "gross_amount": int(amount)},
			"enabled_payments": ["other_qris", "other_va"],
		}
		if return_url:
			payload["callbacks"] = {"finish": return_url}
		host = self.get_host("app")
		endpoint = f"https://{host}/snap/v1/transactions"
		try:
			response = self.request_midtrans("POST", endpoint, json=payload)
		except requests.Timeout:
			response = self.request_midtrans("POST", endpoint, json=payload)
		redirect = response.json()["redirect_url"]
		url = urlsplit(redirect)
		if url.scheme != "https" or url.netloc != host:
			raise ValueError("Invalid Midtrans checkout URL")
		return CheckoutSession(session_id=reference, redirect_url=redirect)

	def get_payment_status(self, session_id: str) -> str:
		return self.get_verified_request_status(session_id).status

	def get_transaction_ref(self, session_id: str) -> str | None:
		return self.get_verified_request_status(session_id).transaction_ref

	def handle_webhook(self, payload: bytes, headers: dict) -> WebhookEvent:
		event = json.loads(payload)
		fields = ("order_id", "status_code", "gross_amount")
		message = "".join(str(event[field]) for field in fields) + self.get_password("server_key")
		signature = event.get("signature_key")
		if not isinstance(signature, str) or not signature.isascii() or not compare_digest(
			signature, sha512(message.encode()).hexdigest()
		):
			raise ValueError("Invalid Midtrans notification signature")
		return WebhookEvent(session_id=event["order_id"], status="Pending", sync_status=True)

	def refund_payment(self, session_id: str, amount: float, currency: str | None = None) -> RefundResult:
		frappe.throw("Finance must process Midtrans refunds in the merchant dashboard.")

	def get_verified_request_status(self, session_id: str) -> WebhookEvent:
		if not session_id or not ORDER_ID_PATTERN.fullmatch(session_id):
			raise ValueError("Invalid Midtrans order ID")
		payment = frappe.db.get_value(
			"Gateway Payment Request", {"order_ref": session_id}, ["gateway", "amount", "currency_code"]
		)
		if not payment:
			raise ValueError("Midtrans payment request not found")
		gateway, amount, currency = payment
		if frappe.get_cached_value("Payment Gateway Profile", gateway, "gateway_settings") != DOCTYPE:
			raise ValueError("Payment request does not belong to Midtrans")
		return self.get_verified_status(session_id, amount, currency)

	def get_verified_status(self, session_id: str, amount: float, currency: str) -> WebhookEvent:
		if not session_id or not ORDER_ID_PATTERN.fullmatch(session_id):
			raise ValueError("Invalid Midtrans order ID")
		host = self.get_host("api")
		response = self.request_midtrans("GET", f"https://{host}/v2/{session_id}/status", allow_missing=True)
		transaction = response.json()
		if transaction.get("status_code") == "404":
			# A Snap session can exist before the shopper chooses a payment channel.
			return WebhookEvent(session_id=session_id, status="Pending")
		if (
			transaction.get("order_id") != session_id
			or transaction.get("currency") != currency
			or currency != "IDR"
			or Decimal(transaction["gross_amount"]) != Decimal(str(amount))
		):
			raise ValueError("Midtrans transaction does not match the payment request")

		status = PAYMENT_STATUSES.get(transaction["transaction_status"].lower(), "Pending")
		transaction_ref = None
		if status == "Paid":
			transaction_ref = transaction.get("transaction_id")
			if not transaction_ref or transaction.get("fraud_status", "accept") != "accept":
				raise ValueError("Midtrans did not confirm settlement")
		return WebhookEvent(session_id=session_id, status=status, transaction_ref=transaction_ref)

	def get_host(self, prefix: str) -> str:
		return f"{prefix}.sandbox.midtrans.com" if self.test_mode else f"{prefix}.midtrans.com"

	def request_midtrans(self, method: str, url: str, *, allow_missing: bool = False, **kwargs):
		response = requests.request(
			method,
			url,
			auth=(self.get_password("server_key"), ""),
			headers={"Accept": "application/json"},
			timeout=10,
			allow_redirects=False,
			**kwargs,
		)
		if not allow_missing or response.status_code != 404:
			response.raise_for_status()
		return response
