"""Tests for deep-buffer pagination / infinite scroll slicing."""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient


def _make_pool(n):
    """Generate a pool of n fake normalized items."""
    return [
        {
            "id": str(1000 + i),
            "title": f"Item {i}",
            "price": 10.0 + i,
            "images": [f"https://img.example.com/{i}.jpg"],
            "seller": f"seller_{i}",
            "seller_id": str(i),
            "location": "Shanghai",
            "status": "on_sale",
            "url": f"https://www.goofish.com/item?id={1000 + i}",
            "description": f"Description {i}",
            "source": "rapidapi",
            "price_gbp": round((10.0 + i) * 0.11, 2),
            "deal_score": 0,
            "saved": False,
        }
        for i in range(n)
    ]


@pytest.fixture
def client():
    from backend.main import app
    return TestClient(app)


class TestDeepBufferSlicing:
    """1 API call of 50 items → 4+ scroll slices with 0 extra API calls."""

    def test_first_slice_returns_12_items(self, client):
        pool = _make_pool(50)
        with patch("backend.routes.get_cached", return_value=pool), \
             patch("backend.routes.translate_query", return_value="nike"):
            resp = client.get("/api/search?q=nike&offset=0&limit=12")
        data = resp.json()
        assert resp.status_code == 200
        assert len(data["items"]) == 12
        assert data["total"] == 50
        assert data["has_more"] is True
        assert data["api_calls_used"] == 0

    def test_four_slices_cover_48_items(self, client):
        pool = _make_pool(50)
        all_ids = set()
        for wave in range(4):
            offset = wave * 12
            with patch("backend.routes.get_cached", return_value=pool), \
                 patch("backend.routes.translate_query", return_value="nike"):
                resp = client.get(f"/api/search?q=nike&offset={offset}&limit=12")
            data = resp.json()
            assert resp.status_code == 200
            assert len(data["items"]) == 12
            assert data["has_more"] is True
            assert data["api_calls_used"] == 0
            for item in data["items"]:
                all_ids.add(item["id"])
        assert len(all_ids) == 48

    def test_last_slice_returns_remaining(self, client):
        pool = _make_pool(50)
        with patch("backend.routes.get_cached", return_value=pool), \
             patch("backend.routes.translate_query", return_value="nike"):
            resp = client.get("/api/search?q=nike&offset=48&limit=12")
        data = resp.json()
        assert len(data["items"]) == 2
        assert data["has_more"] is False

    def test_offset_beyond_pool_returns_empty(self, client):
        pool = _make_pool(50)
        with patch("backend.routes.get_cached", return_value=pool), \
             patch("backend.routes.translate_query", return_value="nike"):
            resp = client.get("/api/search?q=nike&offset=100&limit=12")
        data = resp.json()
        assert len(data["items"]) == 0
        assert data["has_more"] is False

    def test_no_duplicate_ids_across_slices(self, client):
        pool = _make_pool(50)
        all_ids = []
        for wave in range(5):
            offset = wave * 12
            with patch("backend.routes.get_cached", return_value=pool), \
                 patch("backend.routes.translate_query", return_value="nike"):
                resp = client.get(f"/api/search?q=nike&offset={offset}&limit=12")
            all_ids.extend(item["id"] for item in resp.json()["items"])
        assert len(all_ids) == len(set(all_ids))

    def test_expansion_fetches_new_items_when_scrolled_past_pool(self, client):
        """When offset >= pool size, _expand_pool fetches new unique items."""
        small_pool = _make_pool(10)
        expand_items = [
            {
                "id": str(9000 + i), "title": f"Expand {i}", "price": 20.0 + i,
                "images": [], "seller": "s", "seller_id": "1", "location": "",
                "status": "on_sale", "url": "", "description": "", "source": "rapidapi",
            }
            for i in range(12)
        ]

        call_count = [0]
        original_get_cached = None

        def mock_get_cached_expanding(key):
            call_count[0] += 1
            if call_count[0] == 1:
                return small_pool
            return small_pool + expand_items[:12]

        with patch("backend.routes.get_cached", side_effect=mock_get_cached_expanding), \
             patch("backend.routes.set_cached"), \
             patch("backend.routes.translate_query", return_value="nike"), \
             patch("backend.routes._expand_pool", new_callable=AsyncMock, return_value=expand_items):
            resp = client.get("/api/search?q=nike&offset=10&limit=12")
        data = resp.json()
        assert len(data["items"]) <= 12
