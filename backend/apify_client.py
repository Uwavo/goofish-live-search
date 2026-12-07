"""Apify Goofish/Xianyu client for Guest Mode enrichment.

Uses the memo23~goofish-xianyu-scraper actor via Apify's synchronous
run-sync-get-dataset-items REST endpoint.  No heavy SDK — just httpx.
"""
import json
import logging
import os
import stat
import time

import httpx

log = logging.getLogger(__name__)

ACTOR_ID = "memo23~goofish-xianyu-scraper"
APIFY_RUN_URL = (
    f"https://api.apify.com/v2/acts/{ACTOR_ID}/run-sync-get-dataset-items"
)

_api_token: str | None = None
_calls_today: int = 0
_calls_date: str = ""
_max_items: int = 50

SETTINGS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "data", "apify_settings.json"
)

SORT_MAP = {
    "relevance": "default",
    "price_asc": "price_asc",
    "price_desc": "price_desc",
    "deal": "default",
    "newest": "newest",
    "popularity": "default",
    "credit": "default",
    "priceDrop": "default",
    "priceAsc": "price_asc",
    "priceDesc": "price_desc",
}


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load_settings() -> dict:
    try:
        with open(SETTINGS_PATH, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_settings(data: dict) -> None:
    os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
    with open(SETTINGS_PATH, "w") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(SETTINGS_PATH, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def init_apify() -> None:
    global _api_token, _calls_today, _calls_date, _max_items
    token = os.getenv("APIFY_TOKEN", "").strip()
    if not token:
        settings = _load_settings()
        token = settings.get("token", "")
    _api_token = token or None
    settings = _load_settings()
    _calls_date = settings.get("calls_date", "")
    if _calls_date == _today():
        _calls_today = settings.get("calls_today", 0)
    else:
        _calls_today = 0
        _calls_date = _today()
    _max_items = settings.get("max_items", 25)
    if _api_token:
        log.info("Apify token loaded (%d calls today, max_items=%d)", _calls_today, _max_items)
    else:
        log.info("Apify token not set - Guest Mode uses Bing only")


def set_api_token(token: str) -> None:
    global _api_token
    _api_token = token.strip() or None
    settings = _load_settings()
    settings["token"] = _api_token or ""
    _save_settings(settings)
    log.info("Apify token %s", "saved" if _api_token else "cleared")


def set_max_items(size: int) -> None:
    global _max_items
    _max_items = max(1, min(size, 50))
    settings = _load_settings()
    settings["max_items"] = _max_items
    _save_settings(settings)


def get_status() -> dict:
    return {
        "active": is_configured(),
        "calls_today": _calls_today,
        "date": _calls_date or _today(),
        "max_items": _max_items,
    }


def _increment_calls() -> None:
    global _calls_today, _calls_date
    today = _today()
    if _calls_date != today:
        _calls_today = 0
        _calls_date = today
    _calls_today += 1
    settings = _load_settings()
    settings["calls_today"] = _calls_today
    settings["calls_date"] = _calls_date
    _save_settings(settings)


def is_configured() -> bool:
    return _api_token is not None and len(_api_token) > 10


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {_api_token or ''}",
        "Content-Type": "application/json",
    }


async def search_listings(
    keyword: str,
    *,
    page: int = 1,
    min_price: float | None = None,
    max_price: float | None = None,
    sort: str = "relevance",
    personal_only: bool = False,
    free_shipping: bool = False,
    brand_new: bool = False,
    inspected_only: bool = False,
    publish_days: int | None = None,
    region: str | None = None,
) -> list[dict] | None:
    if not is_configured():
        return None

    payload: dict = {
        "keywords": [keyword],
        "maxItems": _max_items,
    }
    if min_price is not None:
        payload["minPrice"] = int(min_price)
    if max_price is not None:
        payload["maxPrice"] = int(max_price)
    sort_val = SORT_MAP.get(sort, "default")
    if sort_val != "default":
        payload["sort"] = sort_val
    if personal_only:
        payload["personalOnly"] = True
    if free_shipping:
        payload["freeShipping"] = True
    if brand_new:
        payload["condition"] = "brand_new"
    if region:
        payload["region"] = region

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                APIFY_RUN_URL,
                json=payload,
                headers=_headers(),
            )
        if resp.status_code in (401, 403, 429):
            log.warning("Apify search: HTTP %d - falling back", resp.status_code)
            return None
        if resp.status_code in (200, 201):
            _increment_calls()
            items_raw = resp.json()
            if isinstance(items_raw, dict):
                items_raw = items_raw.get("items", items_raw.get("data", items_raw.get("results", [])))
            if not isinstance(items_raw, list):
                items_raw = []
            return [normalize_item(it) for it in items_raw]
        log.warning("Apify search: HTTP %d", resp.status_code)
        return None
    except Exception as e:
        log.warning("Apify search error: %s", e)
        return None


async def get_item_detail(item_id: str) -> dict | None:
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                APIFY_RUN_URL,
                json={"itemIds": [item_id], "maxItems": 1},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items = resp.json()
            if isinstance(items, dict):
                items = items.get("items", items.get("data", []))
            if isinstance(items, list) and items:
                return normalize_item(items[0])
        log.warning("Apify item detail %s: HTTP %d", item_id, resp.status_code)
        return None
    except Exception as e:
        log.warning("Apify item detail error: %s", e)
        return None


async def batch_lookup(item_ids: list[str]) -> dict[str, dict]:
    if not is_configured() or not item_ids:
        return {}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                APIFY_RUN_URL,
                json={"itemIds": item_ids, "maxItems": len(item_ids)},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items_raw = resp.json()
            if isinstance(items_raw, dict):
                items_raw = items_raw.get("items", items_raw.get("data", []))
            if isinstance(items_raw, list):
                return {str(_extract_id(it)): normalize_item(it) for it in items_raw}
        log.warning("Apify batch: HTTP %d", resp.status_code)
        return {}
    except Exception as e:
        log.warning("Apify batch error: %s", e)
        return {}


async def lookup_url(url: str) -> list[dict] | None:
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                APIFY_RUN_URL,
                json={"startUrls": [{"url": url}], "maxItems": 1},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items_raw = resp.json()
            if isinstance(items_raw, dict):
                items_raw = items_raw.get("items", items_raw.get("data", []))
            if isinstance(items_raw, list):
                return [normalize_item(it) for it in items_raw]
        return None
    except Exception as e:
        log.warning("Apify URL lookup error: %s", e)
        return None


async def seller_storefront(seller_url: str, max_items: int = 40) -> list[dict] | None:
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                APIFY_RUN_URL,
                json={
                    "startUrls": [{"url": seller_url}],
                    "maxItems": max_items,
                },
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items_raw = resp.json()
            if isinstance(items_raw, dict):
                items_raw = items_raw.get("items", items_raw.get("data", []))
            if isinstance(items_raw, list):
                return [normalize_item(it) for it in items_raw]
        return None
    except Exception as e:
        log.warning("Apify seller storefront error: %s", e)
        return None


def _extract_id(raw: dict) -> str:
    return str(raw.get("itemId", raw.get("item_id", raw.get("id", ""))))


import re

_PRICE_STRIP_RE = re.compile(r"[¥￥,\s 元]")


def _parse_price(raw) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        cleaned = _PRICE_STRIP_RE.sub("", raw)
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def normalize_item(raw: dict) -> dict:
    data = raw.get("data", raw) if isinstance(raw, dict) else raw

    # -- Images (memo23 uses "images" array + "imageUrl" single) --
    images = (
        data.get("images")
        or data.get("imageUrls")
        or data.get("imageList")
        or data.get("picList")
        or data.get("pics")
        or []
    )
    if not images and data.get("imageUrl"):
        images = [data["imageUrl"]]
    if isinstance(images, list) and images:
        if isinstance(images[0], dict):
            images = [img.get("url", img.get("picUrl", "")) for img in images]
        images = [("https:" + u if u.startswith("//") else u) for u in images if u]

    # -- Price (memo23 primary key: "priceCny", fallbacks for other schemas) --
    price = _parse_price(
        data.get("priceCny")
        or data.get("price")
        or data.get("soldPrice")
        or data.get("oriPrice")
        or data.get("originalPriceCny")
        or data.get("originalPrice")
        or data.get("priceText")
        or data.get("priceStr")
        or (data.get("detail", {}) or {}).get("price")
    )

    # -- Status --
    status_raw = str(data.get("status", data.get("itemStatus", ""))).lower()
    if not status_raw or status_raw == "none":
        status = "on_sale"
    elif any(k in status_raw for k in ("sold", "下架", "已卖出")):
        status = "sold"
    else:
        status = "on_sale"

    # -- Item ID (memo23 uses "itemId") --
    item_id = str(
        data.get("itemId")
        or data.get("item_id")
        or data.get("id")
        or ""
    )

    # -- Seller (memo23 uses top-level "sellerName") --
    seller_obj = data.get("seller", data.get("sellerInfo", {}))
    if not isinstance(seller_obj, dict):
        seller_obj = {}
    seller = (
        data.get("sellerName")
        or data.get("sellerNick")
        or data.get("userNick")
        or data.get("seller_nick")
        or seller_obj.get("nick")
        or seller_obj.get("nickname")
        or seller_obj.get("sellerNick")
        or seller_obj.get("userNick")
        or seller_obj.get("seller_nick")
        or seller_obj.get("sellerName")
        or ""
    )
    if not seller:
        raw_seller = data.get("seller", "")
        if isinstance(raw_seller, str) and raw_seller:
            seller = raw_seller
    seller_avatar = (
        data.get("userAvatar")
        or data.get("avatar")
        or data.get("sellerAvatar")
        or seller_obj.get("avatar")
        or seller_obj.get("userAvatar")
        or seller_obj.get("headIcon")
        or seller_obj.get("headUrl")
        or ""
    )
    if seller_avatar and seller_avatar.startswith("//"):
        seller_avatar = "https:" + seller_avatar

    # -- Location (memo23 uses top-level "location", "city", "province") --
    location = (
        data.get("location")
        or data.get("city")
        or data.get("district")
        or data.get("province")
        or data.get("area")
        or ""
    )

    # -- Condition (memo23 uses "conditionLabel" in Chinese, "condition" in English) --
    condition = data.get("conditionLabel") or data.get("condition") or ""

    # -- Specs (memo23 returns array of strings in "specs") --
    specs_raw = data.get("specs", {})
    if isinstance(specs_raw, list):
        specs = specs_raw
    elif isinstance(specs_raw, dict) and specs_raw:
        specs = specs_raw
    else:
        specs = None

    # -- URL (memo23 provides "url" directly) --
    url = data.get("url") or ""
    if not url and item_id:
        url = f"https://www.goofish.com/item?id={item_id}"

    result = {
        "id": item_id,
        "title": data.get("title", data.get("name", "")),
        "price": price,
        "images": images,
        "seller": seller,
        "seller_id": str(
            data.get("sellerId")
            or data.get("userId")
            or data.get("seller_id")
            or data.get("user_id")
            or seller_obj.get("userId")
            or seller_obj.get("id")
            or seller_obj.get("sellerId")
            or ""
        ),
        "seller_avatar": seller_avatar,
        "location": location,
        "status": status,
        "url": url,
        "description": (
            data.get("desc")
            or data.get("description")
            or data.get("itemDesc")
            or data.get("summary")
            or data.get("content")
            or ""
        ),
        "source": "apify",
    }
    if condition:
        result["condition"] = condition
    if specs:
        result["specs"] = specs
    return result
