"""Tests for seller storefront profile + infinite scroll pagination."""
import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient


def _make_seller_pool(n):
    return [
        {
            "id": str(5000 + i),
            "title": f"Seller Item {i}",
            "price": 50.0 + i,
            "images": [f"https://img.example.com/s{i}.jpg"],
            "seller": "test_seller",
            "seller_id": "12345",
            "seller_avatar": "https://img.example.com/avatar.jpg",
            "location": "Beijing",
            "status": "on_sale",
            "url": f"https://www.goofish.com/item?id={5000 + i}",
            "description": f"Seller item desc {i}",
            "source": "rapidapi",
        }
        for i in range(n)
    ]


MOCK_PROFILE = {
    "seller_id": "12345",
    "name": "TestSeller",
    "avatar": "https://img.example.com/avatar.jpg",
    "bio": "Great seller",
    "location": "Beijing",
    "credit": "5",
    "total_items": 30,
}


@pytest.fixture
def client():
    from backend.main import app
    return TestClient(app)


class TestSellerProfile:

    def test_seller_returns_profile_and_items(self, client):
        pool = _make_seller_pool(30)
        mock_result = {"profile": MOCK_PROFILE, "items": pool}
        with patch("backend.routes.rapidapi_is_configured", return_value=True), \
             patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=mock_result):
            resp = client.get("/api/seller/12345?offset=0&limit=12")
        data = resp.json()
        assert resp.status_code == 200
        assert "profile" in data
        assert data["profile"]["name"] == "TestSeller"
        assert data["profile"]["avatar"] == "https://img.example.com/avatar.jpg"
        assert len(data["items"]) == 12
        assert data["has_more"] is True
        assert data["total"] == 30

    def test_seller_second_page(self, client):
        pool = _make_seller_pool(30)
        mock_result = {"profile": MOCK_PROFILE, "items": pool}
        with patch("backend.routes.rapidapi_is_configured", return_value=True), \
             patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=mock_result):
            resp = client.get("/api/seller/12345?offset=12&limit=12")
        data = resp.json()
        assert len(data["items"]) == 12
        assert data["has_more"] is True

    def test_seller_last_page(self, client):
        pool = _make_seller_pool(30)
        mock_result = {"profile": MOCK_PROFILE, "items": pool}
        with patch("backend.routes.rapidapi_is_configured", return_value=True), \
             patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=mock_result):
            resp = client.get("/api/seller/12345?offset=24&limit=12")
        data = resp.json()
        assert len(data["items"]) == 6
        assert data["has_more"] is False

    def test_seller_no_duplicates_across_pages(self, client):
        pool = _make_seller_pool(30)
        mock_result = {"profile": MOCK_PROFILE, "items": pool}
        all_ids = []
        for wave in range(3):
            offset = wave * 12
            with patch("backend.routes.rapidapi_is_configured", return_value=True), \
                 patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=mock_result):
                resp = client.get(f"/api/seller/12345?offset={offset}&limit=12")
            all_ids.extend(item["id"] for item in resp.json()["items"])
        assert len(all_ids) == len(set(all_ids))

    def test_seller_cached_serves_from_cache(self, client):
        pool = _make_seller_pool(20)
        cached = {"profile": MOCK_PROFILE, "items": pool}
        with patch("backend.routes.get_cached", return_value=cached):
            resp = client.get("/api/seller/12345?offset=0&limit=12")
        data = resp.json()
        assert resp.status_code == 200
        assert len(data["items"]) == 12
        assert data["profile"]["name"] == "TestSeller"

    def test_empty_seller_returns_200_not_404(self, client):
        with patch("backend.routes.get_cached", return_value=None), \
             patch("backend.routes.rapidapi_is_configured", return_value=True), \
             patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=None), \
             patch("backend.routes.apify_is_configured", return_value=False):
            resp = client.get("/api/seller/2222819406010")
        assert resp.status_code == 200
        data = resp.json()
        assert data["profile"]["seller_id"] == "2222819406010"
        assert data["items"] == []
        assert data["has_more"] is False

    def test_url_lookup_seller_returns_200(self, client):
        pool = _make_seller_pool(5)
        mock_result = {"profile": MOCK_PROFILE, "items": pool}
        with patch("backend.routes.rapidapi_is_configured", return_value=True), \
             patch("backend.routes.rapidapi_seller_items", new_callable=AsyncMock, return_value=mock_result):
            resp = client.get("/api/lookup/url?url=https://goofish.com/personal?userId=2222819406010")
        assert resp.status_code == 200
        data = resp.json()
        assert data["type"] == "seller"
        assert "profile" in data
