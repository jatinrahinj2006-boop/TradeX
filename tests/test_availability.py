"""Historical availability tests with fixed clocks and local records only."""
from datetime import UTC, datetime
import unittest
from unittest.mock import patch

from app.data import availability as av
from app.data.providers.sample import build_sample_registry
from app.schemas.ingestion import DataWindow
from app.schemas.quality import IssueCode, QualityStatus
from tests.test_data_contracts import BAR, END, LATER, MACRO, NEWS, PORTFOLIO, START
from tests.test_sample_providers import records

WINDOW = DataWindow(range_start=START, as_of=END, data_mode="SAMPLE")
BEFORE = "2025-03-01T08:59:59.999999Z"
AFTER = "2025-03-01T10:00:00.000001Z"


class TimestampTests(unittest.TestCase):
    def test_microsecond_boundaries_and_offsets(self):
        status = av.AvailabilityStatus
        for timestamp, expected in (
            (BEFORE, status.BEFORE_WINDOW), (START, status.ELIGIBLE),
            ("2025-03-01T09:59:59.999999Z", status.ELIGIBLE), (END, status.ELIGIBLE),
            (AFTER, status.FUTURE), ("2025-03-01T15:30:00+05:30", status.ELIGIBLE),
            ("2025-03-01T05:00:00-05:00", status.ELIGIBLE),
            ("2025-03-01T15:30:00.000001+05:30", status.FUTURE),
        ):
            with self.subTest(timestamp=timestamp):
                self.assertEqual(av.classify_availability({"available_at": timestamp}, WINDOW), expected)

    def test_missing_or_invalid_never_falls_back(self):
        base = {k: v for k, v in NEWS.items() if k != "available_at"}
        self.assertEqual(av.classify_availability(base, WINDOW), av.AvailabilityStatus.MISSING)
        for value in (None, "", "bad", 123, "123", END[:-1], datetime(2025, 3, 1),
                      "2025-03-01T10:00:00.0000001Z"):
            expected = av.AvailabilityStatus.MISSING if value is None else av.AvailabilityStatus.INVALID
            with self.subTest(value=value):
                self.assertEqual(av.classify_availability(base | {"available_at": value}, WINDOW), expected)

    def test_zero_width(self):
        point = DataWindow(range_start=END, as_of=END, data_mode="SAMPLE")
        self.assertEqual(av.classify_availability(BAR, point), av.AvailabilityStatus.ELIGIBLE)
        self.assertEqual(av.classify_availability(NEWS | {"available_at": START}, point),
                         av.AvailabilityStatus.BEFORE_WINDOW)


CASES = (
    (av.filter_market_bars, "normalize_market_bar", BAR, {"close_price": 0.1}, "bar_close_at"),
    (av.filter_news_events, "normalize_news_event", NEWS, {"headline": ""}, "published_at"),
    (av.filter_macro_observations, "normalize_macro_observation", MACRO, {"value": "bad"}, "released_at"),
    (av.filter_portfolio_snapshots, "normalize_portfolio_snapshot", PORTFOLIO,
     {"positions": [{"quantity": "bad"}]}, "as_of"),
)


class BatchTests(unittest.TestCase):
    def test_invalid_windows_rejected_before_iteration(self):
        def unexpected():
            raise AssertionError("Read input before window validation")
            yield

        for changes in ({"range_start": LATER}, {"as_of": END[:-1]}, {"data_mode": "REAL"},
                        {"as_of": "2025-03-01T10:00:00.0000001Z"}):
            for window in (WINDOW.model_dump() | changes, WINDOW.model_copy(update=changes)):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    av.filter_market_bars(unexpected(), window)

    def test_only_eligible_records_reach_each_normalizer(self):
        for process, name, valid, bad, _ in CASES:
            invalid = valid | bad
            excluded = [invalid | {"available_at": t} for t in (AFTER, BEFORE, None, "bad")]
            with self.subTest(name=name), patch.object(
                av.normalization, name, wraps=getattr(av.normalization, name)
            ) as normalize:
                result = process([*excluded, valid], WINDOW)
                normalize.assert_called_once_with(valid)
                counts = result.report.counts
                self.assertEqual((counts.received, counts.accepted, counts.invalid), (5, 1, 2))
                self.assertEqual((counts.future_excluded, counts.before_window_excluded), (1, 1))
                self.assertEqual(result.report.status, QualityStatus.FAIL)
                self.assertEqual({i.code for i in result.report.issues}, {
                    IssueCode.INVALID_TIMESTAMP, IssueCode.MISSING_AVAILABILITY,
                    IssueCode.OUTSIDE_WINDOW, IssueCode.FUTURE_OBSERVATION,
                })

    def test_category_timestamp_cannot_round_down_across_cutoff(self):
        for process, name, valid, _, field in CASES:
            with self.subTest(name=name):
                raw = valid | {field: "2025-03-01T10:00:00.0000001Z"}
                result = process([raw, valid], WINDOW)
                self.assertEqual(result.report.counts.invalid, 1)
                self.assertEqual(result.records, process([valid], WINDOW).records)

    def test_eligible_errors_do_not_abort_batch(self):
        for process, name, valid, bad, event_time in CASES:
            with self.subTest(name=name):
                result = process([valid | bad, valid | {event_time: LATER}, valid], WINDOW)
                self.assertEqual(result.records, process([valid], WINDOW).records)
                self.assertEqual(result.report.counts.invalid, 2)
                self.assertEqual([i.code for i in result.report.issues], [IssueCode.INVALID_RECORD] * 2)

    def test_no_payload_access_for_outside_window(self):
        class TimestampOnly(dict):
            def get(self, key, default=None):
                if key != "available_at":
                    raise AssertionError("Read excluded payload")
                return super().get(key, default)

        result = av.filter_news_events([
            TimestampOnly(available_at=AFTER, headline="HIDDEN"),
            TimestampOnly(available_at=BEFORE, source_reference="HIDDEN"),
        ], WINDOW)
        self.assertEqual(result.records, ())
        self.assertNotIn("HIDDEN", result.report.model_dump_json())
        self.assertEqual(result.report.status, QualityStatus.PASS)

    def test_no_gap_filling_or_future_influence(self):
        for process, name, valid, bad, _ in CASES:
            with self.subTest(name=name):
                excluded = [valid | bad | {"available_at": t} for t in (AFTER, BEFORE)]
                self.assertEqual(process(excluded, WINDOW).records, ())
                baseline = process([valid], WINDOW)
                extended = process([*excluded, valid], WINDOW)
                self.assertEqual(baseline.records, extended.records)
                self.assertEqual(baseline.report.status, extended.report.status)
                self.assertEqual(extended.report.counts.invalid, 0)

    def test_invalid_input_and_unchecked_models(self):
        bar = av.normalization.normalize_market_bar(BAR)
        result = av.filter_market_bars([
            None, {}, bar.model_copy(update={"available_at": END[:-1]}),
            bar.model_copy(update={"data_mode": "REAL"}),
            bar.model_copy(update={"volume": -1}), bar,
        ], WINDOW)
        self.assertEqual(result.records, (bar,))
        self.assertEqual(result.report.counts.invalid, 5)
        self.assertIn(IssueCode.UNSUPPORTED_DATA_MODE, [i.code for i in result.report.issues])
        self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_preserve_precision_provenance_and_input(self):
        raw = BAR | dict(close_price="11.12345678901234567890000", revision_number=5,
                         available_at="2025-03-01T15:30:00+05:30")
        original = raw.copy()
        bar, = av.filter_market_bars([raw], WINDOW).records
        self.assertEqual(raw, original)
        self.assertEqual(str(bar.close_price), raw["close_price"])
        self.assertEqual(bar.available_at, datetime(2025, 3, 1, 10, tzinfo=UTC))
        self.assertEqual(bar.ingested_at, datetime(2025, 3, 1, 11, tzinfo=UTC))
        for key in ("source_id", "source_reference", "revision_number", "data_mode"):
            self.assertEqual(getattr(bar, key), raw[key])

    def test_duplicates_and_payload_ties_preserved(self):
        inputs = [BAR, BAR | {"volume": "10"}, BAR, {"available_at": BEFORE}]
        first = av.filter_market_bars(inputs, WINDOW)
        self.assertEqual(first, av.filter_market_bars(reversed(inputs), WINDOW))
        self.assertEqual(len(first.records), 3)
        self.assertEqual(first.report.counts.duplicates, 0)
        self.assertEqual(first.report.counts.conflicts, 0)
        self.assertEqual(first.report.status, QualityStatus.PASS)

    def test_multiple_portfolio_snapshots_remain_independent(self):
        early = PORTFOLIO | {"available_at": START}
        result = av.filter_portfolio_snapshots([PORTFOLIO, early, early], WINDOW)
        self.assertEqual([p.available_at for p in result.records],
                         [WINDOW.range_start, WINDOW.range_start, WINDOW.as_of])
        self.assertEqual(result.report.counts.accepted, 3)


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bars, cls.news, cls.macro, cls.portfolios = records(build_sample_registry())

    def cutoff(self, instant):
        return DataWindow(range_start="2025-01-01T00:00:00Z", as_of=instant, data_mode="SAMPLE")

    def test_close_before_market_availability(self):
        earlier = av.filter_market_bars(self.bars, self.cutoff("2025-01-10T16:00:59.999999Z"))
        self.assertEqual(earlier.records, self.bars[:2])
        self.assertEqual(earlier.report.counts.future_excluded, 2)
        at_close = av.filter_market_bars(self.bars, self.cutoff("2025-01-10T16:01:00Z"))
        self.assertEqual(at_close.records, self.bars)

    def test_news_occurrence_and_publication_do_not_grant_access(self):
        for time in ("10:00:00", "10:15:59"):
            result = av.filter_news_events(self.news, self.cutoff(f"2025-01-10T{time}Z"))
            self.assertEqual(result.records, self.news[:1])
        at_release = av.filter_news_events(self.news, self.cutoff("2025-01-10T10:16:00Z"))
        self.assertEqual(at_release.records, self.news)

    def test_macro_revisions_available_at_cutoff_are_all_retained(self):
        revisions = tuple(m for m in self.macro if m.indicator_code == "SAMPLE_INFLATION")
        for cutoff, expected in (("2025-01-09T23:59:59Z", 0), ("2025-02-10T08:30:59Z", 1),
                                 ("2025-02-10T08:31:00Z", 2), ("2025-03-10T08:31:00Z", 3)):
            with self.subTest(cutoff=cutoff):
                result = av.filter_macro_observations(reversed(revisions), self.cutoff(cutoff))
                self.assertEqual(result.records, revisions[:expected])
                self.assertEqual(len(result.records), expected)
                self.assertEqual(result.report.counts.superseded_revisions, 0)

    def test_future_portfolio_not_used_as_fallback(self):
        result = av.filter_portfolio_snapshots(self.portfolios, self.cutoff("2025-01-10T16:01:59Z"))
        self.assertEqual(result.records, ())
        self.assertEqual(result.report.status, QualityStatus.FAIL)
        at_release = av.filter_portfolio_snapshots(self.portfolios, self.cutoff("2025-01-10T16:02:00Z"))
        self.assertEqual(at_release.records, self.portfolios)
