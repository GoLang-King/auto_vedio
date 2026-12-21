import io
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from storyvision.adapters.assets import search
from storyvision.api.production import public_references


def test_openverse_keeps_attribution_and_filters_source(monkeypatch):
    base = dict(title="Street", creator="Artist", license="by", license_version="4.0",
                foreign_landing_url="https://example.org/attribution")
    rows = [base, dict(base, license="by-nc"), dict(base, creator=""),
            dict(base, foreign_landing_url="javascript:void(0)")]
    def opened(req, timeout):
        assert req.full_url.startswith("https://api.openverse.org/v1/images/")
        return io.BytesIO(json.dumps({"results": rows}).encode())
    monkeypatch.setattr(search, "build_opener", lambda _: SimpleNamespace(open=opened))
    result, = search.openverse_images("rain", limit=8)
    assert result.author == "Artist"
    assert result.license_url == "https://creativecommons.org/licenses/by/4.0/"


def test_openverse_does_not_replace_video_and_reports_provider(monkeypatch):
    def busy(*args, **kwargs):
        raise search.CommonsSearchBusy("busy")
    monkeypatch.setattr(search, "commons_search", busy)
    monkeypatch.setattr(search, "openverse_images", lambda _: [])
    assert public_references("rain", "image") == {
        "provider": "openverse", "fallback": True, "items": []}
    with pytest.raises(HTTPException) as err:
        public_references("rain", "video")
    assert err.value.status_code == 503
    assert err.value.headers["Retry-After"] == "60"


def test_openverse_used_when_commons_returns_no_eligible_images(monkeypatch):
    monkeypatch.setattr(search, "commons_search", lambda *a, **kw: [])
    row = search.Asset("Found", "openverse", "image", "CC0-1.0")
    monkeypatch.setattr(search, "openverse_images", lambda _: [row])
    assert public_references("rain", "image")["items"][0]["title"] == "Found"
    assert public_references("rain", "video")["provider"] == "wikimedia"
