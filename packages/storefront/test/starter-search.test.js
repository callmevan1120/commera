import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const STARTER_SCRIPT = new URL(
	'../../../commera/public/themes/commera_standard/scripts/storefront.js',
	import.meta.url,
);

function fake_card(handle, title) {
	return {
		style: {},
		getAttribute(name) {
			return name === 'href' ? `/products/${handle}` : null;
		},
		querySelector() {
			return { textContent: title };
		},
	};
}

// Runs the Starter script and its alpine:init against a fake listing grid.
function load_starter(cards) {
	const components = {};
	const listeners = {};
	const limits = [];
	const grid = cards ? { querySelectorAll: () => cards } : null;
	const context = {
		addEventListener() {},
		document: {
			addEventListener(name, listener) {
				listeners[name] = listener;
			},
			getElementById: () => grid,
		},
		Alpine: {
			store() {},
			data(name, component) {
				components[name] = component;
			},
		},
		commera: {
			search: {
				async get_typeahead(_query, limit) {
					limits.push(limit);
					return { products: [{ handle: 'box-gempi' }], categories: [] };
				},
			},
		},
	};
	vm.createContext(context);
	vm.runInContext(readFileSync(STARTER_SCRIPT, 'utf8'), context);
	listeners['alpine:init']();
	return { components, limits };
}

test('typing in search filters the listing grid, not only the dropdown', async () => {
	const cards = [
		fake_card('box-gempi', 'Box Gempi (100 pcs)'),
		fake_card('dough-gempi', 'Dough Gempi'),
		fake_card('paper-bag', 'Paper Bag'),
	];
	const { components, limits } = load_starter(cards);
	const search = components.typeahead();

	search.query = 'gempi';
	await search.search();

	assert.deepEqual(limits, [20]);
	assert.equal(cards[0].style.display, '');
	assert.equal(cards[1].style.display, '', 'a title match survives the 20-suggestion cap');
	assert.equal(cards[2].style.display, 'none');

	search.query = '';
	await search.search();
	assert.deepEqual(
		cards.map((card) => card.style.display),
		['', '', ''],
	);
});

test('without a listing grid, search keeps the dropdown limit and does not throw', async () => {
	const { components, limits } = load_starter(null);
	const search = components.typeahead();

	search.query = 'gempi';
	await search.search();

	assert.deepEqual(limits, [undefined]);
	assert.equal(search.status, 'ready');
});
