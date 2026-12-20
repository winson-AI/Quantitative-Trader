import unittest
from datetime import datetime

from quant.sessions import market_clock, prepare_for


class TestSessions(unittest.TestCase):
    def test_cn_session_boundaries_and_lunch(self):
        for market in ("CN", "CFFEX"):
            for wall, state in (
                ("09:24:59", "closed"),
                ("09:25:00", "preopen"),
                ("09:29:59", "preopen"),
                ("09:30:00", "open"),
                ("11:29:59", "open"),
                ("11:30:00", "break"),
                ("12:59:59", "break"),
                ("13:00:00", "open"),
                ("14:59:59", "open"),
                ("15:00:00", "closed"),
            ):
                with self.subTest(market=market, wall=wall):
                    now = datetime.fromisoformat(f"2026-12-21T{wall}+08:00")
                    clock = market_clock(market, now)
                    self.assertEqual(clock["state"], state)
                    self.assertEqual(
                        prepare_for(market, now),
                        None if state == "closed" else "2026-12-21",
                    )
                    expected = "2026-12-21" if wall < "09:30:00" else "2026-12-22"
                    self.assertEqual(clock["next_open"], expected + "T09:30:00+08:00")
                    self.assertEqual(
                        clock["next_prepare"], expected + "T09:25:00+08:00"
                    )
                    self.assertEqual(
                        clock["last_close_date"],
                        "2026-12-18" if wall < "15:00:00" else "2026-12-21",
                    )

    def test_china_holidays_including_make_up_weekends(self):
        for day, prior, upcoming in (
            ("2026-01-02", "2025-12-31", "2026-01-05"),
            ("2026-02-14", "2026-02-13", "2026-02-24"),
            ("2026-02-23", "2026-02-13", "2026-02-24"),
            ("2026-05-05", "2026-04-30", "2026-05-06"),
            ("2026-10-01", "2026-09-30", "2026-10-08"),
            ("2027-02-05", "2027-02-04", "2027-02-15"),
            ("2027-02-14", "2027-02-04", "2027-02-15"),
            ("2027-09-15", "2027-09-14", "2027-09-16"),
        ):
            for market in ("CN", "CFFEX"):
                with self.subTest(day=day, market=market):
                    now = datetime.fromisoformat(day + "T09:25+08:00")
                    clock = market_clock(market, now)
                    self.assertIsNone(prepare_for(market, now))
                    self.assertEqual(clock["last_close_date"], prior)
                    self.assertEqual(clock["next_open"][:10], upcoming)
                    self.assertEqual(
                        bool(clock["calendar_note"]),
                        market == "CN" and upcoming.startswith("2027"),
                    )

    def test_nyse_dst_weekends_and_prepare(self):
        for day, upcoming, utc_time in (
            ("2026-03-06", "2026-03-09T09:25:00-04:00", "13:25"),
            ("2026-10-30", "2026-11-02T09:25:00-05:00", "14:25"),
        ):
            with self.subTest(day=day):
                friday = datetime.fromisoformat(day + "T22:00Z")
                self.assertEqual(market_clock("US", friday)["next_prepare"], upcoming)
                monday = datetime.fromisoformat(f"{upcoming[:10]}T{utc_time}Z")
                clock = market_clock("US", monday)
                self.assertEqual(clock["state"], "preopen")
                self.assertEqual(clock["next_prepare"], upcoming)
                self.assertEqual(clock["last_close_date"], day)
                self.assertEqual(prepare_for("US", monday), upcoming[:10])

    def test_nyse_early_and_regular_close(self):
        for day, hour in (("2026-11-27", 13), ("2026-12-24", 13), ("2027-12-23", 16)):
            with self.subTest(day=day):
                before = datetime.fromisoformat(f"{day}T{hour - 1}:59:59-05:00")
                after = datetime.fromisoformat(f"{day}T{hour}:00:00-05:00")
                self.assertEqual(market_clock("US", before)["state"], "open")
                self.assertEqual(prepare_for("US", before), day)
                self.assertIsNone(prepare_for("US", after))
                self.assertEqual(market_clock("US", after)["last_close_date"], day)

    def test_nyse_holidays(self):
        for day in (
            "2026-04-03",
            "2026-07-03",
            "2026-11-26",
            "2027-06-18",
            "2027-12-24",
        ):
            with self.subTest(day=day):
                self.assertIsNone(
                    prepare_for("US", datetime.fromisoformat(day + "T15:00Z"))
                )

    def test_different_local_day_and_utc(self):
        now = datetime.fromisoformat("2026-12-22T01:30+08:00")
        self.assertEqual(prepare_for("US", now), "2026-12-21")
        self.assertIsNone(prepare_for("CN", now))

    def test_unknown_year_disables_preparation(self):
        now = datetime.fromisoformat("2029-01-08T09:25+08:00")
        self.assertIsNone(prepare_for("CN", now))
        clock = market_clock("CN", now)
        self.assertEqual(clock["last_close_date"], "")
        self.assertEqual(clock["next_prepare"], "")
        self.assertIn("待更新", clock["calendar_note"])

    def test_reject_invalid_arguments(self):
        with self.assertRaises(ValueError):
            market_clock("US", datetime(2026, 1, 5))
        with self.assertRaises(ValueError):
            market_clock("UNKNOWN", datetime.fromisoformat("2026-01-05T09:30Z"))
