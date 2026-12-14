from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch


class TestFrcWarehouses(TestCase):
	def test_manual_and_auto_allocate_whole_item_demand(self):
		from commera.frc_warehouses import (
			SourceWarehouseError,
			get_frc_available_stocks,
			resolve_frc_source_warehouses,
		)

		warehouses = ("Finished Goods", "Jakarta")
		stock = {"Finished Goods": {"A": 4, "B": 0}, "Jakarta": {"A": 3, "B": 8}}
		lines = [SimpleNamespace(item_code="A", qty=2), SimpleNamespace(item_code="B", qty=5)]

		def get_stock(codes, warehouse):
			return {code: {"stock_qty": stock[warehouse][code]} for code in codes}

		def throw(message, exc):
			raise exc(message)

		with patch("commera.frc_warehouses.get_available_stocks", side_effect=get_stock):
			self.assertEqual(get_frc_available_stocks(["A"], warehouses)["A"]["stock_qty"], 4)
			self.assertEqual(
				resolve_frc_source_warehouses(lines, "auto", warehouses), {"A": "Finished Goods", "B": "Jakarta"}
			)
			self.assertEqual(resolve_frc_source_warehouses(lines[:1], "Jakarta", warehouses), {"A": "Jakarta"})
			with (
				patch("commera.frc_warehouses._", side_effect=lambda text: text),
				patch("commera.frc_warehouses.frappe.throw", side_effect=throw),
			):
				with self.assertRaisesRegex(SourceWarehouseError, "B"):
					resolve_frc_source_warehouses(lines, "Finished Goods", warehouses)
				with self.assertRaisesRegex(SourceWarehouseError, "A"):
					resolve_frc_source_warehouses(lines[:1] * 3, "auto", warehouses)
