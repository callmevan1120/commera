// In `vite dev` there is no www/commera.py behind the page to put boot keys on
// `window`, so seed the ones the shell reads, with the same shapes get_boot
// sends. Prod builds define DEV away and this module is dropped entirely —
// which is why it appears in no bundle. Reconstructed: the original file was
// never committed, so only its contract (keys + shapes) could be recovered.
if (import.meta.env?.DEV) {
  const boot = {
    lang: 'en',
    is_rtl: false,
    user: 'Administrator',
    is_admin: true,
    can_use_flow: true,
    can_publish: true,
    store_name: 'Commera',
    store_category: '',
    storefront_languages: [],
    storefront_published: true,
    onboarding_pending: false,
    cloud_settings: { enabled: false },
    plugins: {},
    app_version: '',
    translations_version: '',
    currency: 'INR',
    number_format: '#,###.##',
    currency_symbols: {},
    money_formats: {},
    date_formats: {},
    date_format: 'yyyy-mm-dd',
    default_swatches: { attribute: '', colors: {} },
    category_slices: [],
  }
  for (const [key, value] of Object.entries(boot)) {
    globalThis[key] ??= value
  }
}
