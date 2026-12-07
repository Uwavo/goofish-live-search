"""Headless Playwright smoke test: infinite scroll renders cards with zero JS errors.

Uses a realistic payload with offset/limit slicing to verify the
IntersectionObserver-based infinite scroll works end-to-end.
"""
import threading
import time

import pytest
import uvicorn

pytestmark = pytest.mark.skipif(
    not pytest.importorskip("playwright", reason="playwright not installed"),
    reason="playwright not installed",
)


def _make_items(start, count, source="rapidapi"):
    return [
        {
            "id": str(8000 + start + i),
            "title": f"Nike Air Max {start + i} 二手运动鞋",
            "price": 100.0 + i * 10,
            "images": ["https://img.alicdn.com/imgextra/example.jpg"] if i % 3 != 0 else [],
            "seller": f"seller_{start + i}" if i % 4 != 0 else "",
            "seller_id": str(start + i),
            "location": "上海" if i % 2 == 0 else "",
            "status": "on_sale",
            "url": f"https://www.goofish.com/item?id={8000 + start + i}",
            "description": f"Description {start + i}" if i % 2 == 0 else "",
            "source": source,
            "condition": "九成新" if i % 3 == 0 else "",
            "price_gbp": round((100.0 + i * 10) * 0.11, 2),
            "deal_score": (i * 5) if i % 2 == 0 else None,
            "saved": False,
        }
        for i in range(count)
    ]


POOL = _make_items(0, 36)


@pytest.fixture(scope="module")
def mock_server(tmp_path_factory):
    from fastapi import FastAPI, Query
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import JSONResponse
    import pathlib

    app = FastAPI()

    @app.get("/api/search")
    async def mock_search(
        q: str = "Nike",
        offset: int = Query(0),
        limit: int = Query(12),
    ):
        sliced = POOL[offset:offset + limit]
        has_more = (offset + limit) < len(POOL)
        return JSONResponse({
            "items": sliced,
            "total": len(POOL),
            "page": 1,
            "has_more": has_more,
            "api_calls_used": 0 if offset > 0 else 1,
            "query_translated": "耐克",
            "discovered": len(sliced),
            "session": "guest",
            "rate": 0.11,
            "apify": {"active": True, "calls_today": 1},
            "rapidapi": {"active": True, "calls_today": 1},
        })

    @app.get("/api/session/status")
    async def mock_session():
        return JSONResponse({"status": "guest"})

    @app.get("/api/deals")
    async def mock_deals():
        return JSONResponse({"items": [], "total": 0})

    @app.get("/api/apify/status")
    async def mock_apify():
        return JSONResponse({"active": True, "calls_today": 1})

    @app.get("/api/rapidapi/status")
    async def mock_rapidapi():
        return JSONResponse({"active": True, "calls_today": 1})

    SELLER_POOL = _make_items(100, 24)

    @app.get("/api/seller/{seller_id}")
    async def mock_seller(
        seller_id: str,
        offset: int = Query(0),
        limit: int = Query(12),
    ):
        sliced = SELLER_POOL[offset:offset + limit]
        return JSONResponse({
            "type": "seller",
            "seller_id": seller_id,
            "profile": {
                "seller_id": seller_id,
                "name": "TestSeller",
                "avatar": "",
                "bio": "Great seller",
                "location": "Shanghai",
                "credit": "5",
                "total_items": len(SELLER_POOL),
            },
            "items": sliced,
            "has_more": (offset + limit) < len(SELLER_POOL),
            "total": len(SELLER_POOL),
        })

    frontend_dir = str(pathlib.Path(__file__).resolve().parent.parent / "frontend")
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="static")

    port = 1214
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(1.5)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_infinite_scroll_no_js_errors(mock_server):
    from playwright.sync_api import sync_playwright

    js_errors = []
    console_errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.on("pageerror", lambda err: js_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(f"[{msg.type}] {msg.text}") if msg.type == "error" else None)

        page.goto(mock_server)
        page.fill("#searchInput", "Nike")
        page.press("#searchInput", "Enter")
        page.wait_for_selector(".product-card", timeout=8000)

        # First wave: 12 cards
        cards = page.query_selector_all(".product-card")
        assert len(cards) >= 12, f"Expected >=12 cards on first wave, got {len(cards)}"

        # Scroll to trigger second wave
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1500)

        cards = page.query_selector_all(".product-card")
        assert len(cards) >= 24, f"Expected >=24 cards after scroll, got {len(cards)}"

        # Verify no duplicate data-item-id attributes
        item_ids = page.evaluate("""
            () => Array.from(document.querySelectorAll('.product-card'))
                .map(c => c.dataset.itemId)
        """)
        assert len(item_ids) == len(set(item_ids)), "Duplicate card IDs found"

        assert len(js_errors) == 0, f"JS page errors: {js_errors}"
        real_errors = [e for e in console_errors if "favicon" not in e.lower() and "404" not in e and "Failed to load resource" not in e]
        assert len(real_errors) == 0, f"Console errors: {real_errors}"

        browser.close()
