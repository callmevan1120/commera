import json
from hashlib import sha512
from importlib import import_module
from unittest import TestCase
from unittest.mock import Mock, patch

import requests


class TestMidtrans(TestCase):
	def setUp(self):
		try:
			self.module = import_module(
				"commera.commera_payment_gateways.doctype.midtrans_gateway_settings.midtrans_gateway_settings"
			)
		except ModuleNotFoundError as error:
			self.fail(str(error))
		self.gateway = self.module.MidtransGatewaySettings.__new__(self.module.MidtransGatewaySettings)
		self.gateway.test_mode = 1
		self.gateway.get_password = Mock(return_value="sandbox-test-key")

	def test_snap_offers_qris_and_virtual_account_in_idr(self):
		redirect = "https://app.sandbox.midtrans.com/snap/v2/vtweb/example"
		with patch.object(requests, "request", return_value=Mock(json=lambda: {"redirect_url": redirect})) as http:
			session = self.gateway.create_session(3500, "IDR", "REQUEST-01")
		self.assertEqual(session.session_id, "REQUEST-01")
		self.assertEqual(session.redirect_url, redirect)
		self.assertEqual(self.gateway.supported_currencies(), ("IDR",))
		payload = http.call_args.kwargs["json"]
		self.assertEqual(payload["transaction_details"], {"order_id": "REQUEST-01", "gross_amount": 3500})
		self.assertEqual(payload["enabled_payments"], ["other_qris", "other_va"])

	def test_status_rejects_a_different_order_amount_or_currency(self):
		status = {
			"order_id": "REQUEST-01",
			"gross_amount": "3500.00",
			"currency": "IDR",
			"transaction_status": "settlement",
			"transaction_id": "TRANSACTION-01",
		}
		for field, value in (("order_id", "REQUEST-02"), ("gross_amount", "3501.00"), ("currency", "USD")):
			with self.subTest(field=field):
				with patch.object(requests, "request", return_value=Mock(json=lambda: {**status, field: value})):
					with self.assertRaises(ValueError):
						self.gateway.get_verified_status("REQUEST-01", 3500, "IDR")

	def test_snap_retries_a_timeout_with_the_same_order_id(self):
		redirect = "https://app.sandbox.midtrans.com/snap/v2/vtweb/example"
		with patch.object(requests, "request", side_effect=[
			requests.Timeout(), Mock(json=lambda: {"redirect_url": redirect})
		]) as http:
			session = self.gateway.create_session(3500, "IDR", "REQUEST-01")
		self.assertEqual(session.redirect_url, redirect)
		self.assertEqual(
			[call.kwargs["json"]["transaction_details"]["order_id"] for call in http.call_args_list],
			["REQUEST-01", "REQUEST-01"],
		)

	def test_only_settlement_marks_a_request_paid(self):
		for actual, expected in (("settlement", "Paid"), ("pending", "Pending"), ("expire", "Expired"),
								 ("deny", "Not Paid"), ("cancel", "Cancelled"), ("capture", "Pending")):
			with self.subTest(actual=actual):
				status = {
					"order_id": "REQUEST-01",
					"gross_amount": "3500.00",
					"currency": "IDR",
					"transaction_status": actual,
					"transaction_id": "TRANSACTION-01",
				}
				with patch.object(requests, "request", return_value=Mock(json=lambda: status)):
					result = self.gateway.get_verified_status("REQUEST-01", 3500, "IDR")
				self.assertEqual(result.status, expected)
				self.assertEqual(result.transaction_ref, "TRANSACTION-01" if expected == "Paid" else None)

	def test_webhook_requires_signature_and_requests_server_side_verification(self):
		payload = {"order_id": "REQUEST-01", "status_code": "200", "gross_amount": "3500.00"}
		signature = sha512(b"REQUEST-012003500.00sandbox-test-key").hexdigest()
		with self.assertRaises(ValueError):
			self.gateway.handle_webhook(json.dumps({**payload, "signature_key": "invalid"}).encode(), {})
		event = self.gateway.handle_webhook(json.dumps({**payload, "signature_key": signature}).encode(), {})
		self.assertEqual(event.session_id, "REQUEST-01")
		self.assertTrue(event.sync_status)
		self.assertNotEqual(event.status, "Paid")
