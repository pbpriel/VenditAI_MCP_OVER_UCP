# Git store setup

For headless or static shops whose catalogue lives in a repository, and for trying the agent without a platform. See `examples/git-store/` for a complete store.

## catalog.json

```json
{
  "currency": "USD",
  "products": [
    {
      "id": "cover-36",
      "title": "Heavy-Duty Grill Cover",
      "handle": "heavy-duty-grill-cover",
      "url": "https://shop.example/products/heavy-duty-grill-cover",
      "description": "Waterproof cover with vents.",
      "categories": ["Grill covers"],
      "tags": ["cover"],
      "images": [{"url": "https://shop.example/img/cover.jpg", "alt": "Grill cover"}],
      "variants": [
        {"id": "cover-36-s", "sku": "CV-36", "title": "36 inch", "price": "59.99", "cost": "28.00",
         "stock": 14, "options": {"Size": "36 inch"}, "compare_at": "69.99"}
      ]
    }
  ]
}
```

- `price`, `cost` and `compare_at` are written in normal currency ("59.99"). The server works in cents.
- `cost` is optional and private. It sets the margin floor and is never shown to agents.
- `compare_at` must be a price you really charged before.
- `stock` above 0 means available.

The file is re-read whenever it changes, so `git pull` on the server updates the store with no restart.

## merchant.json

```json
{
  "store": {"name": "Your Shop", "currency": "USD", "links": {"privacy_policy": "https://shop.example/privacy"}},
  "public_url": "https://shop.example",
  "adapter": {
    "type": "git",
    "catalog": "catalog.json",
    "cart_url": "https://shop.example/cart?items={items}&discount={code}"
  },
  "rules": "rules.json"
}
```

`cart_url` is your shop's cart link. `{items}` becomes `variantId:qty,variantId:qty` and `{code}` the discount code, or nothing. Your shop's checkout must accept that link and honour the code.
