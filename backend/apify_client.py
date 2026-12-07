"""Apify Goofish/Xianyu client using Zen Studio actors.

Three dedicated actors for search, item detail, and seller storefronts.
No heavy SDK — just httpx against Apify's sync run endpoint.
"""
import json
import logging
import os
import stat
import time

import httpx

log = logging.getLogger(__name__)

ACTOR_SEARCH = "zen-studio~goofish-xianyu-search-scraper"
ACTOR_ITEM = "zen-studio~goofish-xianyu-item-detail-scraper"
ACTOR_SELLER = "zen-studio~goofish-xianyu-seller-scraper"

_APIFY_BASE = "https://api.apify.com/v2/acts"


def _run_url(actor_id: str) -> str:
    return f"{_APIFY_BASE}/{actor_id}/run-sync-get-dataset-items"

_api_token: str | None = None
_calls_today: int = 0
_calls_date: str = ""
_max_items: int = 50

SETTINGS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "data", "apify_settings.json"
)

SORT_MAP = {
    "relevance": "relevance",
    "price_asc": "priceAsc",
    "price_desc": "priceDesc",
    "deal": "relevance",
    "newest": "newest",
    "popularity": "relevance",
    "credit": "credit",
    "priceDrop": "priceDrop",
    "priceAsc": "priceAsc",
    "priceDesc": "priceDesc",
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


def _parse_response(resp) -> list[dict]:
    """Extract items list from Apify sync run response."""
    items_raw = resp.json()
    if isinstance(items_raw, dict):
        items_raw = items_raw.get("items", items_raw.get("data", items_raw.get("results", [])))
    if not isinstance(items_raw, list):
        return []
    return items_raw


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
        "keyword": keyword,
        "maxItems": _max_items,
        "detailLevel": "summary",
    }
    sort_val = SORT_MAP.get(sort, "relevance")
    payload["sortBy"] = sort_val
    if min_price is not None:
        payload["priceMin"] = int(min_price)
    if max_price is not None:
        payload["priceMax"] = int(max_price)
    if publish_days is not None:
        payload["publishedWithinDays"] = str(publish_days)
    quick_filters = []
    if personal_only:
        quick_filters.append("filterPersonal")
    if free_shipping:
        quick_filters.append("filterFreePostage")
    if brand_new:
        quick_filters.append("filterNew")
    if inspected_only:
        quick_filters.append("inspectedPhone")
    if quick_filters:
        payload["quickFilters"] = quick_filters
    if region:
        payload["regionIds"] = [region]

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                _run_url(ACTOR_SEARCH),
                json=payload,
                headers=_headers(),
            )
        if resp.status_code in (401, 403, 429):
            log.warning("Apify search: HTTP %d - falling back", resp.status_code)
            return None
        if resp.status_code in (200, 201):
            _increment_calls()
            return [normalize_item(it) for it in _parse_response(resp)]
        log.warning("Apify search: HTTP %d", resp.status_code)
        return None
    except Exception as e:
        log.warning("Apify search error: %s: %s", type(e).__name__, e)
        return None


async def get_item_detail(item_id: str) -> dict | None:
    """Fetch full item detail via zen-studio item detail actor."""
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                _run_url(ACTOR_ITEM),
                json={"startUrls": [str(item_id)]},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items = _parse_response(resp)
            if items:
                return normalize_item(items[0])
        log.warning("Apify item detail %s: HTTP %d", item_id, resp.status_code)
        return None
    except Exception as e:
        log.warning("Apify item detail error: %s: %s", type(e).__name__, e)
        return None


async def batch_lookup(item_ids: list[str]) -> dict[str, dict]:
    """Batch lookup via item detail actor (accepts multiple IDs)."""
    if not is_configured() or not item_ids:
        return {}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                _run_url(ACTOR_ITEM),
                json={"startUrls": [str(iid) for iid in item_ids]},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items_raw = _parse_response(resp)
            return {str(_extract_id(it)): normalize_item(it) for it in items_raw}
        log.warning("Apify batch: HTTP %d", resp.status_code)
        return {}
    except Exception as e:
        log.warning("Apify batch error: %s: %s", type(e).__name__, e)
        return {}


async def lookup_url(url: str) -> list[dict] | None:
    """Look up item by URL via the item detail actor."""
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                _run_url(ACTOR_ITEM),
                json={"startUrls": [url]},
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            items = _parse_response(resp)
            return [normalize_item(it) for it in items] if items else None
        return None
    except Exception as e:
        log.warning("Apify URL lookup error: %s: %s", type(e).__name__, e)
        return None


async def seller_storefront(seller_id: str, max_items: int = 50) -> dict | None:
    """Fetch seller profile + listings via zen-studio seller actor.
    Returns {"profile": {...}, "items": [...]} or None."""
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                _run_url(ACTOR_SELLER),
                json={
                    "sellerInputs": [str(seller_id)],
                    "includeListings": True,
                    "includeReviews": False,
                    "deepListings": True,
                    "maxListings": max_items,
                    "maxReviews": 0,
                },
                headers=_headers(),
            )
        if resp.status_code in (200, 201):
            _increment_calls()
            rows = _parse_response(resp)
            if not rows:
                return None
            profile_row = rows[0] if rows else {}
            seller_info = profile_row.get("seller", profile_row)
            if not isinstance(seller_info, dict):
                seller_info = profile_row
            profile = {
                "seller_id": str(seller_info.get("userId") or seller_info.get("sellerId") or seller_info.get("id") or seller_id),
                "name": seller_info.get("nick") or seller_info.get("nickname") or seller_info.get("sellerNick") or seller_info.get("userName") or "",
                "avatar": seller_info.get("avatar") or seller_info.get("headIcon") or seller_info.get("headUrl") or "",
                "bio": seller_info.get("desc") or seller_info.get("bio") or seller_info.get("signature") or "",
                "location": seller_info.get("area") or seller_info.get("location") or seller_info.get("city") or "",
                "credit": str(seller_info.get("creditLevel") or seller_info.get("credit") or seller_info.get("zhimaCredit") or ""),
                "total_items": 0,
            }
            if profile["avatar"] and profile["avatar"].startswith("//"):
                profile["avatar"] = "https:" + profile["avatar"]
            # Collect item rows (deepListings returns them as separate rows)
            items = []
            for row in rows:
                if row.get("itemId") or row.get("id") or row.get("title"):
                    normalized = normalize_item(row)
                    if normalized.get("id") and normalized.get("title"):
                        items.append(normalized)
            # Also check nested listings array
            for row in rows:
                for li in row.get("listings", []):
                    normalized = normalize_item(li)
                    if normalized.get("id") and normalized.get("title"):
                        items.append(normalized)
            seen = set()
            unique = []
            for it in items:
                if it["id"] not in seen:
                    seen.add(it["id"])
                    unique.append(it)
            profile["total_items"] = len(unique)
            return {"profile": profile, "items": unique}
        log.warning("Apify seller %s: HTTP %d", seller_id, resp.status_code)
        return None
    except Exception as e:
        log.warning("Apify seller error: %s: %s", type(e).__name__, e)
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
