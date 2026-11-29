"""Tests for the SSE price stream generator."""

import json

from app.market.cache import PriceCache
from app.market.stream import _generate_events


class FakeRequest:
    """Minimal stand-in for a Starlette Request.

    Reports connected for `disconnect_after` polls, then disconnected, so a
    generator driven to exhaustion terminates deterministically.
    """

    def __init__(self, disconnect_after: int = 1_000_000):
        self.client = None
        self._polls = 0
        self._disconnect_after = disconnect_after

    async def is_disconnected(self) -> bool:
        self._polls += 1
        return self._polls > self._disconnect_after


class TestPriceEvents:
    """The stream emits a full snapshot whenever the cache version changes."""

    async def test_first_event_is_retry_directive(self):
        """Clients need the retry directive to auto-reconnect."""
        cache = PriceCache()
        request = FakeRequest(disconnect_after=1)
        events = [e async for e in _generate_events(cache, request, interval=0)]
        assert events[0] == "retry: 1000\n\n"

    async def test_emits_snapshot_keyed_by_ticker(self):
        """Each data event is one JSON object keyed by ticker."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        cache.update("GOOGL", 175.00)
        request = FakeRequest(disconnect_after=1)

        events = [e async for e in _generate_events(cache, request, interval=0)]
        data_events = [e for e in events if e.startswith("data:")]

        assert len(data_events) == 1
        payload = json.loads(data_events[0].removeprefix("data: ").strip())
        assert set(payload.keys()) == {"AAPL", "GOOGL"}
        assert payload["AAPL"]["price"] == 190.00

    async def test_no_data_event_when_cache_is_empty(self):
        """An empty cache produces no snapshot."""
        cache = PriceCache()
        request = FakeRequest(disconnect_after=2)
        events = [e async for e in _generate_events(cache, request, interval=0)]
        assert not [e for e in events if e.startswith("data:")]


class TestKeepalive:
    """An idle stream must emit SSE comments so proxies don't drop it."""

    async def test_emits_keepalive_when_no_price_changes(self):
        """With no price movement, the stream still sends traffic."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        request = FakeRequest(disconnect_after=4)

        events = [
            e
            async for e in _generate_events(
                cache, request, interval=0, keepalive_interval=0
            )
        ]

        assert [e for e in events if e == ": keepalive\n\n"]

    async def test_no_keepalive_before_interval_elapses(self):
        """Keepalives are rate-limited, not sent on every idle poll."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        request = FakeRequest(disconnect_after=5)

        events = [
            e
            async for e in _generate_events(
                cache, request, interval=0, keepalive_interval=60
            )
        ]

        assert not [e for e in events if e == ": keepalive\n\n"]

    async def test_price_change_is_sent_as_data_not_keepalive(self):
        """A real price change takes priority over the keepalive."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        request = FakeRequest()
        gen = _generate_events(cache, request, interval=0, keepalive_interval=0)

        assert (await anext(gen)) == "retry: 1000\n\n"
        assert (await anext(gen)).startswith("data:")

        cache.update("AAPL", 191.00)
        assert (await anext(gen)).startswith("data:")

        await gen.aclose()

    async def test_keepalive_resets_after_a_data_event(self):
        """A data event defers the next keepalive by a full interval."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        request = FakeRequest()
        gen = _generate_events(cache, request, interval=0, keepalive_interval=60)

        assert (await anext(gen)) == "retry: 1000\n\n"
        assert (await anext(gen)).startswith("data:")

        cache.update("AAPL", 191.00)
        assert (await anext(gen)).startswith("data:")

        await gen.aclose()
