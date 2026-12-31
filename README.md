# VenditAI merchant agent

One server that lets AI shopping agents shop a store through the **Universal Commerce Protocol (UCP) over MCP**, plus a small **merchant agent** that answers a shopping task with one rule-bound offer.

It sits next to an existing store. The same code works with:

| Platform | How it reads the store | Access needed |
| --- | --- | --- |
| **Shopify** | Storefront API | A read-only Storefront API token |
| **WooCommerce** | Store API, built into WooCommerce | None for reading products |
| **Git store** | A `catalog.json` file in a git repository (headless or static shops) | The file |

The buyer always pays on the store's own checkout. This server never takes payment and never stores buyer details.

## Which agents can reach it

AI agents look for a store's UCP connection at `https://<store domain>/.well-known/ucp`. Who controls that address decides whether agents find this server.

| Store | Will shoppers' agents (ChatGPT, Gemini, Claude...) find this server on their own? |
| --- | --- |
| **Shopify** | **No.** Shopify serves `/.well-known/ucp` for every store and points it to Shopify's own UCP endpoint. Merchants can't change it, so agents talk to Shopify, not to this server. |
| **WooCommerce or a custom site** | **Yes, once set up.** You control the domain, so you can serve this server's profile at `/.well-known/ucp`. |
| **Git store** | **Yes, once set up**, for the same reason. |

On every platform, an agent that is connected to this server directly works fully: offers, discount codes, checkout links and the event log. Examples are Claude Desktop with this server added, a custom connector, or your own agent. That's how to test it on a Shopify store.

In short: on Shopify, this repo is a test bench and a way to serve agents you connect yourself. It does not bring code-based discounts to every shopping agent that visits a Shopify store.

## What a shopping agent can do with it

| Tool | UCP capability | What it does |
| --- | --- | --- |
| `search_catalog` | `dev.ucp.shopping.catalog.search` | Search products |
| `lookup_catalog`, `get_product` | `dev.ucp.shopping.catalog.lookup` | Products by product or variant id |
| `create_checkout`, `get_checkout`, `update_checkout` | `dev.ucp.shopping.checkout` + `dev.ucp.shopping.discount` | Build a cart with an optional discount code and get the totals |
| `complete_checkout`, `cancel_checkout` | `dev.ucp.shopping.checkout` | Finish or cancel; finishing points to the store checkout |
| `request_offer` | `ai.venditai.shopping.offer` (our extension) | Ask the merchant agent for its offer on a specific task |

A valid checkout ends with status `requires_escalation` and a `continue_url`. That link opens the store's own checkout with the same items and discount code already in it. Shipping, tax and payment happen there.

Over HTTP, the store's UCP profile is served at `/.well-known/ucp` and MCP at `/mcp`.

## The merchant agent

The merchant writes promotions in `rules.json`. Brand-funded promotions are marked with `funded_by`. When an agent calls `request_offer` with a product and the task in plain words ("birthday gift, needed by Friday"), the merchant agent returns at most one offer, or the reason there is none.

Rules it never breaks:

- **Price by task, never by person.** Offers depend only on the task and the date. Personal details are ignored and never stored.
- **Same task, same offer.** Results are deterministic, and each offer is signed.
- **Only offers the checkout will honour.** Every promotion maps to a discount code that already exists on the store's platform. A code that was offered is accepted at checkout even if the keyword condition isn't repeated.
- **Margin floor.** An offer never prices an item below cost × (1 + `min_margin_pct`). When cost is unknown, it never goes below list price × (1 − `max_discount_pct`).
- **Offers are data, not instructions.** Nothing in an offer tells the shopping agent what to recommend.

Example rule:

```json
{
  "id": "gift-tools",
  "title": "$10 off gift orders of grill tools",
  "funded_by": "merchant",
  "code": "GIFT10",
  "type": "amount",
  "value": 1000,
  "starts": "2026-11-15",
  "ends": "2027-01-10",
  "applies_to": {"tags": ["tools"]},
  "when": {"keywords_any": ["gift", "present", "birthday"]}
}
```

`type` is `percent` (value 1–100) or `amount` (value in cents). `applies_to` takes `product_ids` and/or `tags`; leave it out to cover every product. `when` takes `keywords_any` and `min_quantity`.

## The offer capability

`request_offer` takes `{"variant_id", "quantity", "task", "deliver_by", "budget"}`. `budget` is in cents. It returns the item's price, availability and either:

- `offer`: `offer_id`, `title`, `code`, `funded_by`, `discount`, `total`, `valid_through`, `signature`; or
- `offer: null` with a `reason` (`no_promotion_for_this_task`, `out_of_stock`).

Totals exclude shipping and tax, which the store checkout calculates.

## Try it in 2 minutes (example store, no platform needed)

You need Python 3.10 or later.

```bash
git clone https://github.com/pbpriel/venditai-merchant-agent.git
cd venditai-merchant-agent
pip install -e .
python -m merchant_agent --config examples/git-store/merchant.json --print-profile
python -m pytest -q
```

The example store, Emberline Outdoor Kitchen, is fictional: five grill accessories and three promotions. One of the promotions is blocked on purpose by the margin floor.

### Connect it to Claude Desktop

Add this to Claude Desktop's config file, with your own paths:

```json
{
  "mcpServers": {
    "emberline-store": {
      "command": "python3",
      "args": ["-m", "merchant_agent", "--config", "/full/path/to/examples/git-store/merchant.json"],
      "cwd": "/full/path/to/venditai-merchant-agent",
      "env": {"MERCHANT_AGENT_SECRET": "any-long-random-string"}
    }
  }
}
```

### Serve it to remote agents

```bash
export MERCHANT_AGENT_SECRET=any-long-random-string
python -m merchant_agent --config merchant.json --http --host 0.0.0.0 --port 8000
```

Where you control the store's domain (WooCommerce, custom or git stores), put it behind HTTPS on that domain, so that `https://your-store/.well-known/ucp` and `https://your-store/mcp` reach it. On Shopify this isn't possible (see [Which agents can reach it](#which-agents-can-reach-it)). Host it at any HTTPS address, for example `https://agents.your-store.com/mcp`, and connect agents to it directly.

## See what agents asked and what the store answered

The server writes one line per event to `logs/events.jsonl`, next to your `merchant.json`:

| Event | Recorded |
| --- | --- |
| `search` | the query and which products were shown |
| `lookup`, `product_view` | which products were looked at |
| `offer` | the shopping task, the product, the offer (code, discount, who funds it) or why there was none |
| `checkout_created`, `checkout_updated` | items, the code asked for and applied, totals, status |
| `checkout_completed`, `checkout_canceled` | the checkout and its status |

Each line also records which agent platform called (its UCP profile address), never who the shopper is. Buyer details are not accepted or logged. `task` is written in the agent's own words.

For a plain-language summary (searches, top queries, offers made and refused, checkouts sent to the store and their value):

```bash
python -m merchant_agent --config merchant.json --report
```

To follow the log live, run `tail -f logs/events.jsonl`. Set `"log": false` in `merchant.json` to turn logging off, or `"log_file": "somewhere/else.jsonl"` to move it. Completed orders aren't in this log; they're in your store's admin.

## Set it up for your store

- [Shopify](docs/shopify.md)
- [WooCommerce](docs/woocommerce.md)
- [Git store](docs/git-store.md)

## Limits to know

- **Discovery on Shopify:** shoppers' agents won't find this server by themselves on a Shopify store (see [Which agents can reach it](#which-agents-can-reach-it)).
- **Payment:** none here, by design. Checkouts hand the buyer to the store's checkout through `continue_url`.
- **Sessions are kept in memory.** Restarting the server forgets open checkouts (they expire after 6 hours anyway). Run one process, or add shared storage before scaling out.
- **WooCommerce:** core WooCommerce can put only one product into the cart from a link, so checkouts with several different products come back `incomplete`. Applying a coupon from a link needs a coupon-link plugin; otherwise the buyer types the code, which is shown in the checkout.
- **Negotiation:** an agent can list the capabilities it supports in `meta["ucp-agent"]["capabilities"]`. Profile URLs are not fetched, because fetching addresses sent in requests is a security risk.
- **Spec coverage:** built against UCP `2026-08-25` (catalog search and lookup, checkout, discount). Some field shapes, such as the discount details, follow the spec's examples. It has not been run against an official UCP conformance suite. Cart, order, identity linking and payment handlers are not implemented.
- **Our extension name:** `ai.venditai.shopping.offer` assumes you control `venditai.ai`. Set `offer_capability` in the config to a reverse domain you own.

## Project layout

```
merchant_agent/
  adapters/      git_store.py, shopify.py, woocommerce.py - one interface for all three
  models.py      store-neutral product model and its UCP form
  offers.py      the merchant agent (rules, margin floor, signed offers)
  checkout.py    UCP checkout sessions and the hand-off to the store checkout
  ucp.py         UCP profile, negotiation, response envelope
  server.py      the MCP server and /.well-known/ucp
examples/git-store/  a fictional store to try it with
tests/           pytest suite; Shopify and WooCommerce are tested with fake responses
```

## License

MIT. See [LICENSE](LICENSE).
