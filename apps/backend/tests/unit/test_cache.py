from unittest.mock import create_autospec

import pytest
import redis

from stockflow_api.cache import NoCache, RedisCache


@pytest.fixture
def client():
    return create_autospec(redis.Redis, instance=True)


def test_values_are_stored_with_an_expiry(client):
    RedisCache(client, 60).set("k", b"image")
    client.set.assert_called_once_with("stockflow:cache:k", b"image", ex=60)
    client.get.return_value = b"image"
    assert RedisCache(client, 60).get("k") == b"image"
    client.get.assert_called_once_with("stockflow:cache:k")


def test_a_broken_redis_is_the_same_as_an_empty_cache(client):
    client.get.side_effect = client.set.side_effect = redis.ConnectionError("down")
    cache = RedisCache(client, 60)
    cache.set("k", b"image")
    assert cache.get("k") is None


def test_no_cache_remembers_nothing():
    cache = NoCache()
    cache.set("k", b"image")
    assert cache.get("k") is None
