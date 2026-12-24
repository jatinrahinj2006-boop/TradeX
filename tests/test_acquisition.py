"""Offline acquisition against the registered synthetic connectors."""
from dataclasses import FrozenInstanceError
from datetime import UTC
from decimal import Decimal
import traceback
import unittest
from unittest.mock import PropertyMock, call, patch
from uuid import UUID

from app.data.acquisition import DataAcquisitionError, acquire_research_data
from app.data.registry import Category, ProviderRegistry
from app.schemas.ingestion import DataMode
from tests.test_quality_service import NAMES, scope
from tests.test_sample_providers import ACCOUNT, ASSETS, PROVIDERS, window


def sample_request(**changes):
    args = dict(window=window(), instruments=ASSETS, timeframe="1d",
                indicators=["SAMPLE_RATE", "SAMPLE_INFLATION"], portfolio_reference=ACCOUNT,
                **{k+"_source_id": cls.source_id for k, cls in zip(NAMES, PROVIDERS)})
    return scope(**(args | changes))


def connectors():
    registry = ProviderRegistry()
    providers = [cls() for cls in PROVIDERS]
    for provider in providers:
        registry.register(provider.category, provider)
    return registry, providers


class FallbackNews:
    """A stale fallback hides a failed property during ordinary attribute access."""
    category = Category.NEWS

    def __init__(self, source_id):
        self.values = {"source_id": source_id, "data_mode": DataMode.SAMPLE}
        self.failed = self.fail_after_fetch = None
        self.fetches = 0

    def reset_metadata(self):
        self.failed = self.fail_after_fetch = None

    def _read(self, name):
        if name == self.failed:
            raise AttributeError("synthetic-private-marker")
        return self.values[name]

    @property
    def source_id(self):
        return self._read("source_id")

    @property
    def data_mode(self):
        return self._read("data_mode")

    def __getattr__(self, name):
        if name in self.values:
            return self.values[name]
        raise AttributeError(name)

    def fetch_events(self, *, instruments, window):
        self.fetches += 1
        self.failed = self.fail_after_fetch
        return ()


class SwitchingNews:
    """Expose changed public metadata while retaining the registered values."""
    category = Category.NEWS
    data_mode = DataMode.SAMPLE

    def __init__(self, source_id):
        self.source_id = source_id
        self.override = self.change_during_fetch = None
        self.fetches = 0

    def reset_metadata(self):
        self.override = self.change_during_fetch = None

    def __getattribute__(self, name):
        if name in ("source_id", "data_mode"):
            override = object.__getattribute__(self, "override")
            if override and override[0] == name:
                value = override[1]
                if isinstance(value, Exception):
                    raise value
                return value
        return super().__getattribute__(name)

    def fetch_events(self, *, instruments, window):
        self.fetches += 1
        self.override = self.change_during_fetch
        return ()


def fallback_registry(providers, news_type=FallbackNews):
    registry = ProviderRegistry()
    for provider in providers:
        if provider.category == Category.NEWS:
            news = news_type(provider.source_id)
            provider = news
        registry.register(provider.category, provider)
    return registry, news


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.providers = connectors()
        self.market, self.news, self.macro, self.portfolio = self.providers
        self.request = sample_request()

    def acquire(self):
        return acquire_research_data(self.registry, self.request)

    def test_exact_calls_and_shared_window(self):
        methods = ("fetch_bars", "fetch_events", "fetch_observations", "fetch_portfolio")
        calls = [self.enterContext(patch.object(p, m, wraps=getattr(p, m)))
                 for p, m in zip(self.providers, methods)]
        with patch.object(self.registry, "resolve", wraps=self.registry.resolve) as resolve:
            self.acquire()
        self.assertEqual(resolve.call_args_list, [
            call(p.category, p.source_id, data_mode=DataMode.SAMPLE) for p in self.providers
        ])
        bounds = calls[0].call_args.kwargs["window"]
        self.assertEqual(bounds, self.request.window)
        for fn in calls:
            self.assertIs(fn.call_args.kwargs["window"], bounds)
        calls[0].assert_called_once_with(instruments=ASSETS, timeframe="1d", window=bounds)
        calls[1].assert_called_once_with(instruments=ASSETS, window=bounds)
        calls[2].assert_called_once_with(indicators=self.request.indicators, window=bounds)
        calls[3].assert_called_once_with(portfolio_reference=ACCOUNT, window=bounds)

    def test_provenance_and_scale(self):
        data = self.acquire()
        for name, provider in zip(NAMES, self.providers):
            group = getattr(data, name+"_records")
            self.assertIsInstance(group, tuple)
            for row in group:
                self.assertEqual(row.source_id, provider.source_id)
                self.assertTrue(row.source_reference.startswith("sample:"))
                self.assertIs(row.available_at.tzinfo, UTC)
        self.assertIn(Decimal("103.00").as_tuple(), [r.close_price.as_tuple() for r in data.market_records])

    def test_all_macro_revisions_preserved(self):
        rows = self.acquire().macro_records
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({r.revision_number for r in rows if r.indicator_code == "SAMPLE_INFLATION"}), 3)

    def test_portfolio_wrapped_once(self):
        rows = self.acquire().portfolio_records
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].portfolio_reference, ACCOUNT)

    def test_immutable_deterministic_result(self):
        data = self.acquire()
        self.assertEqual(data, self.acquire())
        with self.assertRaises(FrozenInstanceError):
            data.news_records = ()

    def test_historical_cutoff(self):
        self.request = sample_request(window=window("2025-01-10T16:02:00Z", "2025-01-10T16:01:00Z"))
        data = self.acquire()
        self.assertEqual(len(data.market_records), 2)
        self.assertEqual(data.market_records[0].available_at, self.request.window.range_start)
        self.assertEqual(data.portfolio_records[0].available_at, self.request.window.as_of)

    def test_empty_tuples_are_valid_responses(self):
        with patch.object(self.market, "fetch_bars", return_value=()), \
             patch.object(self.news, "fetch_events", return_value=()), \
             patch.object(self.macro, "fetch_observations", return_value=()):
            data = self.acquire()
        self.assertEqual((data.market_records, data.news_records, data.macro_records), ((), (), ()))

    def test_missing_last_source_prevents_any_fetch(self):
        self.request = sample_request(portfolio_source_id=UUID(int=9))
        with patch.object(self.market, "fetch_bars") as fetch, self.assertRaises(DataAcquisitionError) as err:
            self.acquire()
        fetch.assert_not_called()
        self.assertEqual(err.exception.category, Category.PORTFOLIO)

    def test_no_real_mode_fallback(self):
        bad = self.request.window.model_copy(update={"data_mode": DataMode.REAL})
        self.request = self.request.model_copy(update={"window": bad})
        with patch.object(self.registry, "resolve") as resolve, self.assertRaises(ValueError):
            self.acquire()
        resolve.assert_not_called()

    def test_changed_mode(self):
        self.news.data_mode = DataMode.REAL
        with self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_changed_source(self):
        self.market.source_id = UUID(int=12)
        with self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_changed_category(self):
        self.macro.category = Category.NEWS
        with self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_wrong_connector_even_with_matching_metadata(self):
        self.news.source_id = self.market.source_id
        self.news.category = Category.MARKET
        with patch.object(self.registry, "resolve", return_value=self.news), self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_provider_mutation_during_fetch(self):
        def change(**kwargs):
            self.news.data_mode = DataMode.REAL
            return ()
        with patch.object(self.news, "fetch_events", side_effect=change), self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_news_malformed_is_never_empty_success(self):
        for value in (None, "", b"", {}, [], set(), 0):
            with self.subTest(value=value), patch.object(self.news, "fetch_events", return_value=value):
                with self.assertRaises(DataAcquisitionError) as err:
                    self.acquire()
                self.assertEqual(err.exception.reason, "malformed provider response")

    def test_portfolio_malformed(self):
        with patch.object(self.portfolio, "fetch_portfolio", return_value=()), self.assertRaises(DataAcquisitionError):
            self.acquire()

    def test_missing_portfolio(self):
        self.request = sample_request(portfolio_reference="MISSING")
        with self.assertRaises(DataAcquisitionError) as err:
            self.acquire()
        self.assertEqual(err.exception.category, Category.PORTFOLIO)

    def test_provider_exception_sanitized(self):
        with patch.object(self.news, "fetch_events", side_effect=OSError("private-marker")):
            with self.assertRaises(DataAcquisitionError) as err:
                self.acquire()
        self.assertNotIn("private-marker", str(err.exception))
        self.assertEqual(err.exception.reason, "provider fetch failed")
        self.assertEqual(err.exception.category, Category.NEWS)

    def assert_news_failure(self, reason):
        with self.assertRaises(DataAcquisitionError) as err:
            self.acquire()
        self.assertEqual(err.exception.category, Category.NEWS)
        self.assertEqual(err.exception.reason, reason)
        self.assertEqual(str(err.exception), f"NEWS: {reason}")
        self.assertTrue(err.exception.__suppress_context__)

    def test_declared_category_attribute_error_blocks_all_fetches(self):
        with patch.object(type(self.news), "category", PropertyMock(side_effect=AttributeError("private-marker"))), \
             patch.object(self.market, "fetch_bars") as first, patch.object(self.news, "fetch_events") as fetch:
            self.assert_news_failure("provider verification failed")
        first.assert_not_called()
        fetch.assert_not_called()

    def test_post_fetch_metadata_failure_sanitized(self):
        for name, error in (("category", AttributeError), ("source_id", OSError), ("data_mode", RuntimeError)):
            with self.subTest(name=name):
                metadata = PropertyMock(return_value=getattr(self.news, name))

                def fetch_events(**kwargs):
                    metadata.side_effect = error("private-marker")
                    return ()

                with patch.object(type(self.news), name, metadata), \
                     patch.object(self.news, "fetch_events", side_effect=fetch_events) as fetch:
                    self.assert_news_failure("provider verification failed")
                fetch.assert_called_once()

    def test_registry_metadata_failure_sanitized(self):
        for name, error in (("source_id", OSError), ("data_mode", RuntimeError), ("data_mode", AttributeError)):
            with self.subTest(name=name), patch.object(
                type(self.news), name, PropertyMock(side_effect=error("private-marker"))
            ):
                self.assert_news_failure("provider resolution failed")

    def test_fetch_method_lookup_failure_sanitized(self):
        with patch.object(type(self.news), "fetch_events", PropertyMock(side_effect=OSError("private-marker"))):
            self.assert_news_failure("provider verification failed")

    def test_protocol_without_category(self):
        class News:
            source_id = self.news.source_id
            data_mode = DataMode.SAMPLE

            def fetch_events(self, *, instruments, window):
                return ()

        self.registry = ProviderRegistry()
        for provider in self.providers:
            self.registry.register(provider.category, News() if provider is self.news else provider)
        self.assertEqual(self.acquire().news_records, ())

    def test_metadata_programming_error_propagates(self):
        with patch.object(type(self.news), "category", PropertyMock(side_effect=TypeError("bug"))):
            with self.assertRaises(TypeError):
                self.acquire()

    def test_required_getter_failure_blocks_fetch_despite_fallback(self):
        for field in ("source_id", "data_mode"):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers)
                news.failed = field
                self.assertEqual(getattr(news, field), news.values[field])
                with patch.object(self.market, "fetch_bars") as first:
                    try:
                        self.acquire()
                    except DataAcquisitionError as exc:
                        self.assertEqual(exc.category, Category.NEWS)
                        self.assertEqual(exc.reason, "provider verification failed")
                        self.assertNotIn("synthetic-private-marker", str(exc))
                        self.assertNotIn("synthetic-private-marker", traceback.format_exc())
                    else:
                        self.fail("Fallback masked a failed required getter")
                first.assert_not_called()
                self.assertEqual(news.fetches, 0)

    def test_missing_required_metadata_cannot_use_dynamic_fallback(self):
        for field in ("source_id", "data_mode"):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers)
                with patch.object(FallbackNews, field):
                    delattr(FallbackNews, field)
                    self.assertEqual(getattr(news, field), news.values[field])
                    with self.assertRaises(DataAcquisitionError):
                        self.acquire()
                self.assertEqual(news.fetches, 0)

    def test_required_getter_programming_errors_propagate(self):
        for field in ("source_id", "data_mode"):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers)
                with patch.object(FallbackNews, field, PropertyMock(side_effect=TypeError("bug"))):
                    with self.assertRaises(TypeError):
                        self.acquire()

    def test_public_disagreement_after_resolution_blocks_all_fetches(self):
        for field, value in (("source_id", UUID(int=901)), ("data_mode", DataMode.REAL)):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers, SwitchingNews)
                resolve = self.registry.resolve

                def switch_after_resolution(*args, **kwargs):
                    provider = resolve(*args, **kwargs)
                    if provider is news:
                        news.override = (field, value)
                    return provider

                with patch.object(self.registry, "resolve", side_effect=switch_after_resolution), \
                     patch.object(self.market, "fetch_bars") as first:
                    with self.assertRaises(DataAcquisitionError) as err:
                        self.acquire()
                self.assertEqual(err.exception.category, Category.NEWS)
                self.assertEqual(err.exception.reason, "provider mismatch")
                first.assert_not_called()
                self.assertEqual(news.fetches, 0)

    def test_public_metadata_change_between_fetches_blocks_news(self):
        for field, value in (("source_id", UUID(int=901)), ("data_mode", DataMode.REAL)):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers, SwitchingNews)

                def change_news(**kwargs):
                    news.override = (field, value)
                    return ()

                with patch.object(self.market, "fetch_bars", side_effect=change_news) as first:
                    with self.assertRaises(DataAcquisitionError) as err:
                        self.acquire()
                first.assert_called_once()
                self.assertEqual(err.exception.category, Category.NEWS)
                self.assertEqual(news.fetches, 0)

    def test_public_metadata_errors_after_fetch(self):
        for field in ("source_id", "data_mode"):
            with self.subTest(field=field):
                self.registry, news = fallback_registry(self.providers, SwitchingNews)
                news.change_during_fetch = (field, OSError("synthetic-private-marker"))
                self.assert_news_failure("provider verification failed")
                self.assertEqual(news.fetches, 1)
                news.override = None
                news.change_during_fetch = (field, TypeError("bug"))
                with self.assertRaises(TypeError):
                    self.acquire()
                self.assertEqual(news.fetches, 2)

    def test_programming_error_propagates(self):
        with patch.object(self.news, "fetch_events", side_effect=AssertionError("bug")):
            with self.assertRaises(AssertionError):
                self.acquire()
