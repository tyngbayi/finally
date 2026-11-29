"""Tests for PriceCache."""

from app.market.cache import PriceCache


class TestPriceCache:
    """Unit tests for the PriceCache."""

    def test_update_and_get(self):
        """Test updating and getting a price."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.50)
        assert update.ticker == "AAPL"
        assert update.price == 190.50
        assert cache.get("AAPL") == update

    def test_first_update_is_flat(self):
        """Test that the first update has flat direction."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.50)
        assert update.direction == "flat"
        assert update.previous_price == 190.50

    def test_direction_up(self):
        """Test price update with upward direction."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        update = cache.update("AAPL", 191.00)
        assert update.direction == "up"
        assert update.change == 1.00

    def test_direction_down(self):
        """Test price update with downward direction."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        update = cache.update("AAPL", 189.00)
        assert update.direction == "down"
        assert update.change == -1.00

    def test_remove(self):
        """Test removing a ticker from cache."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        cache.remove("AAPL")
        assert cache.get("AAPL") is None

    def test_remove_nonexistent(self):
        """Test removing a ticker that doesn't exist."""
        cache = PriceCache()
        cache.remove("AAPL")  # Should not raise

    def test_get_all(self):
        """Test getting all prices."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        cache.update("GOOGL", 175.00)
        all_prices = cache.get_all()
        assert set(all_prices.keys()) == {"AAPL", "GOOGL"}

    def test_version_increments(self):
        """Test that version counter increments."""
        cache = PriceCache()
        v0 = cache.version
        cache.update("AAPL", 190.00)
        assert cache.version == v0 + 1
        cache.update("AAPL", 191.00)
        assert cache.version == v0 + 2

    def test_get_price_convenience(self):
        """Test the convenience get_price method."""
        cache = PriceCache()
        cache.update("AAPL", 190.50)
        assert cache.get_price("AAPL") == 190.50
        assert cache.get_price("NOPE") is None

    def test_len(self):
        """Test __len__ method."""
        cache = PriceCache()
        assert len(cache) == 0
        cache.update("AAPL", 190.00)
        assert len(cache) == 1
        cache.update("GOOGL", 175.00)
        assert len(cache) == 2

    def test_contains(self):
        """Test __contains__ method."""
        cache = PriceCache()
        cache.update("AAPL", 190.00)
        assert "AAPL" in cache
        assert "GOOGL" not in cache

    def test_custom_timestamp(self):
        """Test updating with a custom timestamp."""
        cache = PriceCache()
        custom_ts = 1234567890.0
        update = cache.update("AAPL", 190.50, timestamp=custom_ts)
        assert update.timestamp == custom_ts

    def test_price_rounding(self):
        """Test that prices are rounded to 2 decimal places."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.12345)
        assert update.price == 190.12


class TestSessionBaseline:
    """The cache records each ticker's first price as its session baseline."""

    def test_first_update_sets_baseline_to_first_price(self):
        """The first price seen becomes the baseline, so session change is zero."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.00)
        assert update.session_baseline == 190.00
        assert update.session_change_percent == 0.0

    def test_baseline_persists_across_updates(self):
        """Later updates keep the original baseline rather than tracking the last tick."""
        cache = PriceCache()
        cache.update("AAPL", 100.00)
        cache.update("AAPL", 150.00)
        update = cache.update("AAPL", 200.00)

        assert update.session_baseline == 100.00
        assert update.session_change_percent == 100.0
        # The tick-over-tick figure is a different, much smaller number
        assert update.change_percent == 33.3333

    def test_baseline_is_per_ticker(self):
        """Each ticker gets its own independent baseline."""
        cache = PriceCache()
        cache.update("AAPL", 100.00)
        cache.update("GOOGL", 500.00)
        cache.update("AAPL", 110.00)
        cache.update("GOOGL", 400.00)

        assert cache.get("AAPL").session_change_percent == 10.0
        assert cache.get("GOOGL").session_change_percent == -20.0

    def test_remove_clears_baseline(self):
        """Re-adding a removed ticker starts a fresh baseline, not the old one."""
        cache = PriceCache()
        cache.update("AAPL", 100.00)
        cache.update("AAPL", 150.00)
        cache.remove("AAPL")

        update = cache.update("AAPL", 250.00)
        assert update.session_baseline == 250.00
        assert update.session_change_percent == 0.0

    def test_baseline_is_rounded(self):
        """The baseline is rounded like the price, so session % is not skewed."""
        cache = PriceCache()
        update = cache.update("AAPL", 190.12345)
        assert update.session_baseline == 190.12
