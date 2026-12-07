"""Headless Playwright smoke test: search renders cards with zero JS errors.

Uses a realistic payload matching the shape returned by Apify/RapidAPI normalizers
plus the enrichment fields added by routes._build_response.
"""
import threading
import time

import pytest
import uvicorn

pytestmark = pytest.mark.skipif(
    not pytest.importorskip("playwright", reason="playwright not installed"),
    reason="playwright not installed",
)

REAL_PAYLOAD = {
    "items": [
        {
            "id": "839201746821",
            "title": "Nike Air Max 90 二手运动鞋 男款 白色",
            "price": 299.0,
            "images": [
                "https://img.alicdn.com/imgextra/i4/2215501924123/O1CN01abc123.jpg"
            ],
            "seller": "运动鞋铺",
            "seller_id": "2215501924123",
            "location": "上海",
            "status": "on_sale",
            "url": "https://www.goofish.com/item?id=839201746821",
            "description": "Nike Air Max 90 正品 九成新 US10 偏小半码",
            "source": "rapidapi",
            "condition": "九成新",
            "price_gbp": 32.89,
            "deal_score": 25,
            "saved": False,
        },
        {
            "id": "839201746822",
            "title": "Lacoste Polo Shirt 拉科斯特 经典款",
            "price": None,
            "images": [],
            "seller": "",
            "seller_id": "",
            "location": "",
            "status": "on_sale",
            "url": "https://www.goofish.com/item?id=839201746822",
            "description": "",
            "source": "apify",
            "price_gbp": None,
            "deal_score": None,
            "saved": False,
        },
        {
            "id": "839201746823",
            "title": "Nike Dunk Low 全新",
            "price": 450.0,
            "images": None,
            "seller": "鞋迷",
            "seller_id": "12345",
            "location": "北京",
            "status": "sold",
            "url": "",
            "description": None,
            "source": "rapidapi",
            "condition": "全新",
            "specs": {"尺码": "42", "颜色": "白黑"},
            "price_gbp": 49.5,
            "deal_score": 0,
            "saved": True,
        },
    ],
    "total": 3,
    "page": 1,
    "query_translated": "耐克",
    "discovered": 3,
    "session": "guest",
    "rate": 0.11,
    "apify": {"active": True, "calls_today": 2},
    "rapidapi": {"active": True, "calls_today": 5},
}


@pytest.fixture(scope="module")
def mock_server(tmp_path_factory):
    """Start a FastAPI app serving the frontend with mocked API endpoints."""
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import JSONResponse
    import pathlib

    app = FastAPI()

    @app.get("/api/search")
    async def mock_search():
        return JSONResponse(REAL_PAYLOAD)

    @app.get("/api/session/status")
    async def mock_session():
        return JSONResponse({"status": "guest"})

    @app.get("/api/deals")
    async def mock_deals():
        return JSONResponse({"items": [], "total": 0})

    @app.get("/api/apify/status")
    async def mock_apify():
        return JSONResponse({"active": True, "calls_today": 2})

    @app.get("/api/rapidapi/status")
    async def mock_rapidapi():
        return JSONResponse({"active": True, "calls_today": 5})

    frontend_dir = str(pathlib.Path(__file__).resolve().parent.parent / "frontend")
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="static")

    port = 1213
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    time.sleep(1.5)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True


def test_search_renders_cards_no_js_errors(mock_server):
    from playwright.sync_api import sync_playwright

    js_errors = []
    console_errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on("pageerror", lambda err: js_errors.append(str(err)))
        page.on("console", lambda msg: console_errors.append(f"[{msg.type}] {msg.text}") if msg.type == "error" else None)

        page.goto(mock_server)
        page.fill("#searchInput", "Nike")
        page.press("#searchInput", "Enter")
        page.wait_for_selector(".product-card", timeout=8000)

        cards = page.query_selector_all(".product-card")
        assert len(cards) == 3, f"Expected 3 product cards, got {len(cards)}"

        translate_badge = page.query_selector("#translateBadge:not(.hidden)")
        assert translate_badge is not None, "Translated query badge should be visible"

        assert len(js_errors) == 0, f"JS page errors: {js_errors}"
        real_errors = [e for e in console_errors if "favicon" not in e.lower()]
        assert len(real_errors) == 0, f"Console errors: {real_errors}"

        browser.close()
