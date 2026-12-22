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

	def test_reorder_order_replaces_cart_with_sellable_items(self):
		from commera.sdk import account

		order_rows = [
			frappe._dict(
				item_code="PEL260076",
				item_name="Paper Bag Ropi",
				qty=3,
				custom_line_attributes='{"note": "urgent"}',
			),
			frappe._dict(
				item_code="PJ260010",
				item_name="Dough Croissant",
				qty=5,
				custom_line_attributes=None,
			),
		]
		existing_cart = frappe._dict(revision=4)
		priced_cart = {"lines": [{"item_code": "PEL260076", "qty": 3}], "total_quantity": 5}
		market_prices = Mock(get_unavailable=Mock(return_value=set()))
		stocks = {
			"PEL260076": {"stock_qty": 10, "unlimited": False},
			"PJ260010": {"stock_qty": 2, "unlimited": False},
		}

		with (
			patch.object(account, "get_own_order", return_value="SO-FRC-010"),
			patch.object(account.frappe, "get_all", return_value=order_rows),
			patch.object(account.frappe, "get_cached_value", return_value="Gudang Jakarta - JURI"),
			patch.object(account, "get_listed_items", return_value={"PEL260076", "PJ260010"}),
			patch.object(account.MarketPrices, "current", return_value=market_prices),
			patch.object(account, "get_shopper_stocks", return_value=stocks),
			patch.object(account, "get_session_cart", return_value=existing_cart),
			patch.object(account.cart_sdk, "set_lines", return_value=priced_cart) as set_lines,
		):
			result = account.reorder_order("SO-FRC-010")

		set_lines.assert_called_once_with(
			[
				{"item_code": "PEL260076", "qty": 3, "attributes": {"note": "urgent"}},
				{"item_code": "PJ260010", "qty": 2, "attributes": None},
			],
			4,
		)
		self.assertEqual(result, {"cart": priced_cart, "skipped_items": []})

	def test_reorder_order_skips_unavailable_items_and_reports_them(self):
		from commera.sdk import account

		order_rows = [
			frappe._dict(item_code="PEL260076", item_name="Paper Bag Ropi", qty=2, custom_line_attributes=None),
			frappe._dict(item_code="OLD-UNLISTED", item_name="Item Lama", qty=1, custom_line_attributes=None),
			frappe._dict(item_code="NO-PRICE", item_name="Tanpa Harga", qty=1, custom_line_attributes=None),
			frappe._dict(item_code="OUT-OF-STOCK", item_name="Stok Habis", qty=2, custom_line_attributes=None),
		]
		priced_cart = {"lines": [{"item_code": "PEL260076", "qty": 2}], "total_quantity": 2}
		market_prices = Mock(get_unavailable=Mock(return_value={"NO-PRICE"}))
		stocks = {
			"PEL260076": {"stock_qty": 10, "unlimited": False},
			"OUT-OF-STOCK": {"stock_qty": 0, "unlimited": False},
		}

		with (
			patch.object(account, "get_own_order", return_value="SO-FRC-011"),
			patch.object(account.frappe, "get_all", return_value=order_rows),
			patch.object(account.frappe, "get_cached_value", return_value="Gudang Jakarta - JURI"),
			patch.object(account, "get_listed_items", return_value={"PEL260076", "NO-PRICE", "OUT-OF-STOCK"}),
			patch.object(account.MarketPrices, "current", return_value=market_prices),
			patch.object(account, "get_shopper_stocks", return_value=stocks),
			patch.object(account, "get_session_cart", return_value=None),
			patch.object(account.cart_sdk, "set_lines", return_value=priced_cart) as set_lines,
		):
			result = account.reorder_order("SO-FRC-011")

		set_lines.assert_called_once_with(
			[{"item_code": "PEL260076", "qty": 2, "attributes": None}],
			None,
		)
		self.assertEqual(
			result, {"cart": priced_cart, "skipped_items": ["Item Lama", "Tanpa Harga", "Stok Habis"]}
		)

	def test_reorder_order_throws_without_clearing_cart_when_all_items_unavailable(self):
		from commera.sdk import account

		order_rows = [
			frappe._dict(item_code="OLD-UNLISTED", item_name="Item Lama", qty=1, custom_line_attributes=None),
		]
		market_prices = Mock(get_unavailable=Mock(return_value=set()))

		with (
			patch.object(account, "get_own_order", return_value="SO-FRC-012"),
			patch.object(account.frappe, "get_all", return_value=order_rows),
			patch.object(account, "get_listed_items", return_value=set()),
			patch.object(account.MarketPrices, "current", return_value=market_prices),
			patch.object(account.cart_sdk, "set_lines") as set_lines,
		):
			with self.assertRaisesRegex(frappe.ValidationError, "available"):
				account.reorder_order("SO-FRC-012")

		set_lines.assert_not_called()

	def test_reorder_order_blocks_non_owner(self):
		from commera.sdk import account

		with (
			patch.object(account, "get_shopper", return_value="frc260173@erp.local"),
			patch.object(account, "get_order_access", return_value=None),
		):
			with self.assertRaises(frappe.DoesNotExistError):
				account.reorder_order("SO-OTHER-001")

	def test_get_sales_units_falls_back_to_stock_uom(self):
		from commera import base_prices

		rows = [
			frappe._dict(name="PJ260010", sales_uom="Pack", stock_uom="Pcs"),
			frappe._dict(name="PEL260076", sales_uom="", stock_uom="Pcs"),
			frappe._dict(name="BB26026", sales_uom="kg", stock_uom="kg"),
		]
		with patch.object(base_prices.frappe, "get_all", return_value=rows):
			units = base_prices.get_sales_units(["PJ260010", "PEL260076", "BB26026"])

		self.assertEqual(units, {"PJ260010": "Pack", "PEL260076": "Pcs", "BB26026": "kg"})

	def test_order_and_cart_lines_expose_uom(self):
		from commera.commera_ecommerce.doctype.commera_cart.commera_cart import get_priced_line
		from commera.sdk import orders as orders_sdk

		order = frappe._dict(
			name="SO-UOM-001",
			customer="CUST-260159",
			customer_name="Outlet Plaza Haji",
			contact_email="frc260159@erp.local",
			contact_phone=None,
			transaction_date="2026-12-22",
			order_type="Shopping Cart",
			currency="IDR",
			total=100000,
			net_total=100000,
			grand_total=100000,
			rounded_total=100000,
			rounding_adjustment=0,
			base_grand_total=100000,
			base_rounded_total=100000,
			custom_ecommerce_payment_mode="Pembayaran Reguler",
			docstatus=1,
			status="To Deliver and Bill",
			custom_ecommerce_status="Order Placed",
			shipping_rule=None,
			lifecycle=frappe._dict(),
			custom_cart_attributes=None,
			tags=[],
			lines=[
				frappe._dict(
					name="SOI-1",
					item_code="PJ260010",
					item_name="Dough Croissant",
					size=None,
					qty=10,
					uom="Pack",
					stock_uom="Pcs",
					delivered_qty=0,
					rate=10000,
					amount=100000,
					image=None,
					custom_code_discount=0,
					custom_line_attributes=None,
				),
				frappe._dict(
					name="SOI-2",
					item_code="PEL260076",
					item_name="Paper Bag Ropi",
					size=None,
					qty=5,
					uom=None,
					stock_uom="Pcs",
					delivered_qty=0,
					rate=1000,
					amount=5000,
					image=None,
					custom_code_discount=0,
					custom_line_attributes=None,
				),
			],
		)
		products = Mock(get_order_title=Mock(side_effect=lambda _code, name: name))
		with patch.object(orders_sdk, "get_allocations", return_value=[]):
			result = orders_sdk.get_order_result(order, set(), [], None, (), products)

		self.assertEqual([line["uom"] for line in result["items"]], ["Pack", "Pcs"])

		cart_line = get_priced_line(
			frappe._dict(name="CL-1", item_code="PJ260010", qty=3, selected=1, attributes=None),
			frappe._dict(
				item_name="Dough Croissant",
				uom="Pack",
				stock_uom="Pcs",
				price_list_rate=10000,
				rate=10000,
				custom_code_discount=0,
				custom_discount=None,
				amount=30000,
			),
			True,
		)
		self.assertEqual(cart_line["uom"], "Pack")

	def test_frc_main_menu_points_directly_to_all_products(self):
		from commera.sdk import shop as shop_sdk

		with (
			patch.object(shop_sdk, "get_commera_site_config", return_value=1),
			patch.object(shop_sdk.localization, "url", return_value="/products"),
			patch.object(shop_sdk, "get_storefront_menu") as get_storefront_menu,
		):
			items = shop_sdk.get_main_menu_items()

		self.assertEqual(
			items,
			[{"title": "All products", "type": "all", "target": None, "url": "/products", "items": []}],
		)
		get_storefront_menu.assert_not_called()

		with (
			patch.object(shop_sdk, "get_commera_site_config", return_value=None),
			patch.object(shop_sdk, "get_storefront_menu", return_value=[]) as get_storefront_menu,
		):
			self.assertEqual(shop_sdk.get_main_menu_items(), [])
		get_storefront_menu.assert_called_once()

	def test_vendored_bwh_payments_core_supports_stripe_v10_and_v12(self):
		import tomllib
		from pathlib import Path

		from commera.bwh_payments_core.connectors.stripe import live as stripe_live

		pyproject = tomllib.loads((Path(stripe_live.__file__).parents[4] / "pyproject.toml").read_text())
		deps = pyproject["project"]["dependencies"]
		self.assertFalse(any(dep.startswith("bwh-payments-core") for dep in deps))
		self.assertIn("stripe>=10.12,<16", deps)
		self.assertIn("pydantic>=2,<3", deps)

		# Stripe SDK 10 exposes `.checkout` / `.refunds` directly on StripeClient (no `.v1`).
		sdk10_client = Mock(spec=["checkout", "refunds"])
		with patch.object(stripe_live.stripe, "StripeClient", return_value=sdk10_client):
			self.assertIs(stripe_live.LiveStripeClient("sk_test_10").api, sdk10_client)

		# Stripe SDK 12+ namespaces resources under `.v1`.
		sdk12_v1 = Mock(spec=["checkout", "refunds"])
		sdk12_client = Mock(spec=["v1"], v1=sdk12_v1)
		with patch.object(stripe_live.stripe, "StripeClient", return_value=sdk12_client):
			self.assertIs(stripe_live.LiveStripeClient("sk_test_12").api, sdk12_v1)
