import json
import time

from worldpop_download.cache import JsonCache, make_key


def test_make_key_is_deterministic_and_sensitive_to_input():
    assert make_key("a", {"b": 1}) == make_key("a", {"b": 1})
    assert make_key("a", {"b": 1}) != make_key("a", {"b": 2})


def test_cache_roundtrip(tmp_path):
    cache = JsonCache(tmp_path / "cache")
    key = make_key("population", 1)
    assert cache.get(key) is None
    cache.set(key, {"value": 42})
    assert cache.get(key) == {"value": 42}
    assert (tmp_path / "cache" / f"{key}.json").exists()


def test_cache_ttl_expiry(tmp_path):
    cache = JsonCache(tmp_path)
    cache.set("k", "v")
    assert cache.get("k", ttl_seconds=60) == "v"
    path = tmp_path / "k.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["stored_at"] = time.time() - 120
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert cache.get("k", ttl_seconds=60) is None
    assert cache.get("k") == "v"


def test_cache_corrupt_file_is_a_miss(tmp_path):
    cache = JsonCache(tmp_path)
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert cache.get("bad") is None


def test_cache_overwrite(tmp_path):
    cache = JsonCache(tmp_path)
    cache.set("k", [1, 2])
    cache.set("k", [3])
    assert cache.get("k") == [3]
