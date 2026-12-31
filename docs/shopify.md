# Shopify setup

> **Read first:** on Shopify, shoppers' AI agents will not discover this server on their own. Shopify serves your store's `/.well-known/ucp` and points agents to Shopify's own UCP endpoint, and merchants can't change that. These steps connect the server to your store so that agents you connect directly (for example Claude Desktop) can use your offers. That's useful for testing and for your own agents, but it isn't a way to reach every shopper's agent.

1. **Get a Storefront API token.** In Shopify admin, install the **Headless** sales channel (or create a custom app with Storefront API access). Give it the `unauthenticated_read_product_listings` and `unauthenticated_read_product_inventory` scopes. Copy the **public Storefront API access token**. This token can only read; it cannot change the store.
2. **Create the discount codes** used in `rules.json` under Discounts in Shopify admin, with the same value and dates. The server only offers codes; Shopify's checkout applies them.
3. **Write `merchant.json`:**

```json
{
  "store": {
    "name": "Your Store",
    "currency": "USD",
    "links": {
      "privacy_policy": "https://your-store.com/policies/privacy-policy",
      "terms_of_service": "https://your-store.com/policies/terms-of-service",
      "refund_policy": "https://your-store.com/policies/refund-policy"
    }
  },
  "public_url": "https://your-store.com",
  "adapter": {
    "type": "shopify",
    "shop": "your-store.myshopify.com",
    "public_domain": "your-store.com",
    "storefront_token_env": "SHOPIFY_STOREFRONT_TOKEN",
    "api_version": "2026-10"
  },
  "rules": "rules.json"
}
```

4. **Run it:**

```bash
export SHOPIFY_STOREFRONT_TOKEN=...   # the token from step 1
export MERCHANT_AGENT_SECRET=...      # any long random string, kept the same across restarts
python -m merchant_agent --config merchant.json --http --port 8000
```

Notes:

- `api_version` must be a Storefront API version Shopify still supports. Check Shopify's API versioning page and update it about once a year.
- Product and variant ids are Shopify's global ids (`gid://shopify/ProductVariant/...`).
- Checkouts hand off through Shopify cart links (`/cart/<variant>:<qty>?discount=CODE`).
- Shopify already gives every store its own UCP connection and checkout. This server doesn't replace it for ordinary shoppers' agents; it adds task-based offers and an event log for agents connected to it directly.
- Rules can't use cost for the margin floor here, because the Storefront API doesn't expose cost. Set `max_discount_pct` instead.
