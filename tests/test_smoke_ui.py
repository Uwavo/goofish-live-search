"""Headless Playwright smoke test: search renders cards with zero JS errors."""
import json
import threading
import time

import pytest
import uvicorn

pytestmark = pytest.mark.skipif(
    not pytest.importorskip("playwright", reason="playwright not installed"),
    reason="playwright not installed",
)


@pytest.fixture(scope="module")
def mock_server(tmp_path_factory):
    """Start the FastAPI app on a free port with a mocked /api/search."""
    from unittest.mock import patch

    mock_response = {
        "items": [
            {
                "id": "12345",
                "title": "Nike Air Max 90",
                "price": 299.0,
                "images": ["https://example.com/shoe.jpg"],
                "seller": "test_seller",
                "location": "Shanghai",
                "source": "rapidapi",
                "condition": "Used",
            }
        ],
        "total": 1,
        "session": "guest",
        "rate": 0.11,
    }

    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import JSONResponse
    import pathlib

    app = FastAPI()

    @app.get("/api/search")
    async def mock_search():
        return JSONResponse(mock_response)

    @app.get("/api/session/status")
    async def mock_session():
        return JSONResponse({"status": "guest"})

    @app.get("/api/deals")
    async def mock_deals():
        return JSONResponse({"items": [], "total": 0})

    @app.get("/api/apify/status")
    async def mock_apify():
        return JSONResponse({"active": False, "calls_today": 0})

    @app.get("/api/rapidapi/status")
    async def mock_rapidapi():
        return JSONResponse({"active": False, "calls_today": 0})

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

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on("pageerror", lambda err: js_errors.append(str(err)))

        page.goto(mock_server)
        page.fill("#searchInput", "Nike")
        page.press("#searchInput", "Enter")
        page.wait_for_selector(".product-card", timeout=8000)

        cards = page.query_selector_all(".product-card")
        assert len(cards) >= 1, "Expected at least one product card"
        assert len(js_errors) == 0, f"JS errors on page: {js_errors}"

        browser.close()
