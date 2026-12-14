from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from commera import core, storefront_access
from commera.api import payments
from commera.themes.commera_standard.pages.cart.checkout import get_frc_defaults


class TestFrcPortalCheckout(TestCase):
	def test_active_frc_account_outside_original_preview_can_checkout_with_cod(self):
		config = frappe._dict(
			commera_catalog_only=1,
			commera_frc_customer_group="Outlet Franchise",
			commera_frc_portal_checkout=1,
			commera_frc_preview_cod=1,
			commera_frc_preview_user="preview@example.test",
		)
		with (
			patch.object(frappe, "conf", config),
			patch.object(frappe, "session", frappe._dict(user="outlet@example.test")),
			patch.object(frappe, "db", Mock()) as db,
			patch.object(core, "_resolve_existing_party_ref", return_value=["Customer", "FRC-01", False]),
			patch.object(storefront_access, "is_storefront_published", return_value=False),
			patch.object(storefront_access, "has_app_permission", return_value=False),
			patch.object(payments, "_", side_effect=lambda text: text),
		):
			db.get_value.return_value = frappe._dict(customer_group="Outlet Franchise", disabled=0)
			self.assertFalse(storefront_access.is_storefront_hidden())
			payments.validate_checkout_enabled("COD")
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("Other")
			db.get_value.return_value.disabled = 1
			self.assertTrue(storefront_access.is_storefront_hidden())
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("COD")

	def test_frc_cod_is_labelled_pembayaran_reguler(self):
		from commera.sdk import checkout as checkout_sdk

		with patch.object(checkout_sdk, "get_session_frc_customer", return_value="FRC-01"):
			self.assertEqual(checkout_sdk._payment_title("COD"), "Pembayaran Reguler")
			self.assertEqual(checkout_sdk._payment_title("VA BCA"), "VA BCA")
		with patch.object(checkout_sdk, "get_session_frc_customer", return_value=None):
			self.assertEqual(checkout_sdk._payment_title("COD"), "Cash on Delivery (COD)")

	def test_checkout_prefers_previous_shipping_address_over_master_default(self):
		addresses = [
			{"name": "Master", "is_shipping_address": True, "is_primary_address": True},
			{"name": "Last used", "is_shipping_address": False, "is_primary_address": False},
		]
		with (
			patch.object(frappe, "session", frappe._dict(user="outlet@example.test")),
			patch.object(frappe, "db", Mock()) as db,
			patch("commera.sdk.account.get_profile", return_value=dict(first_name="Outlet", last_name="", phone="")),
			patch("commera.themes.commera_standard.pages.cart.checkout.get_contact_name", return_value=None),
		):
			db.get_value.return_value = "Last used"
			self.assertEqual(get_frc_defaults("FRC-01", addresses)["shipping_address_id"], "Last used")
			db.get_value.return_value = "Disabled or unlinked"
			self.assertEqual(get_frc_defaults("FRC-01", addresses)["shipping_address_id"], "Master")
