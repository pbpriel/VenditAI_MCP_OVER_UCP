import json
import os

import pytest

from merchant_agent.adapters import HandoffUnsupported
from merchant_agent.adapters.shopify import ShopifyAdapter
from merchant_agent.adapters.woocommerce import WooCommerceAdapter
from merchant_agent.models import to_minor


def test_to_minor_rounds_half_up():
    assert to_minor("59.99") == 5999
    assert to_minor("0.005") == 1
    assert to_minor(12) == 1200


# ---------------------------------------------------------------- git store
def test_git_search_ranks_title_matches_first(adapter):
    ids = [p.id for p in adapter.search("grill cover", 5)]
    assert ids[0] == "cover-36"


def test_git_search_empty_query_lists_catalogue_with_paging(adapter):
    assert len(adapter.search("", 2)) == 2
    assert [p.id for p in adapter.search(None, 2, offset=4)] == ["brush"]


def test_git_get_by_product_or_variant_id(adapter):
    assert [p.id for p in adapter.get(["cover-42-s"])] == ["cover-36"]
    assert adapter.get(["nope"]) == []
    product, v = adapter.find_variant("cover-42-s")
    assert v.available is False and v.price == 6999


def test_git_cost_never_reaches_ucp_output(adapter):
    out = json.dumps(adapter.get(["cover-36"])[0].to_ucp("USD"))
    assert "cost" not in out and "2800" not in out


def test_git_handoff_url_carries_items_and_code(adapter):
    _, v = adapter.find_variant("cover-36-s")
    assert adapter.handoff_url([(v, 2)], "EMBERCOVER10") == \
        "https://emberline.example/cart?items=cover-36-s:2&discount=EMBERCOVER10"


def test_git_reloads_when_the_file_changes(adapter, store_dir):
    raw = json.loads((store_dir / "catalog.json").read_text())
    raw["products"][0]["title"] = "Renamed Cover"
    (store_dir / "catalog.json").write_text(json.dumps(raw))
    st = os.stat(store_dir / "catalog.json")
    os.utime(store_dir / "catalog.json", (st.st_atime, st.st_mtime + 5))
    assert adapter.get(["cover-36"])[0].title == "Renamed Cover"


# ---------------------------------------------------------------- Shopify (fake HTTP)
def _shopify_product(pid="1", vid="11", available=True):
    return {
        "id": f"gid://shopify/Product/{pid}", "handle": "cover", "title": "Grill Cover", "description": "<p>Fits <b>36\"</b></p>",
        "onlineStoreUrl": None, "productType": "Covers", "tags": ["cover"],
        "images": {"nodes": [{"url": "https://cdn.example/c.jpg", "altText": None}]},
        "variants": {"nodes": [{"id": f"gid://shopify/ProductVariant/{vid}", "sku": "", "title": "Default Title",
                                "availableForSale": available, "price": {"amount": "59.99", "currencyCode": "USD"},
                                "compareAtPrice": {"amount": "69.99"},
                                "selectedOptions": [{"name": "Title", "value": "Default Title"}]}]},
    }


def test_shopify_search_maps_products():
    calls = []

    def http(method, url, headers, body):
        calls.append((method, url, headers, body))
        return {"data": {"products": {"nodes": [_shopify_product()]}}}

    a = ShopifyAdapter("demo.myshopify.com", "tok", "2026-10", "shop.example.com", http=http)
    [p] = a.search("cover", 5)
    assert calls[0][1] == "https://demo.myshopify.com/api/2026-10/graphql.json"
    assert calls[0][2]["X-Shopify-Storefront-Access-Token"] == "tok"
    assert calls[0][3]["variables"] == {"q": "cover", "n": 5}
    assert p.description == 'Fits 36"'
    assert p.url == "https://shop.example.com/products/cover"
    v = p.variants[0]
    assert (v.price, v.compare_at, v.options, v.sku) == (5999, 6999, {}, None)


def test_shopify_get_variant_id_returns_parent_product():
    def http(method, url, headers, body):
        assert body["variables"]["ids"] == ["gid://shopify/ProductVariant/11"]
        return {"data": {"nodes": [{"__typename": "ProductVariant", "product": _shopify_product()}]}}

    a = ShopifyAdapter("demo.myshopify.com", "tok", http=http)
    product, v = a.find_variant("gid://shopify/ProductVariant/11")
    assert product.id == "gid://shopify/Product/1"
    assert a.get(["not-a-gid"]) == []


def test_shopify_errors_become_upstream_errors():
    from merchant_agent.http import UpstreamError
    a = ShopifyAdapter("demo.myshopify.com", "tok", http=lambda *a: {"errors": [{"message": "bad token"}]})
    with pytest.raises(UpstreamError):
        a.search("x", 1)


def test_shopify_handoff_is_a_cart_permalink_with_discount():
    a = ShopifyAdapter("demo.myshopify.com", "tok", public_domain="shop.example.com", http=lambda *a: None)
    v = a._product(_shopify_product()).variants[0]
    assert a.handoff_url([(v, 2)], "CODE 1") == "https://shop.example.com/cart/11:2?discount=CODE%201"


# ---------------------------------------------------------------- WooCommerce (fake HTTP)
WOO = {
    "10": {"id": 10, "name": "Tool Set", "slug": "tool-set", "permalink": "https://woo.example/product/tool-set", "type": "simple",
           "short_description": "<p>Five tools</p>", "prices": {"price": "7900", "regular_price": "7900", "currency_code": "USD"},
           "is_in_stock": True, "images": [{"src": "https://woo.example/t.jpg", "alt": ""}],
           "categories": [{"name": "Tools"}], "tags": [{"name": "gift"}], "variations": []},
    "20": {"id": 20, "name": "Cover", "slug": "cover", "permalink": "https://woo.example/product/cover", "type": "variable",
           "description": "Cover", "prices": {"price": "5999", "currency_code": "USD"}, "is_in_stock": True, "images": [],
           "categories": [], "tags": [], "variations": [{"id": 21, "attributes": [{"name": "Size", "value": "36 inch"}]}]},
    "21": {"id": 21, "parent": 20, "name": "Cover - 36 inch", "prices": {"price": "5499", "regular_price": "5999", "currency_code": "USD"},
           "is_in_stock": False},
}


def woo_http(method, url, headers, body):
    path = url.split("/wp-json/wc/store/v1/")[1]
    if path.startswith("products?"):
        return [WOO["10"], WOO["20"]]
    return WOO[path.split("/")[1]]


def test_woo_simple_and_variable_products():
    a = WooCommerceAdapter("https://woo.example/", http=woo_http)
    simple, variable = a.search("tool", 10)
    assert simple.variants[0].id == "10" and simple.variants[0].price == 7900
    assert simple.description == "Five tools" and simple.tags == ["gift"]
    v = variable.variants[0]
    assert (v.id, v.price, v.compare_at, v.available, v.options) == ("21", 5499, 5999, False, {"Size": "36 inch"})


def test_woo_variation_id_resolves_to_parent():
    a = WooCommerceAdapter("https://woo.example", http=woo_http)
    product, v = a.find_variant("21")
    assert product.id == "20" and v.id == "21"
    assert a.get(["abc"]) == []


def test_woo_handoff_one_item_only():
    a = WooCommerceAdapter("https://woo.example", http=woo_http)
    p = a.get(["10"])[0]
    assert a.handoff_url([(p.variants[0], 2)], "GIFT10") == \
        "https://woo.example/?add-to-cart=10&quantity=2&coupon_code=GIFT10"
    with pytest.raises(HandoffUnsupported):
        a.handoff_url([(p.variants[0], 1), (p.variants[0], 1)], None)
