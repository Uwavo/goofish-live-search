"""Tests for backend.apify_client -- all mocked, zero live API calls."""
import asyncio
import json
import os
import tempfile
from unittest.mock import AsyncMock, patch, MagicMock

import pytest

from backend import apify_client as ac


@pytest.fixture
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# -- Fixtures --

@pytest.fixture(autouse=True)
def reset_module_state(tmp_path):
    ac._api_token = None
    ac._calls_today = 0
    ac._calls_date = ""
    ac._max_items = 25
    ac.SETTINGS_PATH = str(tmp_path / "apify_settings.json")


@pytest.fixture
def configured():
    ac._api_token = "apify_api_TESTTOKEN1234567890"


# -- normalize_item --

SAMPLE_ITEM = {
    "itemId": "123456789012",
    "title": "iPhone 15 Pro 256GB",
    "price": "4599.00",
    "imageUrls": ["//img.alicdn.com/abc.jpg", "https://img2.example.com/def.jpg"],
    "seller": {"nick": "好卖家"},
    "city": "深圳",
    "status": "on_sale",
    "desc": "Full box, good condition",
    "condition": "95新",
    "specs": {"storage": "256GB", "battery_health": "92%"},
}

MEMO23_ITEM = {
    "itemId": "1101935591358",
    "title": "LONGCHAMP珑骧 mini饺子包 深蓝配棕色",
    "priceCny": 340,
    "originalPriceCny": None,
    "currency": "CNY",
    "images": [
        "https://img.alicdn.com/bao/uploaded/i1/O1CN01STnhRX.jpg",
        "https://img.alicdn.com/bao/uploaded/i2/O1CN01abc.jpg",
    ],
    "imageUrl": "https://img.alicdn.com/bao/uploaded/i1/O1CN01STnhRX.jpg",
    "sellerName": "草莓味的小橘子",
    "sellerAvatarUrl": "https://img.alicdn.com/bao/uploaded/i3/avatar.jpg",
    "sellerCreditLabel": "优秀",
    "sellerBadges": ["卖家信用极好"],
    "location": "云南",
    "city": None,
    "province": None,
    "condition": "like new",
    "conditionLabel": "几乎全新",
    "freeShipping": True,
    "status": None,
    "url": "https://www.goofish.com/item?id=1101935591358",
    "description": None,
    "specs": ["LONGCHAMP/珑骧", "饺子包", "包邮"],
    "tags": ["几乎全新", "LONGCHAMP/珑骧", "饺子包", "卖家信用极好", "包邮"],
    "wantCount": 4,
    "postedAt": "2026-11-29T04:51:21.000Z",
    "searchKeyword": "longchamp",
}


def test_normalize_item_basic():
    result = ac.normalize_item(SAMPLE_ITEM)
    assert result["id"] == "123456789012"
    assert result["title"] == "iPhone 15 Pro 256GB"
    assert result["price"] == 4599.0
    assert len(result["images"]) == 2
    assert result["images"][0].startswith("https:")
    assert result["seller"] == "好卖家"
    assert result["status"] == "on_sale"
    assert result["source"] == "apify"
    assert result["description"] == "Full box, good condition"
    assert result["condition"] == "95新"
    assert result["specs"]["storage"] == "256GB"


def test_normalize_memo23_item():
    result = ac.normalize_item(MEMO23_ITEM)
    assert result["id"] == "1101935591358"
    assert result["title"] == "LONGCHAMP珑骧 mini饺子包 深蓝配棕色"
    assert result["price"] == 340.0
    assert len(result["images"]) == 2
    assert result["images"][0].startswith("https:")
    assert result["seller"] == "草莓味的小橘子"
    assert result["location"] == "云南"
    assert result["status"] == "on_sale"
    assert result["condition"] == "几乎全新"
    assert result["url"] == "https://www.goofish.com/item?id=1101935591358"
    assert result["source"] == "apify"
    assert isinstance(result["specs"], list)
    assert "饺子包" in result["specs"]


def test_memo23_null_status_is_on_sale():
    item = {**MEMO23_ITEM, "status": None}
    assert ac.normalize_item(item)["status"] == "on_sale"


def test_memo23_imageUrl_fallback():
    item = {**MEMO23_ITEM}
    item.pop("images")
    result = ac.normalize_item(item)
    assert len(result["images"]) == 1
    assert result["images"][0] == "https://img.alicdn.com/bao/uploaded/i1/O1CN01STnhRX.jpg"


def test_memo23_priceCny_int():
    item = {**MEMO23_ITEM, "priceCny": 599}
    assert ac.normalize_item(item)["price"] == 599.0


def test_memo23_priceCny_float():
    item = {**MEMO23_ITEM, "priceCny": 299.5}
    assert ac.normalize_item(item)["price"] == 299.5


def test_normalize_item_sold_status():
    item = {**SAMPLE_ITEM, "status": "sold"}
    assert ac.normalize_item(item)["status"] == "sold"


def test_normalize_item_price_with_symbol():
    item = {**SAMPLE_ITEM, "price": "¥4599.00"}
    assert ac.normalize_item(item)["price"] == 4599.0


def test_normalize_item_no_price():
    item = {**SAMPLE_ITEM, "price": None}
    assert ac.normalize_item(item)["price"] is None


def test_normalize_item_numeric_price():
    item = {**SAMPLE_ITEM, "price": 1200}
    assert ac.normalize_item(item)["price"] == 1200.0


def test_normalize_item_price_yen_symbol():
    item = {**SAMPLE_ITEM, "price": "¥299.00"}
    assert ac.normalize_item(item)["price"] == 299.0


def test_normalize_item_price_fullwidth_yen():
    item = {**SAMPLE_ITEM, "price": "￥1,299.00"}
    assert ac.normalize_item(item)["price"] == 1299.0


def test_normalize_item_price_yuan_suffix():
    item = {**SAMPLE_ITEM, "price": "125元"}
    assert ac.normalize_item(item)["price"] == 125.0


def test_normalize_item_soldPrice_fallback():
    item = {**SAMPLE_ITEM}
    item.pop("price", None)
    item["soldPrice"] = "388.00"
    assert ac.normalize_item(item)["price"] == 388.0


def test_normalize_item_oriPrice_fallback():
    item = {**SAMPLE_ITEM}
    item.pop("price", None)
    item["oriPrice"] = 599
    assert ac.normalize_item(item)["price"] == 599.0


def test_normalize_item_detail_nested_price():
    item = {**SAMPLE_ITEM}
    item.pop("price", None)
    item["detail"] = {"price": "¥450.00"}
    assert ac.normalize_item(item)["price"] == 450.0


def test_normalize_item_priceText_fallback():
    item = {**SAMPLE_ITEM}
    item.pop("price", None)
    item["priceText"] = "￥88"
    assert ac.normalize_item(item)["price"] == 88.0


def test_normalize_item_nested_data():
    item = {"data": SAMPLE_ITEM}
    result = ac.normalize_item(item)
    assert result["title"] == "iPhone 15 Pro 256GB"


def test_normalize_item_string_seller():
    item = {**SAMPLE_ITEM, "seller": "flat_seller"}
    result = ac.normalize_item(item)
    assert result["seller"] == "flat_seller"


def test_normalize_item_empty_images():
    item = {**SAMPLE_ITEM, "imageUrls": []}
    result = ac.normalize_item(item)
    assert result["images"] == []


def test_normalize_item_dict_images():
    item = {**SAMPLE_ITEM, "imageUrls": [{"url": "https://a.jpg"}]}
    result = ac.normalize_item(item)
    assert result["images"] == ["https://a.jpg"]


# -- is_configured --

def test_is_configured_false_when_no_token():
    assert not ac.is_configured()


def test_is_configured_false_when_short_token():
    ac._api_token = "short"
    assert not ac.is_configured()


def test_is_configured_true(configured):
    assert ac.is_configured()


# -- URL and auth constants --

def test_actor_ids_use_zen_studio():
    assert "zen-studio~goofish-xianyu-search-scraper" == ac.ACTOR_SEARCH
    assert "zen-studio~goofish-xianyu-item-detail-scraper" == ac.ACTOR_ITEM
    assert "zen-studio~goofish-xianyu-seller-scraper" == ac.ACTOR_SELLER

def test_run_url_is_sync_get_dataset_items():
    url = ac._run_url(ac.ACTOR_SEARCH)
    assert "run-sync-get-dataset-items" in url
    assert "zen-studio~goofish-xianyu-search-scraper" in url

def test_headers_use_bearer_auth(configured):
    h = ac._headers()
    assert h["Authorization"].startswith("Bearer apify_api_")
    assert "Content-Type" in h

# -- SORT_MAP --

def test_sort_map_covers_ui_values():
    for val in ("relevance", "price_asc", "price_desc", "deal"):
        assert val in ac.SORT_MAP


# -- search_listings --

MOCK_SEARCH_RESPONSE = [
    SAMPLE_ITEM,
    {**SAMPLE_ITEM, "itemId": "999", "title": "MacBook"},
]


def test_search_returns_none_without_token():
    assert run(ac.search_listings("test")) is None


def test_search_success(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = MOCK_SEARCH_RESPONSE

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        items = run(ac.search_listings("iphone 15", min_price=1000, max_price=5000, sort="price_asc"))

    assert items is not None
    assert len(items) == 2
    assert items[0]["source"] == "apify"

    call_args = mock_client.post.call_args
    url = call_args.args[0] if call_args.args else call_args.kwargs.get("url", "")
    assert "zen-studio~goofish-xianyu-search-scraper" in url
    assert "run-sync-get-dataset-items" in url
    headers = call_args.kwargs.get("headers", {})
    assert headers.get("Authorization", "").startswith("Bearer ")
    assert "token=" not in url
    payload = call_args.kwargs.get("json") or call_args[1].get("json")
    assert payload["keyword"] == "iphone 15"
    assert payload["priceMin"] == 1000
    assert payload["priceMax"] == 5000
    assert payload["sortBy"] == "priceAsc"


def test_search_fallback_on_401(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 401

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        assert run(ac.search_listings("test")) is None


def test_search_fallback_on_429(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 429

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        assert run(ac.search_listings("test")) is None


def test_search_fallback_on_exception(configured):
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(side_effect=Exception("timeout"))

    with patch("httpx.AsyncClient", return_value=mock_client):
        assert run(ac.search_listings("test")) is None


# -- batch_lookup --

def test_batch_returns_empty_without_token():
    assert run(ac.batch_lookup(["123"])) == {}


def test_batch_success(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [SAMPLE_ITEM]

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        result = run(ac.batch_lookup(["123456789012"]))

    assert "123456789012" in result
    assert result["123456789012"]["source"] == "apify"


# -- get_item_detail --

def test_detail_returns_none_without_token():
    assert run(ac.get_item_detail("123")) is None


def test_detail_success(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = [SAMPLE_ITEM]

    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    mock_client.post = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        result = run(ac.get_item_detail("123456789012"))

    assert result is not None
    assert result["id"] == "123456789012"
    assert result["source"] == "apify"


# -- Settings persistence --

def test_set_and_load_api_token(tmp_path):
    ac.set_api_token("apify_api_TESTTOKEN1234567890")
    assert ac._api_token == "apify_api_TESTTOKEN1234567890"
    assert ac.is_configured()


def test_set_max_items(tmp_path):
    ac.set_max_items(30)
    assert ac._max_items == 30


def test_set_max_items_clamped():
    ac.set_max_items(100)
    assert ac._max_items == 50


def test_call_counter_increments(tmp_path):
    ac._api_token = "apify_api_TESTTOKEN1234567890"
    before = ac._calls_today
    ac._increment_calls()
    assert ac._calls_today == before + 1


def test_init_loads_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("APIFY_TOKEN", "apify_api_ENVTOKEN1234567890")
    ac.init_apify()
    assert ac._api_token == "apify_api_ENVTOKEN1234567890"


def test_init_loads_from_settings_file(tmp_path, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with open(ac.SETTINGS_PATH, "w") as f:
        json.dump({"token": "apify_api_FILETOKEN1234567890"}, f)
    ac.init_apify()
    assert ac._api_token == "apify_api_FILETOKEN1234567890"


def test_clear_token():
    ac._api_token = "apify_api_TESTTOKEN1234567890"
    ac.set_api_token("")
    assert ac._api_token is None
    assert not ac.is_configured()


# -- get_status --

def test_get_status_not_configured():
    status = ac.get_status()
    assert status["active"] is False
    assert status["calls_today"] == 0


def test_get_status_configured(configured):
    status = ac.get_status()
    assert status["active"] is True


# -- Seller nickname extraction --

def test_normalize_seller_from_userNick():
    item = {**SAMPLE_ITEM, "seller": {"userNick": "nick1"}}
    assert ac.normalize_item(item)["seller"] == "nick1"


def test_normalize_seller_from_sellerName():
    item = {**SAMPLE_ITEM}
    item.pop("seller", None)
    item["sellerName"] = "flat_name"
    assert ac.normalize_item(item)["seller"] == "flat_name"


def test_normalize_seller_from_seller_nick():
    item = {**SAMPLE_ITEM, "seller": {"seller_nick": "sn1"}}
    assert ac.normalize_item(item)["seller"] == "sn1"


# -- Description field mapping --

def test_normalize_description_from_itemDesc():
    item = {**SAMPLE_ITEM}
    item.pop("desc", None)
    item["itemDesc"] = "from itemDesc"
    assert ac.normalize_item(item)["description"] == "from itemDesc"


def test_normalize_description_from_summary():
    item = {**SAMPLE_ITEM}
    item.pop("desc", None)
    item["summary"] = "from summary"
    assert ac.normalize_item(item)["description"] == "from summary"


# -- Max items default --

def test_default_max_items_is_25(tmp_path, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    ac.init_apify()
    assert ac._max_items == 25


# -- URL detection (routes.detect_url_type) --

from backend.routes import detect_url_type


def test_detect_item_url():
    t, v = detect_url_type("https://www.goofish.com/item?id=1101935591358")
    assert t == "item"
    assert v == "1101935591358"


def test_detect_seller_url():
    t, v = detect_url_type("https://www.goofish.com/people/abc123def")
    assert t == "seller"
    assert v == "abc123def"


def test_detect_unknown_goofish_url():
    t, v = detect_url_type("https://www.goofish.com/something/else")
    assert t == "unknown"


def test_detect_non_goofish_url():
    t, v = detect_url_type("https://www.google.com")
    assert t == "none"
    assert v == ""


def test_detect_mobile_item_url():
    t, v = detect_url_type("https://goofish.com/item?id=999888777666")
    assert t == "item"
    assert v == "999888777666"


def test_detect_item_url_with_spm():
    t, v = detect_url_type("https://www.goofish.com/item?id=1234567890&spm=a21ybx.search.0")
    assert t == "item"
    assert v == "1234567890"


def test_detect_seller_personal_url():
    t, v = detect_url_type("https://www.goofish.com/personal?userId=abc123")
    assert t == "seller"
    assert v == "abc123"


# -- seller_storefront uses sellerInputs --

def test_seller_storefront_uses_seller_actor(configured):
    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_resp.json.return_value = [MEMO23_ITEM]

    with patch("httpx.AsyncClient") as MockClient:
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = mock_client

        run(ac.seller_storefront("abc123", max_items=10))

    call_kwargs = mock_client.post.call_args
    url = call_kwargs.args[0] if call_kwargs.args else call_kwargs.kwargs.get("url", "")
    assert "zen-studio~goofish-xianyu-seller-scraper" in url
    payload = call_kwargs.kwargs.get("json", call_kwargs[1].get("json", {}))
    assert "keywords" not in payload
    assert payload["sellerInputs"] == ["abc123"]
    assert payload["maxListings"] == 10
    assert payload["includeReviews"] is False


# -- seller_id in normalize_item --

def test_normalize_memo23_seller_id():
    item = {**MEMO23_ITEM, "sellerId": "tb_seller_123"}
    result = ac.normalize_item(item)
    assert result["seller_id"] == "tb_seller_123"


def test_normalize_memo23_userId():
    item = {**MEMO23_ITEM, "userId": "user_456"}
    result = ac.normalize_item(item)
    assert result["seller_id"] == "user_456"


def test_normalize_no_seller_id():
    result = ac.normalize_item(MEMO23_ITEM)
    assert result["seller_id"] == ""


# -- .gitignore safety --

def test_gitignore_includes_env_and_data():
    root = os.path.dirname(os.path.dirname(__file__))
    gitignore = os.path.join(root, ".gitignore")
    with open(gitignore) as f:
        content = f.read()
    assert ".env" in content
    assert "data/" in content
