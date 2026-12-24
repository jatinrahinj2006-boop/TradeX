"""Offline record normalization checks. Use the existing synthetic test cases."""
from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
import unittest

from pydantic import ValidationError

from app.data.normalization import (
    normalize_macro_observation, normalize_market_bar, normalize_news_event,
    normalize_portfolio_snapshot, normalize_position,
)
from app.data.providers.sample import build_sample_registry
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot, Position
from tests.test_data_contracts import BAR, MACRO, NEWS, PORTFOLIO, POSITION
from tests.test_sample_providers import records

CASES = (
    (normalize_market_bar, MarketBar, BAR),
    (normalize_news_event, NewsEvent, NEWS),
    (normalize_macro_observation, MacroObservation, MACRO),
    (normalize_portfolio_snapshot, PortfolioSnapshot, PORTFOLIO),
    (normalize_position, Position, POSITION),
)


class NormalizationTests(unittest.TestCase):
    def test_news_preserves_order_and_repeated_instruments(self):
        expected = ("B", "A", "B")
        for instruments in (list(expected), expected):
            event = normalize_news_event(NEWS | dict(instruments=instruments))
            self.assertEqual(event.instruments, expected)
            self.assertEqual(normalize_news_event(event), event)

    def test_news_rejects_unordered_instruments(self):
        for instruments in ({"A", "B"}, frozenset({"A", "B"})):
            with self.subTest(instruments=instruments), self.assertRaises(TypeError):
                normalize_news_event(NEWS | dict(instruments=instruments))

    def test_mapping_and_model_round_trip(self):
        for normalize, model, fixture in CASES:
            with self.subTest(model=model):
                raw = deepcopy(fixture)
                first = normalize(raw)
                second = normalize(first)
                self.assertEqual(first, model.model_validate(fixture))
                self.assertEqual(first.model_dump_json(), second.model_dump_json())
                self.assertIsNot(first, second)
                self.assertEqual(raw, fixture)

    def test_existing_sample_provider_outputs(self):
        for (normalize, model, _), group in zip(CASES[:4], records(build_sample_registry()), strict=True):
            with self.subTest(model=model):
                original = [item.model_dump_json() for item in group]
                normalized = [normalize(item).model_dump_json() for item in group]
                self.assertEqual(normalized, original)

    def test_market_decimal_scale_currency_and_case(self):
        price = "11.12345678901234567890123456789000"
        bar = normalize_market_bar(BAR | dict(instrument=" asset_A ", timeframe=" 1h ",
                                              close_price=price, volume=0, currency=" usd "))
        self.assertEqual(bar.close_price.as_tuple(), Decimal(price).as_tuple())
        self.assertEqual((bar.instrument, bar.timeframe, bar.currency), ("asset_A", "1h", "USD"))
        self.assertIsInstance(bar.volume, Decimal)
        self.assertEqual(bar.volume, 0)

    def test_provenance_and_utc(self):
        for normalize, model, fixture in CASES[:4]:
            with self.subTest(model=model):
                raw = fixture | dict(source_reference=" X:source/AbC  ", revision_number=7,
                                     available_at="2025-03-01T15:30:00+05:30")
                result = normalize(raw)
                self.assertEqual(result.source_reference, raw["source_reference"])
                self.assertEqual(result.source_id, raw["source_id"])
                self.assertEqual(result.revision_number, 7)
                self.assertEqual(result.data_mode, "SAMPLE")
                self.assertIs(result.available_at.tzinfo, UTC)
                self.assertEqual(result.available_at, datetime(2025, 3, 1, 10, tzinfo=UTC))
                self.assertEqual(result.ingested_at, datetime(2025, 3, 1, 11, tzinfo=UTC))

    def test_news_preserves_summary_order_and_repetitions(self):
        raw = NEWS | dict(headline="  Sample news ", summary=" Original text ",
                          instruments=[" B ", "A", "B"])
        event = normalize_news_event(raw)
        self.assertEqual(event.headline, "Sample news")
        self.assertEqual(event.summary, raw["summary"])
        self.assertEqual(event.instruments, ("B", "A", "B"))
        self.assertEqual(raw["instruments"], [" B ", "A", "B"])

    def test_macro_preserves_units_sign_and_revision(self):
        value = Decimal("-3.1000")
        item = normalize_macro_observation(MACRO | dict(value=value, region=" Sample ",
                                                       indicator_code=" Rate ", unit=" percent "))
        self.assertEqual((item.region, item.indicator_code, item.unit), ("Sample", "Rate", "percent"))
        self.assertEqual(item.value.as_tuple(), value.as_tuple())
        self.assertEqual(item.revision_number, MACRO["revision_number"])

    def test_nested_positions_copy_and_preserve_reported_values(self):
        signed = POSITION | dict(instrument=" b ", quantity="-0.1250", currency=" eur ")
        position = Position(**POSITION)
        raw = PORTFOLIO | dict(base_currency=" usd ", positions=[signed, position, signed],
                               net_asset_value="123.4500")
        before = deepcopy(raw)
        snapshot = normalize_portfolio_snapshot(raw)
        self.assertEqual(raw, before)
        self.assertEqual(snapshot.base_currency, "USD")
        self.assertEqual([p.instrument for p in snapshot.positions], ["b", "ASSET_A", "b"])
        self.assertEqual(snapshot.positions[0].currency, "EUR")
        self.assertEqual(snapshot.positions[0].quantity, Decimal("-0.1250"))
        self.assertEqual(snapshot.positions[0].market_value, Decimal(POSITION["market_value"]))
        self.assertIsNot(snapshot.positions[1], position)
        self.assertEqual(str(snapshot.net_asset_value), "123.4500")
        signed["instrument"] = "changed"
        self.assertEqual(snapshot.positions[0].instrument, "b")

    def test_reject_inexact_or_invalid_financial_fields(self):
        for normalize, raw, names in (
            (normalize_market_bar, BAR, ("open_price", "high_price", "low_price", "close_price", "volume")),
            (normalize_macro_observation, MACRO, ("value",)),
            (normalize_portfolio_snapshot, PORTFOLIO, ("cash_balance", "net_asset_value")),
            (normalize_position, POSITION, ("quantity", "average_cost", "market_price", "market_value")),
        ):
            for name in names:
                for value in (float(raw[name]), True, "NaN", "-Infinity"):
                    with self.subTest(field=name, value=value), self.assertRaises(ValueError):
                        normalize(raw | {name: value})
        with self.assertRaises(ValueError):
            normalize_portfolio_snapshot(PORTFOLIO | {"positions": [POSITION | {"quantity": 0.5}]})

    def test_nonfinancial_float_validation_belongs_to_contract(self):
        with self.assertRaises(ValidationError) as error:
            normalize_macro_observation(MACRO | {"revision_number": 2.0})
        self.assertEqual(error.exception.errors()[0]["loc"], ("revision_number",))

    def test_invalid_unchecked_models_are_revalidated(self):
        for normalize, model, fixture in CASES:
            key = "currency" if model is Position else "data_mode"
            invalid = model(**fixture).model_copy(update={key: "REAL"})
            with self.subTest(model=model), self.assertRaises(ValidationError):
                normalize(invalid)
        position = Position(**POSITION).model_copy(update={"quantity": "invalid"})
        snapshot = PortfolioSnapshot(**PORTFOLIO).model_copy(update={"positions": (position,)})
        with self.assertRaises(ValidationError):
            normalize_portfolio_snapshot(snapshot)

    def test_contract_constraints_preserved(self):
        for normalize, model, fixture in CASES[:4]:
            for change in ({"available_at": "2025-01-01T10:00:00"}, {"source_id": "bad"},
                           {"extra": 42}, {"data_mode": "REAL"}):
                with self.subTest(model=model, change=change), self.assertRaises(ValidationError):
                    normalize(fixture | change)
            with self.assertRaises(ValidationError):
                normalize({k: v for k, v in fixture.items() if k != "source_reference"})
        with self.assertRaises(ValidationError):
            normalize_market_bar(BAR | {"high_price": "1"})
        with self.assertRaises(ValidationError):
            normalize_market_bar(BAR | {"volume": "-1"})
        with self.assertRaises(TypeError):
            normalize_market_bar(NewsEvent(**NEWS))
