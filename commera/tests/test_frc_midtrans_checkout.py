from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from commera.api import payments


class TestFrcMidtransCheckout(TestCase):
	def test_only_preview_customer_can_choose_the_configured_midtrans_profile(self):
		config = frappe._dict(
			commera_catalog_only=1,
			commera_frc_preview_cod=1,
			commera_frc_preview_user="shopper@example.test",
			commera_frc_preview_midtrans="Midtrans FRC",
		)
		with (
			patch.object(frappe, "conf", config),
			patch.object(frappe, "session", frappe._dict(user="shopper@example.test")),
			patch.object(payments, "get_session_frc_customer", return_value="FRC-01"),
			patch.object(payments, "get_payment_modes_for_currency", return_value=["Midtrans FRC", "Other"]),
			patch.object(frappe, "db", Mock()) as db,
			patch.object(frappe, "get_cached_value", return_value="Midtrans Gateway Settings"),
			patch.object(payments, "_", side_effect=lambda text: text),
		):
			db.exists.return_value = True
			payments.validate_checkout_enabled("Midtrans FRC")
			# With Midtrans configured for this shopper, COD is no longer offered.
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("COD")
			db.exists.return_value = False
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("Midtrans FRC")
			db.exists.return_value = True
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("Other")
			for user in ("Guest", "another@example.test"):
				frappe.session.user = user
				with self.assertRaises(frappe.PermissionError):
					payments.validate_checkout_enabled("Midtrans FRC")
