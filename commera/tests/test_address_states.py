from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.core import _get_cart_quotation
from commera.localization.address_states import (
	AddressStateError,
	clear_address_states_cache,
	get_address_format,
	normalize_phone,
	normalize_state,
)
from commera.sdk import checkout
from commera.tests.test_checkout_charges import ShippingRuleTestCase
from commera.tests.test_sdk_checkout import BILLING_ADDRESS


class TestAddressStates(IntegrationTestCase):
	def test_a_country_lists_its_top_level_states_under_its_own_labels(self):
		india = get_address_format("India")
		emirates = get_address_format("United Arab Emirates")

		self.assertIn("Karnataka", india["states"])
		self.assertNotIn("Other Countries", india["states"])
		self.assertEqual((india["state_label"], india["postcode_label"]), ("State", "PIN code"))
		self.assertEqual(get_address_format("United States")["postcode_label"], "ZIP code")
		self.assertIn("Dubai", emirates["states"])
		self.assertEqual(emirates["state_label"], "Emirate")

	def test_a_country_without_states_keeps_free_text(self):
		self.assertEqual(get_address_format("Bermuda")["states"], [])
		self.assertEqual(normalize_state("Bermuda", " Hamilton "), "Hamilton")

	def test_a_typed_state_takes_the_listed_spelling(self):
		self.assertEqual(normalize_state("India", "  karnataka "), "Karnataka")
		self.assertEqual(normalize_state("India", "BIHĀR"), "Bihar")

	def test_a_state_of_another_country_is_refused(self):
		with self.assertRaises(AddressStateError):
			normalize_state("India", "California")

	def test_a_phone_is_saved_as_dial_code_and_digits(self):
		self.assertEqual(normalize_phone("+91 098765-43210"), "+91 9876543210")
		self.assertEqual(normalize_phone("+44 (0) 7400 123 456"), "+44 7400123456")

	def test_a_phone_without_a_separate_dial_code_is_left_as_typed(self):
		self.assertEqual(normalize_phone("+966500000001"), "+966500000001")
		self.assertEqual(normalize_phone("0501234567"), "0501234567")

	def _configure_address_regions(self, rows: list[tuple[str, str]], replace_defaults: bool = False):
		settings = frappe.get_single("Commera Settings")
		original_replace = settings.get("replace_default_address_regions")
		original_cod = settings.get("cod_enabled")
		original_rows = [
			{"country": row.country, "region": row.region}
			for row in (settings.get("address_regions") or [])
		]

		def restore():
			doc = frappe.get_single("Commera Settings")
			doc.replace_default_address_regions = original_replace
			doc.cod_enabled = original_cod
			doc.set("address_regions", original_rows)
			doc.flags.ignore_validate = True
			doc.save(ignore_permissions=True)
			clear_address_states_cache()

		self.addCleanup(restore)

		settings.cod_enabled = 1
		settings.replace_default_address_regions = int(replace_defaults)
		settings.set(
			"address_regions",
			[{"country": country, "region": region} for country, region in rows],
		)
		settings.save(ignore_permissions=True)

	def test_geographical_unit_countries_list_their_child_subdivisions(self):
		clear_address_states_cache()
		indonesia = get_address_format("Indonesia")

		self.assertEqual(indonesia["state_label"], "Province")
		self.assertEqual(len(indonesia["states"]), 38)
		self.assertIn("Jawa Barat", indonesia["states"])
		self.assertIn("Jakarta Raya", indonesia["states"])
		self.assertNotIn("Jawa", indonesia["states"])
		self.assertNotIn("Sumatera", indonesia["states"])
		self.assertEqual(normalize_state("Indonesia", "  jawa barat "), "Jawa Barat")

	def test_custom_address_regions_append_to_iso_defaults_and_clear_cache(self):
		clear_address_states_cache()
		baseline_count = len(get_address_format("Indonesia")["states"])
		self.assertEqual(get_address_format("Bermuda")["states"], [])

		self._configure_address_regions(
			[
				("Indonesia", "DKI Jakarta"),
				("Indonesia", "jawa barat"),
				("Bermuda", "Hamilton"),
			],
			replace_defaults=False,
		)

		indonesia = get_address_format("Indonesia")
		bermuda = get_address_format("Bermuda")

		self.assertIn("DKI Jakarta", indonesia["states"])
		self.assertEqual(len(indonesia["states"]), baseline_count + 1)
		self.assertEqual(normalize_state("Indonesia", " dki jakarta "), "DKI Jakarta")
		self.assertEqual(bermuda["states"], ["Hamilton"])
		self.assertEqual(bermuda["state_label"], "Region")

	def test_replace_default_address_regions_only_affects_listed_countries(self):
		clear_address_states_cache()
		self._configure_address_regions(
			[
				("Indonesia", "Jawa Barat"),
				("Indonesia", "DKI Jakarta"),
			],
			replace_defaults=True,
		)

		indonesia = get_address_format("Indonesia")
		emirates = get_address_format("United Arab Emirates")

		self.assertEqual(indonesia["states"], ["DKI Jakarta", "Jawa Barat"])
		self.assertEqual(indonesia["state_label"], "Province")
		self.assertEqual(normalize_state("Indonesia", "dki jakarta"), "DKI Jakarta")
		with self.assertRaises(AddressStateError):
			normalize_state("Indonesia", "Bali")
		self.assertIn("Dubai", emirates["states"])

	def test_duplicate_custom_address_regions_are_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._configure_address_regions(
				[
					("Indonesia", "DKI Jakarta"),
					("Indonesia", "  dki jakarta "),
				],
				replace_defaults=False,
			)

	def test_missing_address_region_table_falls_back_to_iso_defaults(self):
		clear_address_states_cache()
		with patch("commera.localization.address_states.frappe.db.table_exists", return_value=False):
			indonesia = get_address_format("Indonesia")

		self.assertEqual(len(indonesia["states"]), 38)
		self.assertIn("Jawa Barat", indonesia["states"])


class TestCheckoutAddressStates(ShippingRuleTestCase):
	def test_checkout_saves_the_listed_state_and_a_normalised_phone(self):
		self.fill_cart()

		checkout.set_addresses({**BILLING_ADDRESS, "state": "ar riyad", "phone": "+966 050 000 0001"})

		address = frappe.db.get_value(
			"Address", _get_cart_quotation().customer_address, ["state", "phone"], as_dict=True
		)
		self.assertEqual((address.state, address.phone), ("Ar Riyad", "+966 500000001"))

	def test_checkout_refuses_a_state_the_country_does_not_have(self):
		self.fill_cart()

		with self.assertRaises(AddressStateError):
			checkout.set_addresses({**BILLING_ADDRESS, "state": "Dubai"})
