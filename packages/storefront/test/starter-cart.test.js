import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);

// Runs the Starter script and its alpine:init, and returns what it registers.
function load_starter() {
	const stores = {};
	const components = {};
	const listeners = {};
	const context = {
		addEventListener() {},
		document: {
			addEventListener(name, listener) {
				listeners[name] = listener;
			},
		},
		Alpine: {
			store(name, store) {
				if (arguments.length === 1) return stores[name];
				stores[name] = store;
			},
			data(name, component) {
				components[name] = component;
			},
		},
	};
	vm.createContext(context);
	vm.runInContext(readFileSync(STARTER_SCRIPT, 'utf8'), context);
	listeners['alpine:init']();
	return { context, cart: stores.cart, components };
}

test('a new address in a secondary market starts in its country', () => {
	const { components } = load_starter();
	const book = components.address_book([], null, 'United Arab Emirates');
	book.edit();
	assert.equal(book.form.country, 'United Arab Emirates');
	book.edit({ name: 'ADDR-1', country: 'India' });
	assert.equal(book.form.country, 'India');
	assert.equal(components.address_book([], null, null).default_country, '');
});

test('a cart with a line the market does not price is flagged', () => {
	const { cart } = load_starter();
	cart.cart = { lines: [{ available: true }, { available: true }] };
	assert.equal(cart.has_unavailable, false);
	cart.cart = { lines: [{ available: true }, { available: false }] };
	assert.equal(cart.has_unavailable, true);
	cart.cart = null;
	assert.equal(cart.has_unavailable, false);
});

test('a code a market switch removed is a notice, not a chip', () => {
	const { context } = load_starter();
	const summary = context.order_summary();
	const codes = [
		{ code: 'GULF10', applied: true, removed: false },
		{ code: 'INDIA20', applied: false, removed: true, reason: 'Not here.' },
	];
	summary.$store = { cart: { cart: { discount_codes: codes } } };
	assert.deepEqual(
		summary.discount_codes.map((code) => code.code),
		['GULF10'],
	);
	assert.deepEqual(
		summary.removed_codes.map((code) => code.code),
		['INDIA20'],
	);
});

test('inclusive summary keeps the line price before and after the address step', () => {
	const { context } = load_starter();
	const component = context.order_summary();
	component.$store = {
		cart: {
			cart: {
				total: 700,
				items_total: 699.95,
				discounts: [],
				taxes: [
					{ description: 'VAT 15% (included)', amount: 91.3, included: true },
				],
			},
		},
	};
	assert.equal(component.subtotal, 699.95);
	assert.equal(component.cart_taxes[0].included, true);
	component.summary = { items_total: 699.95, total: 700 };
	assert.equal(component.subtotal, 699.95);
	assert.equal(component.cart_taxes.length, 0);
});

test('a cart link discount code is applied once and leaves the address bar', async () => {
	const { context } = load_starter();
	const applied = [];
	context.URL = URL;
	context.commera = {
		cart: { apply_discount: async (code) => applied.push(code) },
	};
	context.location = {
		href: 'https://shop.test/cart/checkout?discount=SUMMER10&utm_source=ig',
	};
	context.history = {
		state: { step: 1 },
		replaceState(state, title, url) {
			context.location.href = String(url);
		},
	};

	await context.order_summary().init();
	await context.order_summary().init();

	assert.deepEqual(applied, ['SUMMER10']);
	assert.equal(
		context.location.href,
		'https://shop.test/cart/checkout?utm_source=ig',
	);
});

function product_with_stock(quantity_available) {
	return {
		id: 'item-1',
		currency: 'IDR',
		price: 10000,
		options: [],
		variants: [{ id: 'ITEM-1', price: 10000, available: true, quantity_available }],
		size: '',
		in_wishlist: false,
		is_guest: false,
	};
}

test('product quantity input accepts whole numbers >= 1 and restores previous on blank or invalid', () => {
	const { context, components } = load_starter();
	context.commera = {
		product: { select_variant: (product) => product.variants[0] },
	};
	const form = components.product_form(product_with_stock(null));
	const input = { value: '1' };

	form.set_quantity(' 12 ', input);
	assert.equal(form.qty, 12);
	assert.equal(input.value, '12');

	for (const bad of ['', '   ', '0', '-4', '2.5', 'abc']) {
		input.value = bad;
		form.set_quantity(bad, input);
		assert.equal(form.qty, 12, `input ${JSON.stringify(bad)} should keep previous qty`);
		assert.equal(input.value, '12');
	}
});

test('product quantity input clamps to remaining stock and flags the limit', () => {
	const { context, cart, components } = load_starter();
	context.commera = {
		product: { select_variant: (product) => product.variants[0] },
	};
	cart.cart = { lines: [{ line_id: 'L1', item_code: 'ITEM-1', qty: 3 }] };
	const form = components.product_form(product_with_stock(10));
	const input = { value: '25' };

	form.set_quantity('25', input);
	assert.equal(form.qty, 7);
	assert.equal(input.value, '7');
	assert.equal(form.at_stock_limit, true);

	form.set_quantity('4', input);
	assert.equal(form.qty, 4);
	assert.equal(input.value, '4');
	assert.equal(form.at_stock_limit, false);
});

test('product quantity input stays >= 1 when remaining stock is zero', () => {
	const { context, cart, components } = load_starter();
	context.commera = {
		product: { select_variant: (product) => product.variants[0] },
	};
	cart.cart = { lines: [{ line_id: 'L1', item_code: 'ITEM-1', qty: 5 }] };
	const form = components.product_form(product_with_stock(5));
	const input = { value: '3' };

	form.set_quantity('3', input);
	assert.equal(form.qty, 1);
	assert.equal(input.value, '1');
	assert.equal(form.at_stock_limit, true);
});

test('cart quantity input updates on valid integer and ignores blank, invalid, or unchanged values', async () => {
	const { context, cart } = load_starter();
	const updates = [];
	context.commera = {
		cart: {
			update_lines: async (lines) => {
				updates.push(lines);
			},
		},
	};
	const line = { line_id: 'L1', item_code: 'ITEM-1', qty: 3, quantity_available: null };
	cart.cart = { lines: [line] };
	const input = { value: '' };

	for (const bad of ['', '  ', '0', '-2', '1.5', 'xyz', '3']) {
		input.value = bad;
		await cart.commit_quantity(line, bad, input);
		assert.equal(input.value, '3');
	}
	assert.equal(updates.length, 0);

	input.value = '8';
	await cart.commit_quantity(line, '8', input);
	assert.deepEqual(structuredClone(updates), [[{ line_id: 'L1', qty: 8 }]]);
	assert.equal(input.value, '8');
});

test('cart quantity input clamps to available stock across lines and skips API when already at limit', async () => {
	const { context, cart } = load_starter();
	const updates = [];
	context.commera = {
		cart: {
			update_lines: async (lines) => {
				updates.push(lines);
			},
		},
	};
	const line = { line_id: 'L1', item_code: 'ITEM-1', qty: 2, quantity_available: 10 };
	const other = { line_id: 'L2', item_code: 'ITEM-1', qty: 3, quantity_available: 10 };
	cart.cart = { lines: [line, other] };
	const input = { value: '20' };

	await cart.commit_quantity(line, '20', input);
	assert.deepEqual(structuredClone(updates), [[{ line_id: 'L1', qty: 7 }]]);
	assert.equal(input.value, '7');
	assert.equal(cart.stock_limit_line, 'L1');

	// Already at max: should flag stock limit and reset input without another request.
	line.qty = 7;
	input.value = '99';
	await cart.commit_quantity(line, '99', input);
	assert.equal(updates.length, 1);
	assert.equal(input.value, '7');
	assert.equal(cart.stock_limit_line, 'L1');
});

test('cart quantity input restores the displayed value when the server update fails', async () => {
	const { context, cart } = load_starter();
	context.commera = {
		cart: {
			update_lines: async () => {
				throw new Error('Not enough stock');
			},
		},
	};
	const line = { line_id: 'L1', item_code: 'ITEM-1', qty: 2, quantity_available: 10 };
	cart.cart = { lines: [line] };
	const input = { value: '6' };

	await cart.commit_quantity(line, '6', input);
	assert.equal(cart.error, 'Not enough stock');
	assert.equal(input.value, '2');
});

test('add_to_cart commits a typed quantity before posting', async () => {
	const { context, components } = load_starter();
	const added = [];
	context.commera = {
		product: { select_variant: (product) => product.variants[0] },
		cart: {
			add_lines: async (lines) => {
				added.push(lines);
			},
		},
	};
	context.CustomEvent = CustomEvent;
	context.dispatchEvent = () => {};
	context.setTimeout = () => {};
	const form = components.product_form(product_with_stock(null));
	form.$refs = { qty_input: { value: '15' } };

	await form.add_to_cart();
	assert.deepEqual(structuredClone(added), [[{ item_code: 'ITEM-1', qty: 15 }]]);
	assert.equal(form.qty, 15);
});

test('order_detail.reorder replaces cart, stores skipped items, and opens /cart', async () => {
	const { context, cart, components } = load_starter();
	const storage = new Map();
	const assigned = [];
	context.sessionStorage = {
		getItem: (key) => (storage.has(key) ? storage.get(key) : null),
		setItem: (key, value) => storage.set(key, String(value)),
		removeItem: (key) => storage.delete(key),
	};
	context.location = { assign: (href) => assigned.push(href) };
	context.commera = {
		url: (path) => path,
		cart: { get: async () => ({ lines: [], total_quantity: 0 }) },
		orders: {
			reorder: async (order_name) => {
				assert.equal(order_name, 'SO-FRC-010');
				return {
					cart: { lines: [{ line_id: 'l-1', qty: 2 }], total_quantity: 2 },
					skipped_items: ['Item Lama'],
				};
			},
		},
	};

	const detail = components.order_detail({
		name: 'SO-FRC-010',
		key: null,
		is_owner: true,
		is_cancelled: true,
	});
	await detail.reorder();

	assert.deepEqual(assigned, ['/cart']);
	await cart.init();
	assert.deepEqual(structuredClone(cart.skipped_items), ['Item Lama']);
	assert.equal(storage.has('commera:reorder_skipped'), false);
});

test('product_form exposes active variant unit and falls back to product unit', () => {
	const { context, components } = load_starter();
	context.commera = {
		product: { select_variant: (product) => product.variants[0] },
	};
	const withVariantUnit = components.product_form({
		...product_with_stock(10),
		unit: 'Pcs',
		variants: [{ id: 'ITEM-1', size: 'Standard', price: 100, unit: 'Pack', available: true, quantity_available: 10 }],
	});
	assert.equal(withVariantUnit.unit, 'Pack');

	const withFallbackUnit = components.product_form({
		...product_with_stock(10),
		unit: 'kg',
		variants: [{ id: 'ITEM-1', size: 'Standard', price: 100, unit: null, available: true, quantity_available: 10 }],
	});
	assert.equal(withFallbackUnit.unit, 'kg');
});
