# WooCommerce setup

1. **Check the Store API is reachable.** Open `https://your-shop.com/wp-json/wc/store/v1/products` in a browser. It should list products as JSON. It is built into WooCommerce and needs no keys. If it's blocked, allow that path in your security plugin or firewall.
2. **Create the coupons** used in `rules.json` under Marketing → Coupons, with the same value and dates.
3. **Optional:** install a coupon-link plugin that applies `?coupon_code=CODE` from a link. Without one, the buyer types the code, which is shown in the checkout response.
4. **Write `merchant.json`:**

```json
{
  "store": {
    "name": "Your Shop",
    "currency": "USD",
    "links": {
      "privacy_policy": "https://your-shop.com/privacy-policy",
      "terms_of_service": "https://your-shop.com/terms"
    }
  },
  "public_url": "https://your-shop.com",
  "adapter": {"type": "woocommerce", "site": "https://your-shop.com"},
  "rules": "rules.json"
}
```

5. **Run it:**

```bash
export MERCHANT_AGENT_SECRET=...   # any long random string
python -m merchant_agent --config merchant.json --http --port 8000
```

Notes:

- Variable products: up to 20 variations per product are loaded, each with its own price and stock.
- Core WooCommerce puts one product into the cart from a link (`?add-to-cart=ID&quantity=N`). Checkouts with several different products return `incomplete` and a message saying so.
- The Store API doesn't expose cost, so set `max_discount_pct` for the margin floor.
