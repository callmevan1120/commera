from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from commera import core, storefront_access
from commera.api import payments
from commera.themes.commera_standard.pages.cart.checkout import get_frc_defaults


class TestFrcPortalCheckout(TestCase):
	def test_active_frc_account_outside_original_preview_can_checkout_with_regular_payment(self):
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
			patch.object(frappe, "get_cached_value", return_value="Demo Co"),
			patch.object(storefront_access, "is_storefront_published", return_value=False),
			patch.object(storefront_access, "has_app_permission", return_value=False),
			patch.object(payments, "_", side_effect=lambda text: text),
		):
			db.get_value.return_value = frappe._dict(customer_group="Outlet Franchise", disabled=0)
			self.assertFalse(storefront_access.is_storefront_hidden())
			payments.validate_checkout_enabled("Pembayaran Reguler")
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("COD")
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("Other")
			db.get_value.return_value.disabled = 1
			self.assertTrue(storefront_access.is_storefront_hidden())
			with self.assertRaises(frappe.PermissionError):
				payments.validate_checkout_enabled("Pembayaran Reguler")

	def test_frc_cod_is_labelled_pembayaran_reguler(self):
		from commera.sdk import checkout as checkout_sdk

		with patch.object(checkout_sdk, "get_session_frc_customer", return_value="FRC-01"):
			self.assertEqual(checkout_sdk._payment_title("COD"), "Pembayaran Reguler")
			self.assertEqual(checkout_sdk._payment_title("Pembayaran Reguler"), "Pembayaran Reguler")
			self.assertEqual(checkout_sdk._payment_title("VA BCA"), "VA BCA")
		with patch.object(checkout_sdk, "get_session_frc_customer", return_value=None):
			self.assertEqual(checkout_sdk._payment_title("COD"), "Cash on Delivery (COD)")
			self.assertEqual(checkout_sdk._payment_title("Pembayaran Reguler"), "Pembayaran Reguler")

	def test_frc_checkout_offers_regular_payment_instead_of_cod(self):
		config = frappe._dict(commera_catalog_only=1)
		with (
			patch.object(frappe, "conf", config),
			patch.object(frappe, "db", Mock()) as db,
			patch.object(payments, "is_frc_regular_payment_allowed", return_value=True),
			patch.object(payments, "get_frc_preview_midtrans", return_value=None),
		):
			db.exists.return_value = True
			self.assertEqual(payments.get_checkout_payment_methods(None), ["Pembayaran Reguler"])

	def test_reviewed_frc_checkout_resolves_to_regular_payment(self):
		from commera.sdk import checkout as checkout_sdk

		config = frappe._dict(commera_catalog_only=1)
		with (
			patch.object(frappe, "conf", config),
			patch.object(frappe.cache, "get_value", return_value=7000),
			patch.object(checkout_sdk, "get_open_gateway_payment_request", return_value=None),
			patch.object(checkout_sdk, "is_frc_regular_payment_allowed", return_value=True),
		):
			self.assertEqual(checkout_sdk.get_payment_mode("QUOT-1"), "Pembayaran Reguler")

	def test_juri_site_defaults_supply_frc_config_when_site_config_is_unset(self):
		with (
			patch.object(frappe, "conf", frappe._dict()),
			patch.object(frappe, "get_cached_value", return_value="PT. JUARA ROTI INDONESIA"),
		):
			self.assertEqual(core.get_frc_customer_group(), "Outlet Franchise")
			self.assertEqual(core.get_commera_site_config("commera_catalog_only"), 1)
			self.assertEqual(core.get_commera_site_config("commera_frc_direct_submit"), 1)
			self.assertEqual(
				core.get_commera_site_config("commera_frc_checkout_warehouses"),
				["Gudang Barang Jadi - JURI", "Gudang Jakarta - JURI"],
			)

	def test_non_juri_site_stays_fail_closed_when_site_config_is_unset(self):
		with (
			patch.object(frappe, "conf", frappe._dict()),
			patch.object(frappe, "get_cached_value", return_value="Demo Co"),
		):
			self.assertIsNone(core.get_frc_customer_group())
			self.assertIsNone(core.get_commera_site_config("commera_catalog_only"))
			self.assertIsNone(core.get_commera_site_config("commera_frc_checkout_warehouses"))

	def test_explicit_site_config_overrides_juri_defaults(self):
		config = frappe._dict(commera_catalog_only=0, commera_frc_customer_group="Other Group")
		with (
			patch.object(frappe, "conf", config),
			patch.object(frappe, "get_cached_value", return_value="PT. JUARA ROTI INDONESIA"),
		):
			self.assertEqual(core.get_frc_customer_group(), "Other Group")
			self.assertEqual(core.get_commera_site_config("commera_catalog_only"), 0)

	def test_migrate_creates_regular_payment_mode_without_account_row(self):
		from commera import migrate

		added = []
		created = []

		def get_doc(args):
			created.append(args)
			return Mock()

		with (
			patch.object(migrate, "get_available_payment_modes", return_value=[]),
			patch.object(migrate, "add_payment_mode", side_effect=lambda mode, kind: added.append((mode, kind))),
			patch.object(frappe, "db", Mock(exists=Mock(return_value=False))),
			patch.object(frappe, "get_doc", side_effect=get_doc),
		):
			migrate.create_payment_modes()

		self.assertEqual(added, [("COD", "Cash")])
		self.assertEqual(
			created,
			[
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": "Pembayaran Reguler",
					"enabled": True,
					"type": "Cash",
				}
			],
		)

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

	def test_save_cart_quotation_stamps_shopper_owner_and_skips_guest_or_admin(self):
		from contextlib import nullcontext

		def run_save(session_user, guest_key=None):
			quotation = Mock(custom_guest_cart_key=guest_key, contact_email=session_user, flags=frappe._dict())
			quotation.is_new.return_value = False
			quotation.save.return_value = quotation
			with (
				patch.object(frappe, "session", frappe._dict(user=session_user)),
				patch.object(payments, "system_user_session", return_value=nullcontext()),
				patch.object(payments, "skip_auto_item_price", return_value=nullcontext()),
			):
				payments.save_cart_quotation(quotation)
			return quotation

		frc_quotation = run_save("outlet@example.test")
		frc_quotation.db_set.assert_called_once_with(
			{"owner": "outlet@example.test", "modified_by": "outlet@example.test"},
			update_modified=False,
		)

		guest_quotation = run_save("Guest", guest_key="guest-key-1")
		guest_quotation.db_set.assert_not_called()

		admin_quotation = run_save("Administrator")
		admin_quotation.db_set.assert_not_called()

	def test_frc_regular_order_can_be_cancelled_without_refund(self):
		from contextlib import nullcontext

		from commera.api import orders

		order_doc = Mock(
			name="SO-FRC-001",
			docstatus=1,
			status="To Deliver and Bill",
			custom_ecommerce_payment_mode="Pembayaran Reguler",
			flags=frappe._dict(),
		)
		order_doc.name = "SO-FRC-001"
		with (
			patch.object(orders.frappe, "get_doc", return_value=order_doc),
			patch.object(orders.frappe, "db", Mock(get_value=Mock(return_value=None))),
			patch.object(orders, "is_shoppers_order", return_value=True),
			patch.object(orders, "get_order_payments", return_value=[]),
			patch.object(orders, "get_refund_plan") as get_refund_plan,
			patch.object(orders, "cancel_order_invoices") as cancel_invoices,
			patch.object(orders, "system_user_session", return_value=nullcontext()),
			patch.object(orders, "update_sales_order_ecommerce_status") as update_status,
		):
			orders.cancel_order("SO-FRC-001")

		get_refund_plan.assert_not_called()
		cancel_invoices.assert_not_called()
		order_doc.cancel.assert_called_once_with()
		update_status.assert_called_once_with("SO-FRC-001")

	def test_frc_regular_order_with_invoice_or_payment_cannot_be_cancelled_from_portal(self):
		from commera.api import orders

		order_doc = Mock(
			docstatus=1,
			status="To Deliver",
			custom_ecommerce_payment_mode="Pembayaran Reguler",
		)
		order_doc.name = "SO-FRC-002"

		def db_get_value(doctype, *args, **kwargs):
			return "SII-001" if doctype == "Sales Invoice Item" else None

		with (
			patch.object(orders.frappe, "db", Mock(get_value=Mock(side_effect=db_get_value))),
			patch.object(orders, "is_shoppers_order", return_value=True),
			patch.object(orders, "get_order_payments", return_value=[]),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "invoiced or paid"):
				orders.validate_can_cancel(order_doc)

		def db_get_payment_ref(doctype, *args, **kwargs):
			return "PER-001" if doctype == "Payment Entry Reference" else None

		with (
			patch.object(orders.frappe, "db", Mock(get_value=Mock(side_effect=db_get_payment_ref))),
			patch.object(orders, "is_shoppers_order", return_value=True),
			patch.object(orders, "get_order_payments", return_value=[]),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "invoiced or paid"):
				orders.validate_can_cancel(order_doc)

		with (
			patch.object(orders.frappe, "db", Mock(get_value=Mock(return_value=None))),
			patch.object(orders, "is_shoppers_order", return_value=True),
			patch.object(orders, "get_order_payments", return_value=[frappe._dict(name="PE-001")]),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "invoiced or paid"):
				orders.validate_can_cancel(order_doc)

		for blocked_status in ("On Hold", "Closed"):
			held_doc = Mock(
				docstatus=1,
				status=blocked_status,
				custom_ecommerce_payment_mode="Pembayaran Reguler",
			)
			with self.assertRaisesRegex(frappe.ValidationError, "current status"):
				orders.validate_can_cancel(held_doc)

	def test_prepaid_gateway_order_still_requires_refund_plan_on_cancel(self):
		from contextlib import nullcontext

		from commera.api import orders

		order_doc = Mock(
			docstatus=1,
			status="To Deliver and Bill",
			custom_ecommerce_payment_mode="Midtrans",
			flags=frappe._dict(),
		)
		order_doc.name = "SO-PREPAID-001"
		payment_entry = Mock()
		with (
			patch.object(orders.frappe, "get_doc", return_value=order_doc),
			patch.object(orders.frappe, "db", Mock(get_value=Mock(return_value=None))),
			patch.object(orders, "is_shoppers_order", return_value=True),
			patch.object(orders, "get_refund_plan", return_value=(payment_entry, 50000.0)) as get_refund_plan,
			patch.object(orders, "cancel_order_invoices", return_value=[]),
			patch.object(orders, "system_user_session", return_value=nullcontext()),
			patch.object(orders, "update_sales_order_ecommerce_status"),
			patch.object(orders, "submit_refund_payment_entry") as submit_refund,
		):
			orders.cancel_order("SO-PREPAID-001")

		get_refund_plan.assert_called_once_with("SO-PREPAID-001")
		submit_refund.assert_called_once_with("SO-PREPAID-001", payment_entry, 50000.0)
