"""Offline Phase 3A checks. No fixtures from external providers."""
from datetime import UTC, date, datetime
from decimal import Decimal
import unittest
from unittest.mock import create_autospec
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.data.providers.base import (
    MacroProvider, MarketDataProvider, NewsProvider, PortfolioProvider,
)
from app.data.registry import Category, ProviderRegistry
from app.schemas.ingestion import DataMode, DataWindow
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot, Position

START = "2025-03-01T09:00:00Z"
END = "2025-03-01T10:00:00Z"
LATER = "2025-03-01T11:00:00Z"
SOURCE = UUID("11111111-1111-4111-8111-111111111111")
META = dict(source_id=SOURCE, source_reference="sample:001", data_mode="SAMPLE",
            available_at=END, ingested_at=LATER)
BAR = dict(**META, instrument="ASSET_A", timeframe="1h", bar_open_at=START,
           bar_close_at=END, open_price="10.01", low_price="10", high_price="12",
           close_price="11.1234567890123456789", volume="3.25", currency="USD")
NEWS = dict(**META, headline="Synthetic announcement", event_type="GENERAL_NEWS",
            published_at=START, occurred_at=START, instruments=["ASSET_A"])
MACRO = dict(**META, indicator_code="SAMPLE_RATE", region="SAMPLE", unit="percent",
             reference_period_start="2025-01-01", reference_period_end="2025-01-31",
             released_at=START, revision_number=2, value="-0.15")
POSITION = dict(instrument="ASSET_A", quantity="0.5", average_cost="8.99",
                market_price="10", market_value="5", currency="USD")
PORTFOLIO = dict(**META, portfolio_reference="SAMPLE_01", base_currency="USD",
                 cash_balance="50.10", net_asset_value="55.10", positions=[POSITION],
                 as_of=START)
CASES = [(MarketBar, BAR), (NewsEvent, NEWS), (MacroObservation, MACRO),
         (PortfolioSnapshot, PORTFOLIO)]


class DataContractTests(unittest.TestCase):
    def test_provenance_and_serialization(self):
        for model, values in CASES:
            with self.subTest(model=model):
                item = model(**values)
                self.assertEqual(item.source_id, SOURCE)
                self.assertEqual(item.source_reference, "sample:001")
                self.assertEqual(item.model_dump(mode="json")["data_mode"], "SAMPLE")
                self.assertEqual(model.model_validate_json(item.model_dump_json()), item)
                with self.assertRaises(ValidationError):
                    item.data_mode = DataMode.REAL

    def test_explicit_synthetic_mode_and_required_metadata(self):
        for model, values in CASES:
            for key in META:
                with self.subTest(model=model, missing=key), self.assertRaises(ValidationError):
                    model(**{k: v for k, v in values.items() if k != key})
            for fields in ({"data_mode": "REAL"}, {"data_mode": "unknown"},
                           {"source_reference": " "}, {"revision_number": 0},
                           {"source_id": "bad"}, {"unexpected": "ignored"}):
                with self.subTest(model=model, fields=fields), self.assertRaises(ValidationError):
                    model(**(values | fields))

    def test_all_observation_timestamps_must_be_aware(self):
        for model, values in CASES:
            for key in values:
                if key.endswith("_at") or key == "as_of":
                    with self.subTest(model=model, key=key), self.assertRaises(ValidationError):
                        model(**(values | {key: "2025-03-01T09:00:00"}))
        for value in (1740823200, "1740823200", datetime(2025, 3, 1)):
            with self.assertRaises(ValidationError):
                MarketBar(**(BAR | {"available_at": value}))

    def test_offset_preserves_availability_instant(self):
        bar = MarketBar(**(BAR | {"available_at": "2025-03-01T15:30:00+05:30"}))
        self.assertEqual(bar.available_at, datetime(2025, 3, 1, 10, tzinfo=UTC))
        self.assertIs(bar.available_at.tzinfo, UTC)

    def test_market_precision_and_zero_volume(self):
        bar = MarketBar(**BAR)
        self.assertEqual(bar.close_price, Decimal(BAR["close_price"]))
        self.assertIsInstance(bar.volume, Decimal)
        flat = MarketBar(**(BAR | dict(open_price=1, low_price=1, high_price=1,
                                      close_price=1, volume=0)))
        self.assertEqual(flat.volume, Decimal(0))

    def test_invalid_bars(self):
        for key, value in [("high_price", 11), ("low_price", 11), ("open_price", 13),
                           ("close_price", 9), ("volume", "-0.01"), ("volume", "NaN"),
                           ("high_price", "Infinity"), ("bar_close_at", START),
                           ("bar_open_at", LATER), ("available_at", START)]:
            with self.subTest(key=key), self.assertRaises(ValidationError):
                MarketBar(**(BAR | {key: value}))

    def test_news_and_macro_release_constraints(self):
        self.assertEqual(NewsEvent(**NEWS).instruments, ("ASSET_A",))
        observation = MacroObservation(**MACRO)
        self.assertEqual(observation.revision_number, 2)
        self.assertEqual(observation.reference_period_start, date(2025, 1, 1))
        self.assertEqual(observation.value, Decimal("-0.15"))
        for model, values, invalid in [
            (NewsEvent, NEWS, {"headline": " "}),
            (NewsEvent, NEWS, {"published_at": LATER}),
            (MacroObservation, MACRO, {"released_at": LATER}),
            (MacroObservation, MACRO, {"reference_period_end": "2024-12-01"}),
        ]:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                model(**(values | invalid))

    def test_portfolio_and_positions(self):
        snapshot = PortfolioSnapshot(**PORTFOLIO)
        self.assertIsInstance(snapshot.cash_balance, Decimal)
        self.assertIsInstance(snapshot.positions[0], Position)
        self.assertEqual(snapshot.positions[0].average_cost, Decimal("8.99"))
        for invalid in ({"as_of": LATER}, {"positions": [POSITION | {"quantity": "NaN"}]},
                        {"base_currency": "usd"}, {"net_asset_value": "Infinity"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                PortfolioSnapshot(**(PORTFOLIO | invalid))

    def test_request_window(self):
        values = dict(range_start=START, as_of=END, data_mode="SAMPLE")
        self.assertEqual(DataWindow(**values).as_of, MarketBar(**BAR).available_at)
        for invalid in ({"range_start": LATER}, {"data_mode": "REAL"}, {"as_of": END[:-1]}):
            with self.assertRaises(ValidationError):
                DataWindow(**(values | invalid))


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = ProviderRegistry()

    def provider(self, interface=MarketDataProvider):
        provider = create_autospec(interface, instance=True)
        provider.source_id = SOURCE
        provider.data_mode = DataMode.SAMPLE
        return provider

    def test_each_interface_and_category(self):
        for category, interface in [(Category.MARKET, MarketDataProvider),
                                    (Category.NEWS, NewsProvider),
                                    (Category.MACRO, MacroProvider),
                                    (Category.PORTFOLIO, PortfolioProvider)]:
            with self.subTest(category=category):
                provider = self.provider(interface)
                self.registry.register(category, provider)
                resolved = self.registry.resolve(category, SOURCE, data_mode=DataMode.SAMPLE)
                self.assertIs(resolved, provider)

    def test_wrong_category_duplicate_and_missing(self):
        provider = self.provider()
        with self.assertRaises(TypeError):
            self.registry.register(Category.NEWS, provider)
        self.registry.register(Category.MARKET, provider)
        with self.assertRaises(ValueError):
            self.registry.register(Category.MARKET, self.provider())
        with self.assertRaises(KeyError):
            self.registry.resolve(Category.MARKET, uuid4(), data_mode=DataMode.SAMPLE)

    def test_reject_real_registration_lookup_and_mode_change(self):
        provider = self.provider()
        provider.data_mode = DataMode.REAL
        with self.assertRaises(ValueError):
            self.registry.register(Category.MARKET, provider)
        provider.data_mode = DataMode.SAMPLE
        self.registry.register(Category.MARKET, provider)
        with self.assertRaises(ValueError):
            self.registry.resolve(Category.MARKET, SOURCE, data_mode=DataMode.REAL)
        provider.data_mode = DataMode.REAL
        with self.assertRaises(ValueError):
            self.registry.resolve(Category.MARKET, SOURCE, data_mode=DataMode.SAMPLE)
        provider.fetch_bars.assert_not_called()

    def test_structural_provider_and_identity_change(self):
        class Connector:
            source_id = SOURCE
            data_mode = DataMode.SAMPLE

            def fetch_events(
                self, *, instruments: tuple[str, ...], window: DataWindow
            ) -> tuple[NewsEvent, ...]:
                raise AssertionError("Resolution must not fetch data")

        provider = Connector()
        self.registry.register(Category.NEWS, provider)
        self.assertIs(self.registry.resolve(Category.NEWS, SOURCE, data_mode=DataMode.SAMPLE),
                      provider)
        provider.source_id = uuid4()
        with self.assertRaises(ValueError):
            self.registry.resolve(Category.NEWS, SOURCE, data_mode=DataMode.SAMPLE)
