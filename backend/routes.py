from fastapi import APIRouter, HTTPException, Header, Query
from pydantic import BaseModel, Field
from typing import Optional

from backend.browser_engine import (
    clear_session,
    get_context,
    get_session_status,
    is_browser_ready,
    is_verified_connected,
    open_login_window,
    search_authenticated,
)
from backend.cache import cache_key, get_cached, set_cached
from backend.config import CNY_TO_GBP_RATE, SPAM_KEYWORDS
from backend.currency import cny_to_gbp
from backend.deals import compute_deal_score, get_saved_deals, get_saved_ids, remove_deal, save_deal
from backend.discovery import discover_items_with_browser
from backend.normalizer import filter_by_price
from backend.apify_client import (
    batch_lookup as apify_batch_lookup,
    get_item_detail as apify_get_detail,
    get_status as apify_get_status,
    is_configured as apify_is_configured,
    lookup_url as apify_lookup_url,
    search_listings as apify_search,
    seller_storefront as apify_seller_storefront,
    set_api_token as apify_set_token,
    set_max_items as apify_set_max_items,
)
from backend.rapidapi_client import (
    get_item_detail as rapidapi_get_detail,
    get_status as rapidapi_get_status,
    is_configured as rapidapi_is_configured,
    search_listings as rapidapi_search,
    seller_items as rapidapi_seller_items,
    set_api_key as rapidapi_set_key,
    set_page_size as rapidapi_set_page_size,
)
from backend.translator import translate_query

import asyncio
import re

_GOOFISH_ITEM_RE = re.compile(r"goofish\.com/item\?id=(\d+)")
_GOOFISH_SELLER_RE = re.compile(r"goofish\.com/people/(\w+)")
_GOOFISH_SELLER_ALT_RE = re.compile(r"goofish\.com/personal\?userId=(\w+)")

router = APIRouter(prefix="/api")


def _require_xhr(x_requested_with: Optional[str]) -> None:
    if x_requested_with != "XMLHttpRequest":
        raise HTTPException(status_code=403, detail="Missing or invalid X-Requested-With header")


@router.get("/health")
async def health():
    return {
        "status": "ok",
        "browser": await is_browser_ready(),
        "session": get_session_status(),
    }


@router.get("/session/status")
async def session_status():
    return {"status": get_session_status()}


@router.post("/session/login")
async def session_login(x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    result = await open_login_window()
    return result


@router.post("/session/logout")
async def session_logout(x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    await clear_session()
    return {"status": "guest"}


SCROLL_PAGE_SIZE = 12


@router.get("/search")
async def search(
    q: str = Query(..., min_length=1),
    min_price: float | None = Query(None, ge=0),
    max_price: float | None = Query(None, ge=0),
    include_sold: bool = Query(False),
    sort: str = Query("relevance"),
    category: str = Query("all"),
    filter_spam: bool = Query(True),
    page: int = Query(1, ge=1),
    offset: int = Query(0, ge=0),
    limit: int = Query(SCROLL_PAGE_SIZE, ge=1, le=50),
    personal_only: bool = Query(False),
    free_shipping: bool = Query(False),
    brand_new: bool = Query(False),
    inspected_only: bool = Query(False),
    publish_days: int | None = Query(None),
    no_cache: bool = Query(False),
):
    pool_key = cache_key("search_v11", {
        "q": q, "include_sold": include_sold, "cat": category,
        "min": min_price, "max": max_price, "sort": sort, "spam": filter_spam,
        "personal": personal_only, "freeship": free_shipping,
        "new": brand_new, "inspected": inspected_only, "pubdays": publish_days,
    })
    api_calls_used = 0

    pool = get_cached(pool_key) if not no_cache else None

    if pool is None:
        translated = translate_query(q)

        if category != "all":
            from backend.config import CATEGORIES
            cat_term = CATEGORIES.get(category, "")
            if cat_term:
                translated = f"{translated} {cat_term}"

        items = None
        source = "bing_search"

        if is_verified_connected():
            items = await search_authenticated(translated)
            if items:
                source = "goofish_live"

        if not items:
            api_kwargs = dict(
                min_price=min_price, max_price=max_price, sort=sort,
                personal_only=personal_only, free_shipping=free_shipping,
                brand_new=brand_new, inspected_only=inspected_only,
                publish_days=publish_days,
            )
            coros = []
            if apify_is_configured():
                coros.append(apify_search(translated, page=page, **api_kwargs))
            if rapidapi_is_configured():
                coros.append(rapidapi_search(translated, page=page, **api_kwargs))
            if coros:
                api_calls_used = len(coros)
                api_results = await asyncio.gather(*coros, return_exceptions=True)
                merged: dict[str, dict] = {}
                for r in api_results:
                    if isinstance(r, (Exception, type(None))):
                        continue
                    for item in r:
                        iid = item.get("id", "")
                        if not iid:
                            continue
                        existing = merged.get(iid)
                        if existing is None:
                            merged[iid] = item
                        elif not existing.get("price") and item.get("price"):
                            merged[iid] = item
                        elif not existing.get("images") and item.get("images"):
                            merged[iid] = item
                if merged:
                    items = list(merged.values())
                    source = "apify" if apify_is_configured() else "rapidapi"

        if not items:
            try:
                ctx = get_context()
                if not ctx:
                    raise HTTPException(status_code=503, detail="Browser not ready")
                items = await discover_items_with_browser(ctx, translated, original_query=q, max_items=20)
                source = "bing_search"
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Discovery failed: {exc}")

        if not items:
            items = []

        if not include_sold:
            items = [i for i in items if i.get("status") != "sold"]

        all_prices = [i["price"] for i in items if i.get("price")]
        saved = get_saved_ids()
        for item in items:
            item["price_gbp"] = cny_to_gbp(item.get("price"))
            item["deal_score"] = compute_deal_score(item.get("price"), all_prices)
            item["saved"] = item.get("id", "") in saved
            item.setdefault("source", source)

        pool = _post_process(items, min_price, max_price, sort, filter_spam)
        set_cached(pool_key, pool)
    else:
        translated = translate_query(q)

    # Expand pool when user scrolls past the end
    if offset >= len(pool) and len(pool) > 0:
        expand_items = await _expand_pool(q, translated, pool, sort, api_kwargs={
            "min_price": min_price, "max_price": max_price,
            "personal_only": personal_only, "free_shipping": free_shipping,
            "brand_new": brand_new, "inspected_only": inspected_only,
            "publish_days": publish_days,
        })
        if expand_items:
            existing_ids = {i.get("id") for i in pool}
            new_items = [i for i in expand_items if i.get("id") and i["id"] not in existing_ids]
            if new_items:
                all_prices = [i["price"] for i in pool + new_items if i.get("price")]
                saved = get_saved_ids()
                for item in new_items:
                    item["price_gbp"] = cny_to_gbp(item.get("price"))
                    item["deal_score"] = compute_deal_score(item.get("price"), all_prices)
                    item["saved"] = item.get("id", "") in saved
                new_items = _post_process(new_items, min_price, max_price, sort, filter_spam)
                pool.extend(new_items)
                set_cached(pool_key, pool)
                api_calls_used += 1

    sliced = pool[offset:offset + limit]
    has_more = (offset + limit) < len(pool)
    return _build_response(sliced, q, translated, page, total=len(pool), has_more=has_more, api_calls_used=api_calls_used)


def _post_process(items, min_price, max_price, sort, filter_spam):
    items = filter_by_price(items, min_price, max_price)
    if filter_spam:
        items = [i for i in items if not any(kw in ((i.get("title") or "") + (i.get("description") or "")).lower() for kw in SPAM_KEYWORDS)]
    if sort == "price_asc":
        items.sort(key=lambda x: x.get("price") or float("inf"))
    elif sort == "price_desc":
        items.sort(key=lambda x: x.get("price") or 0, reverse=True)
    elif sort == "deal":
        items.sort(key=lambda x: x.get("deal_score") or 0, reverse=True)
    return items


EXPAND_SORTS = ["newest", "price_asc", "price_desc", "popularity"]


async def _expand_pool(q: str, translated: str, existing_pool: list, current_sort: str, *, api_kwargs: dict) -> list:
    """Fetch additional items using alternate sort orders to expand the pool."""
    existing_ids = {i.get("id") for i in existing_pool}
    tried_sorts = {current_sort}
    all_new = []

    for alt_sort in EXPAND_SORTS:
        if alt_sort in tried_sorts:
            continue
        tried_sorts.add(alt_sort)

        coros = []
        kw = {**api_kwargs, "sort": alt_sort}
        if rapidapi_is_configured():
            coros.append(rapidapi_search(translated, page=1, **kw))
        if apify_is_configured():
            coros.append(apify_search(q, page=1, **kw))
        if not coros:
            break

        results = await asyncio.gather(*coros, return_exceptions=True)
        for r in results:
            if isinstance(r, (Exception, type(None))):
                continue
            for item in r:
                iid = item.get("id", "")
                if iid and iid not in existing_ids:
                    existing_ids.add(iid)
                    all_new.append(item)

        if len(all_new) >= 24:
            break

    return all_new


def _build_response(items, q, translated, page, *, total=None, has_more=False, api_calls_used=0):
    return {
        "items": items,
        "total": total if total is not None else len(items),
        "page": page,
        "has_more": has_more,
        "api_calls_used": api_calls_used,
        "query_translated": translated if translated != q else None,
        "discovered": len(items),
        "session": get_session_status(),
        "rate": CNY_TO_GBP_RATE,
        "apify": apify_get_status(),
        "rapidapi": rapidapi_get_status(),
    }


@router.get("/search/live")
async def search_live(
    q: str = Query(..., min_length=1),
    min_price: float | None = Query(None, ge=0),
    max_price: float | None = Query(None, ge=0),
    sort: str = Query("relevance"),
    category: str = Query("all"),
    filter_spam: bool = Query(True),
):
    if not is_verified_connected():
        raise HTTPException(
            status_code=401,
            detail="You need to sign in via Alipay first to unlock Full Access.",
        )

    translated = translate_query(q)
    if category != "all":
        from backend.config import CATEGORIES
        cat_term = CATEGORIES.get(category, "")
        if cat_term:
            translated = f"{translated} {cat_term}"

    items = await search_authenticated(translated)
    if not items:
        items = []

    all_prices = [i["price"] for i in items if i.get("price")]
    saved = get_saved_ids()
    for item in items:
        item["price_gbp"] = cny_to_gbp(item.get("price"))
        item["deal_score"] = compute_deal_score(item.get("price"), all_prices)
        item["saved"] = item.get("id", "") in saved
        item["source"] = "goofish_live"

    items = _post_process(items, min_price, max_price, sort, filter_spam)
    return _build_response(items, q, translated, 1)


class DealItem(BaseModel):
    id: str = Field(..., min_length=1, max_length=64)
    title: str = Field("", max_length=500)
    price: Optional[float] = None
    url: str = Field("", max_length=1000)
    description: str = Field("", max_length=2000)
    images: list[str] = Field(default_factory=list)
    seller: str = Field("", max_length=200)
    location: str = Field("", max_length=200)
    source: str = Field("", max_length=50)
    deal_score: Optional[int] = None
    price_gbp: Optional[float] = None
    status: str = Field("on_sale", max_length=20)


class SaveDealRequest(BaseModel):
    item: DealItem


@router.post("/deals/save")
async def api_save_deal(req: SaveDealRequest, x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    save_deal(req.item.model_dump())
    return {"ok": True}


@router.delete("/deals/{item_id}")
async def api_remove_deal(item_id: str, x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    remove_deal(item_id)
    return {"ok": True}


@router.get("/deals")
async def api_get_deals():
    deals = get_saved_deals()
    for d in deals:
        d["price_gbp"] = cny_to_gbp(d.get("price"))
        d["saved"] = True
    return {"items": deals, "total": len(deals)}


# ── Apify Settings ──

@router.get("/apify/status")
async def apify_status():
    return apify_get_status()


class ApifyTokenRequest(BaseModel):
    token: str | None = Field(None, max_length=200)
    max_items: int | None = Field(None, ge=1, le=50)


@router.post("/apify/settings")
async def apify_settings(req: ApifyTokenRequest, x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    if req.token is not None:
        apify_set_token(req.token)
    if req.max_items is not None:
        apify_set_max_items(req.max_items)
    return apify_get_status()


# ── RapidAPI Settings ──

@router.get("/rapidapi/status")
async def rapidapi_status():
    return rapidapi_get_status()


class RapidApiKeyRequest(BaseModel):
    key: str | None = Field(None, max_length=200)
    page_size: int | None = Field(None, ge=1, le=30)


@router.post("/rapidapi/settings")
async def rapidapi_settings(req: RapidApiKeyRequest, x_requested_with: Optional[str] = Header(None)):
    _require_xhr(x_requested_with)
    if req.key is not None:
        rapidapi_set_key(req.key)
    if req.page_size is not None:
        rapidapi_set_page_size(req.page_size)
    return rapidapi_get_status()


# ── URL Lookup & Seller Storefront ──

def detect_url_type(url: str) -> tuple[str, str]:
    m = _GOOFISH_ITEM_RE.search(url)
    if m:
        return "item", m.group(1)
    m = _GOOFISH_SELLER_RE.search(url)
    if m:
        return "seller", m.group(1)
    m = _GOOFISH_SELLER_ALT_RE.search(url)
    if m:
        return "seller", m.group(1)
    if "goofish.com" in url:
        return "unknown", url
    return "none", ""


@router.get("/lookup/url")
async def lookup_url(url: str = Query(..., min_length=5, max_length=500)):
    url_type, url_id = detect_url_type(url)
    if url_type == "none":
        raise HTTPException(status_code=400, detail="Not a Goofish URL")

    if url_type == "item":
        key = cache_key("lookup_v1", {"item": url_id})
        cached = get_cached(key)
        if cached is not None:
            return {"type": "item", "items": cached}
        detail = await apify_get_detail(url_id)
        if not detail:
            detail = await rapidapi_get_detail(url_id)
        items = [detail] if detail else []
        if not items:
            items_from_url = await apify_lookup_url(url)
            if items_from_url:
                items = items_from_url
        if items:
            saved = get_saved_ids()
            all_prices = [i["price"] for i in items if i.get("price")]
            for item in items:
                item["price_gbp"] = cny_to_gbp(item.get("price"))
                item["deal_score"] = compute_deal_score(item.get("price"), all_prices)
                item["saved"] = item.get("id", "") in saved
            set_cached(key, items)
        return {"type": "item", "items": items}

    if url_type == "seller":
        return await _seller_lookup(url_id)

    items = await apify_lookup_url(url)
    if items:
        return {"type": "item", "items": items}
    raise HTTPException(status_code=404, detail="Could not resolve URL")


SELLER_PAGE_SIZE = 12


@router.get("/seller/{seller_id}")
async def seller_store(
    seller_id: str,
    offset: int = Query(0, ge=0),
    limit: int = Query(SELLER_PAGE_SIZE, ge=1, le=50),
):
    return await _seller_lookup(seller_id, offset=offset, limit=limit)


async def _seller_lookup(seller_id: str, *, offset: int = 0, limit: int = SELLER_PAGE_SIZE):
    key = cache_key("seller_v5", {"sid": seller_id})
    cached = get_cached(key)

    if cached is not None:
        profile = cached.get("profile", {"seller_id": seller_id, "name": "", "avatar": "", "bio": "", "location": "", "credit": "", "total_items": len(cached.get("items", []))})
        items = cached.get("items", cached if isinstance(cached, list) else [])
    else:
        result = None
        profile = {"seller_id": seller_id, "name": "", "avatar": "", "bio": "", "location": "", "credit": "", "total_items": 0}
        items = []

        if rapidapi_is_configured():
            result = await rapidapi_seller_items(seller_id, max_items=50)
        if result:
            profile = result["profile"]
            items = result["items"]

        if not items and apify_is_configured():
            apify_result = await apify_seller_storefront(seller_id, max_items=50)
            if apify_result:
                profile = apify_result["profile"]
                items = apify_result["items"]

        if not items:
            empty_profile = {
                "seller_id": seller_id, "name": f"Seller {seller_id}",
                "avatar": "", "bio": "", "location": "", "credit": "", "total_items": 0,
            }
            return {
                "type": "seller", "seller_id": seller_id,
                "profile": empty_profile, "items": [], "has_more": False, "total": 0,
            }

        saved = get_saved_ids()
        all_prices = [i["price"] for i in items if i.get("price")]
        for item in items:
            item["price_gbp"] = cny_to_gbp(item.get("price"))
            item["deal_score"] = compute_deal_score(item.get("price"), all_prices)
            item["saved"] = item.get("id", "") in saved

        profile["total_items"] = len(items)
        set_cached(key, {"profile": profile, "items": items})

    sliced = items[offset:offset + limit]
    has_more = (offset + limit) < len(items)
    return {
        "type": "seller",
        "seller_id": seller_id,
        "profile": profile,
        "items": sliced,
        "has_more": has_more,
        "total": len(items),
    }


@router.get("/item/{item_id}/detail")
async def item_detail(item_id: str):
    detail = await apify_get_detail(item_id)
    if not detail:
        detail = await rapidapi_get_detail(item_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Item detail not available")
    try:
        title = detail.get("title") or ""
        desc = detail.get("description") or ""
        text_to_translate = f"{title}\n---\n{desc}" if desc else title
        if text_to_translate and any("一" <= c <= "鿿" for c in text_to_translate):
            translated = translate_query(text_to_translate)
            if "\n---\n" in translated:
                parts = translated.split("\n---\n", 1)
                detail["title_en"] = parts[0].strip()
                detail["description_en"] = parts[1].strip()
            else:
                detail["title_en"] = translated.strip()
                detail["description_en"] = ""
        else:
            detail["title_en"] = title
            detail["description_en"] = desc
    except Exception:
        detail["title_en"] = ""
        detail["description_en"] = ""
    return detail
