import random
import re

from storyvision.adapters.crawlers import douyin, net
from storyvision.adapters.crawlers._sm3 import sm3_hexdigest
from storyvision.adapters.crawlers.abogus import ABogus


def test_sm3_and_a_bogus_signature_shape():
    assert sm3_hexdigest(b"abc") == (
        "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
    )
    ua = "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 Chrome/142.0.0.0 Mobile Safari/537.36"
    query = "aid=581610&device_platform=webapp&keyword=%E7%8C%AB"
    first = ABogus(ua, page_id=29095, aid=581610, rng=random.Random(7)).get_value(
        query, now_ms=1797789000000,
    )
    second = ABogus(ua, page_id=29095, aid=581610, rng=random.Random(7)).get_value(
        query, now_ms=1797789000000,
    )
    other = ABogus(ua, page_id=29095, aid=581610, rng=random.Random(7)).get_value(
        query + "&x=1", now_ms=1797789000000,
    )
    assert first == second and len(first) >= 180
    assert re.fullmatch(r"[A-Za-z0-9+/=_-]+", first)
    assert first != other


def test_proxy_pool_rotation_cooldown_and_masking(monkeypatch):
    monkeypatch.setenv(
        "STORYVISION_PROXY_POOL",
        "127.0.0.1:1111, http://user:secret@127.0.0.1:2222",
    )
    monkeypatch.setenv("STORYVISION_PROXY_COOLDOWN", "30")
    net._proxy_health.clear()
    try:
        pool = net._proxy_pool()
        assert pool == ["http://127.0.0.1:1111", "http://user:secret@127.0.0.1:2222"]
        first = net.next_proxy()
        second = net.next_proxy()
        assert {first, second} == set(pool)
        net.mark_proxy_result(first, False, "HTTP 403")
        # The failed proxy enters cooldown and is skipped by the next rotation.
        assert net.next_proxy() == second
        status = net.proxy_pool_status()
        assert status["count"] == 2 and status["available"] == 1
        masked = {row["proxy"] for row in status["entries"]}
        assert "http://***@127.0.0.1:2222" in masked
        assert all("secret" not in row["proxy"] for row in status["entries"])
    finally:
        net._proxy_health.clear()


def test_proxy_pool_reads_file(monkeypatch, tmp_path):
    proxy_file = tmp_path / "proxies.txt"
    proxy_file.write_text(
        "# local exits\n127.0.0.1:7897\nsocks5://127.0.0.1:1080\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("STORYVISION_PROXY_POOL", raising=False)
    monkeypatch.delenv("STORYVISION_CRAWLER_PROXIES", raising=False)
    monkeypatch.delenv("STORYVISION_CRAWLER_PROXY", raising=False)
    monkeypatch.setenv("STORYVISION_PROXY_FILE", str(proxy_file))
    monkeypatch.setattr(net, "_crawler_config", lambda: {})
    assert net._proxy_pool() == ["http://127.0.0.1:7897", "socks5://127.0.0.1:1080"]


def test_douyin_item_search_appends_signature_and_session_tokens(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    def fake_request_retry(session, method, url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers") or {}
        return FakeResponse({"business_data": [], "business_config": {}})

    monkeypatch.setattr(douyin, "request_retry", fake_request_retry)
    identity = douyin._pick_identity()
    payload, signed = douyin._raw_item_search(
        object(), "你如果说谎你就会爆炸", identity, 20,
    )
    assert payload["business_data"] == [] and signed is True
    url = captured["url"]
    for marker in ("a_bogus=", "msToken=", "verifyFp=", "fp=", "in_tfs=1", "pd=video"):
        assert marker in url
    assert "keyword=%E4%BD%A0%E5%A6%82%E6%9E%9C%E8%AF%B4%E8%B0%8E" in url
    assert captured["headers"]["Referer"].startswith("https://so.douyin.com/s?")


def test_keyword_from_share_text_strips_share_codes():
    from storyvision.adapters.crawlers import visual_refs

    share = (
        "8.25 复制打开抖音，看看【Ai马的作品】你如果说谎你就会爆炸？# 情感 # 光山 # 遗憾... "
        "https://v.douyin.com/fkDOb7oHsnA/ u@F.uf :4pm lcN:/ 05/28"
    )
    assert visual_refs._keyword_from_share_text(share) == "你如果说谎你就会爆炸"
