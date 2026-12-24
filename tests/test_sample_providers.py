"""Phase 3B offline tests using only local synthetic data."""
from decimal import Decimal
import unittest
from uuid import UUID

from app.data.providers.sample import (
    SampleMacroProvider, SampleMarketDataProvider, SampleNewsProvider,
    SamplePortfolioProvider, build_sample_registry,
)
from app.schemas.ingestion import DataMode, DataWindow
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot


def window(end="2025-03-31T00:00:00Z", start="2025-01-01T00:00:00Z"):
    return DataWindow(range_start=start, as_of=end, data_mode="SAMPLE")


ACCOUNT = "SAMPLE_PORTFOLIO_001"
ASSETS = ("ASSET_A", "ASSET_B")
PROVIDERS = (SampleMarketDataProvider, SampleNewsProvider, SampleMacroProvider,
             SamplePortfolioProvider)


def records(registry):
    market, news, macro, portfolio = (
        registry.resolve(cls.category, cls.source_id, data_mode=DataMode.SAMPLE)
        for cls in PROVIDERS
    )
    return (
        market.fetch_bars(instruments=ASSETS, timeframe="1d", window=window()),
        news.fetch_events(instruments=ASSETS, window=window()),
        macro.fetch_observations(indicators=("SAMPLE_RATE", "SAMPLE_INFLATION"), window=window()),
        (portfolio.fetch_portfolio(portfolio_reference=ACCOUNT, window=window()),),
    )


class SampleProviderTests(unittest.TestCase):
    def test_registered_contracts_and_deterministic_provenance(self):
        first = build_sample_registry()
        groups = records(first)
        self.assertEqual([len(group) for group in groups], [4, 2, 4, 1])
        self.assertEqual(len({cls.source_id for cls in PROVIDERS}), 4)
        references = set()
        for cls, group in zip(PROVIDERS, groups, strict=True):
            for row in group:
                self.assertIsInstance(row, cls.model)
                self.assertIsInstance(row.source_id, UUID)
                self.assertEqual(row.source_id, cls.source_id)
                self.assertEqual(row.data_mode, DataMode.SAMPLE)
                self.assertTrue(row.source_reference.startswith("sample:"))
                self.assertNotIn(row.source_reference, references)
                references.add(row.source_reference)
        expected = [row.model_dump_json() for group in groups for row in group]
        for registry in (first, build_sample_registry()):
            self.assertEqual(expected, [r.model_dump_json() for g in records(registry) for r in g])

    def test_real_mode_never_falls_back(self):
        registry = build_sample_registry()
        for cls in PROVIDERS:
            with self.assertRaises(ValueError):
                registry.resolve(cls.category, cls.source_id, data_mode=DataMode.REAL)
        # Even an unvalidated copy cannot bypass the provider guard.
        invalid = window().model_copy(update={"data_mode": DataMode.REAL})
        with self.assertRaises(ValueError):
            SampleMarketDataProvider().fetch_bars(instruments=ASSETS, timeframe="1d", window=invalid)

    def test_market_exact_window_and_instrument(self):
        fetch = SampleMarketDataProvider().fetch_bars
        boundary = "2025-01-10T16:01:00Z"
        bars = fetch(instruments=("ASSET_A",), timeframe="1d", window=window(boundary, boundary))
        self.assertEqual(len(bars), 1)
        self.assertIsInstance(bars[0], MarketBar)
        self.assertEqual(bars[0].instrument, "ASSET_A")
        self.assertEqual(bars[0].close_price, Decimal("103.00"))
        self.assertEqual(bars[0].model_dump(mode="json")["close_price"], "103.00")
        self.assertEqual(fetch(instruments=ASSETS, timeframe="1d",
                               window=window("2025-01-10T16:00:59Z", "2025-01-10T00:00:00Z")), ())

    def test_market_no_implicit_substitution(self):
        fetch = SampleMarketDataProvider().fetch_bars
        for symbols, interval in [((), "1d"), (("UNKNOWN",), "1d"), (ASSETS, "1h")]:
            self.assertEqual(fetch(instruments=symbols, timeframe=interval, window=window()), ())

    def test_news_publication_delay_and_filtering(self):
        fetch = SampleNewsProvider().fetch_events
        self.assertEqual(fetch(instruments=("ASSET_A",), window=window("2025-01-10T10:15:59Z")), ())
        events = fetch(instruments=ASSETS, window=window("2025-01-10T10:16:00Z",
                                                        "2025-01-10T00:00:00Z"))
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertIsInstance(event, NewsEvent)
        self.assertEqual(event.instruments, ("ASSET_A",))
        self.assertLess(event.occurred_at, event.published_at)
        self.assertLess(event.published_at, event.available_at)
        self.assertEqual(fetch(instruments=(), window=window()), ())

    def test_macro_revisions_respect_release_window(self):
        fetch = SampleMacroProvider().fetch_observations
        indicators = ("SAMPLE_INFLATION",)
        all_rows = fetch(indicators=indicators, window=window())
        self.assertTrue(all(isinstance(row, MacroObservation) for row in all_rows))
        self.assertEqual(len({r.reference_period_end for r in all_rows}), 1)
        self.assertEqual([r.revision_number for r in all_rows], [1, 2, 3])
        self.assertEqual([r.value for r in all_rows], list(map(Decimal, ["3.10", "3.30", "3.20"])))
        self.assertEqual(fetch(indicators=indicators, window=window("2025-02-10T08:30:59Z")),
                         all_rows[:1])
        self.assertEqual(fetch(indicators=indicators, window=window("2025-02-10T08:31:00Z",
                                                                  "2025-02-01T00:00:00Z")),
                         all_rows[1:2])
        self.assertEqual(fetch(indicators=("UNKNOWN",), window=window()), ())

    def test_portfolio_latest_eligible_and_reconciled(self):
        fetch = SamplePortfolioProvider().fetch_portfolio
        early = fetch(portfolio_reference=ACCOUNT, window=window("2025-01-10T16:01:59Z"))
        latest = fetch(portfolio_reference=ACCOUNT, window=window("2025-01-10T16:02:00Z"))
        self.assertLess(early.as_of, latest.as_of)
        self.assertNotEqual(early.source_reference, latest.source_reference)
        for snapshot in (early, latest):
            self.assertIsInstance(snapshot, PortfolioSnapshot)
            self.assertEqual(snapshot.cash_balance, Decimal("87500.00"))
            self.assertEqual(tuple(p.instrument for p in snapshot.positions), ASSETS)
            for position in snapshot.positions:
                self.assertEqual(position.quantity * position.market_price, position.market_value)
            self.assertEqual(snapshot.cash_balance + sum(p.market_value for p in snapshot.positions),
                             snapshot.net_asset_value)

    def test_portfolio_missing_or_outside_window(self):
        fetch = SamplePortfolioProvider().fetch_portfolio
        for account, period in [("UNKNOWN", window()), (ACCOUNT, window("2025-01-09T16:01:59Z")),
                                (ACCOUNT, window(start="2025-01-11T00:00:00Z"))]:
            with self.assertRaises(LookupError):
                fetch(portfolio_reference=account, window=period)
