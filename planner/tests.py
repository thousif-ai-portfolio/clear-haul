from unittest.mock import patch
from urllib.error import HTTPError

from django.core.cache import cache
from django.test import SimpleTestCase

from . import plan, risk, services
from .geo import Path, decode, miles_between, move
from .services import Forecast, NeedWeather, PlanError


def level(wind=0, rain=0, snow=0, load=0):
    return int(risk.assess(wind, rain, snow, load)[0])


class RiskRules(SimpleTestCase):
    def test_table(self):
        for name, cases in {
            "wind": [(0, 0), (24.9, 0), (25, 1), (34.9, 1), (35, 2), (44.9, 2), (45, 3), (54.9, 3), (55, 4), (90, 4)],
            "rain": [(0.09, 0), (0.10, 1), (0.25, 2), (0.50, 3), (1.00, 3), (1.01, 4)],
            "snow": [(0.4, 0), (0.5, 1), (1.0, 2), (2.0, 3), (3.0, 3), (3.1, 4)],
        }.items():
            for value, expected in cases:
                self.assertEqual(level(**{name: value}), expected, f"{name} {value}")

    def test_load_rules(self):
        for wind, load, expected in [(45, 30_000, 3), (45, 30_001, 4), (54, 45_000, 4), (35, 40_000, 2), (44, 40_001, 3), (34, 80_000, 1), (55, 0, 4)]:
            self.assertEqual(level(wind=wind, load=load), expected, (wind, load))

    def test_worst_condition_wins(self):
        self.assertEqual(risk.assess(30, 0.6, 0, 0)[1], "rain")

    def test_miles_are_shared_between_checkpoints(self):
        points = [{"mile": 0, "level": 0}, {"mile": 10, "level": 3}, {"mile": 20, "level": 0}, {"mile": 24, "level": 2}]
        out = risk.summarise(points, 24)
        self.assertEqual(out["miles_by_level"], [12.0, 0.0, 2.0, 10.0, 0.0])
        self.assertAlmostEqual(out["average_risk"], (2 * 2 + 3 * 10) / 24, 2)

    def test_tiny_risk_gain_is_not_worth_hours(self):
        fast = {"miles_by_level": [3000, 40, 0, 0, 0], "average_risk": 0.01, "duration_s": 64 * 3600}
        slow = {"miles_by_level": [3600, 0, 0, 0, 0], "average_risk": 0.0, "duration_s": 72 * 3600}
        self.assertLess(risk.rank_key(fast), risk.rank_key(slow))

    def test_ranking_order(self):
        def route(miles, average, time):
            return {"miles_by_level": miles, "average_risk": average, "duration_s": time}

        order = [route([90, 0, 0, 0, 0], 0, 50), route([90, 0, 0, 0, 0], 0, 60), route([80, 10, 0, 0, 0], 0.1, 10),
                 route([0, 90, 5, 0, 0], 1.1, 10), route([90, 0, 0, 1, 0], 0.03, 1), route([90, 0, 0, 0, 1], 0.04, 1)]
        self.assertEqual(sorted(reversed(order), key=risk.rank_key), order)


def forecast(wind=5.0, rain=0.0, snow=0.0, start=0, hours=24 * 12):
    return Forecast({"utc_offset_seconds": -21600, "timezone": "America/Chicago", "hourly": {
        "time": [start], "wind_speed_10m": [wind] * hours, "wind_gusts_10m": [wind] * hours, "rain": [rain] * hours, "showers": [0] * hours, "snowfall": [snow] * hours}})


class Geometry(SimpleTestCase):
    def test_decode(self):
        self.assertEqual(decode("_p~iF~ps|U_ulLnnqC_mqNvxq`@", 5), [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)])

    def test_path_and_checkpoints(self):
        start = (40.0, -100.0)
        path = Path([start, move(start, 90, 60), move(start, 90, 107)], [0, 3600, 7200])
        self.assertAlmostEqual(path.length, 107, 1)
        self.assertAlmostEqual(path.at(30)[1], 1800, 0)
        self.assertEqual([c["mile"] for c in plan._checkpoints(path, 25)], [0, 25, 50, 75, 100, 107])
        self.assertEqual([c["mile"] for c in plan._checkpoints(path, 50)], [0, 50, 107])
        self.assertAlmostEqual(miles_between(start, path.at(50)[0]), 50, 0)

    def test_weather_uses_the_arrival_hour(self):
        f = forecast(hours=4)
        f.wind, f.rain = [10, 20, 30, 40], [0, 0, 0.3, 0]
        now = f.at(3600 + 1200)  # 01:20
        self.assertAlmostEqual(now["wind"], 20 + 10 / 3)
        self.assertEqual(now["rain"], 0.3)  # the total for 01:00 to 02:00
        with self.assertRaises(PlanError):
            f.at(4 * 3600)


class PlanApi(SimpleTestCase):
    body = {"origin": "A", "destination": "B", "load_lb": 42_000, "interval": 25}

    def setUp(self):
        cache.clear()

    def ask(self, wind_by_route, **changes):
        from datetime import UTC, datetime, timedelta

        leave = (datetime.now(UTC) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        places = {"A": {"label": "A", "lat": 40.0, "lon": -100.0}, "B": {"label": "B", "lat": 40.0, "lon": -98.0}}
        routes = [{"path": Path([(40.0, -100.0), (40.0 + i, -99.0), (40.0, -98.0)], [0, 3600 + i, 7200 + 600 * i]), "via": f"Road {i}"} for i in range(3)]
        seen = []

        def weather(cells, first, last, supplied=None):
            seen.append((first, last))
            start = datetime.fromisoformat(first).replace(tzinfo=UTC).timestamp()
            out = {}
            for lat, lon in cells:
                nearest = min(range(3), key=lambda i: (round(abs(lat - (40 + i * (1 - abs(lon + 99)))), 1), wind_by_route[i]))
                out[(lat, lon)] = forecast(wind=wind_by_route[nearest], start=start)
            return out

        with patch.object(services, "geocode", places.__getitem__), patch.object(services, "find_routes", return_value=routes), patch.object(services, "fetch_weather", weather):
            return self.client.post("/api/plan", {"departure": leave, **self.body, **changes}, content_type="application/json")

    def test_recommends_the_calm_route_over_the_fast_one(self):
        data = self.ask([48, 38, 5]).json()
        self.assertEqual(data["routes"][0]["via"], "Road 2")
        self.assertTrue(data["travel_advised"])
        self.assertEqual(len(data["heatmap"][0]["scores"]), 49)
        self.assertIn("It has 0 Severe miles", data["reason"])

    def test_says_when_no_route_is_safe(self):
        data = self.ask([60, 60, 60]).json()
        self.assertFalse(data["travel_advised"])
        self.assertIn("Every route", data["reason"])

    def test_equal_weather_picks_the_fastest(self):
        data = self.ask([5, 5, 5]).json()
        self.assertEqual(data["routes"][0]["via"], "Road 0")
        self.assertIn("10 minutes faster", data["reason"])

    def test_bad_input(self):
        for change in ({"interval": 7}, {"load_lb": -1}, {"load_lb": "x"}, {"origin": ""}, {"departure": "soon"}, {"departure": "2020-01-01T10:00"}, {"destination": "A"}, {"origin": 5}):
            cache.clear()
            answer = self.ask([5, 5, 5], **change)
            self.assertEqual(answer.status_code, 400, change)
            self.assertTrue(answer.json()["error"])

    def test_limits_requests(self):
        codes = [self.ask([5, 5, 5], origin="").status_code for _ in range(21)]
        self.assertEqual(codes[-2:], [400, 429])


class Routes(SimpleTestCase):
    def test_fills_up_to_three_different_routes(self):
        def line(bend):
            return {"path": Path([(40.0, -100.0), (40.0 + bend, -99.0), (40.0, -98.0)], [0, 3600, 7200]), "roads": {"I 1": 50, "Side road": 20, str(bend): 15}}

        answers = [[line(0), line(0.001)], [line(0.3)], [line(-0.3)]]
        ends = {"lat": 40.0, "lon": -100.0}, {"lat": 40.0, "lon": -98.0}
        with patch.object(services, "_truck_routes", side_effect=answers):
            self.assertEqual([r["via"] for r in services.find_routes(*ends, 0)], ["I 1 and 0", "I 1 and 0.3", "I 1 and -0.3"])

    def test_steps_join_into_one_timed_path(self):
        a, b, c = (40.0, -100.0), (40.0, -99.0), (40.0, -98.0)
        route = services._join([([a, b], 3600, 53, "I 80"), ([b, c], 7200, 53, "US 6"), ([c, c], 0, 0, "")])
        self.assertEqual(route["path"].points, [a, b, c])
        self.assertEqual(route["path"].seconds, [0, 3600, 10800])
        self.assertEqual(route["roads"], {"I 80": 53, "US 6": 53})

    def test_long_trips_use_the_second_router(self):
        ends = {"lat": 47.6, "lon": -122.3}, {"lat": 25.8, "lon": -80.2}
        route = {"path": Path([(47.6, -122.3), (25.8, -80.2)], [0, 1]), "roads": {}}
        with patch.object(services, "_long_routes", return_value=[route]) as long, patch.object(services, "_truck_routes") as short:
            services.find_routes(*ends, 0, wanted=1)
        self.assertTrue(long.called)
        self.assertFalse(short.called)


class AddressSearch(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_uses_the_backup_when_the_first_search_refuses(self):
        refused = HTTPError("https://example.test", 403, "Forbidden", {}, None)
        with patch.object(services, "_photon", side_effect=refused, __name__="_photon"), patch.object(services, "_nominatim", return_value=(["Denver", "Denver", "Colorado"], 39.7, -105.0)):
            self.assertEqual(services.geocode("Denver, CO"), {"label": "Denver, Colorado", "lat": 39.7, "lon": -105.0})

    def test_says_so_when_both_refuse(self):
        refused = HTTPError("https://example.test", 403, "Forbidden", {}, None)
        with patch.object(services, "_photon", side_effect=refused, __name__="_photon"), patch.object(services, "_nominatim", side_effect=refused, __name__="_nominatim"):
            with self.assertRaisesMessage(PlanError, "isn't answering"):
                services.geocode("Denver, CO")


class BrowserWeather(SimpleTestCase):
    """The free limit is per address, and hosting companies share addresses."""

    def setUp(self):
        cache.clear()

    def test_asks_the_browser_and_does_not_share_its_answer(self):
        full = HTTPError("https://example.test", 429, "Too Many Requests", {}, None)
        hourly = {"time": [0], **{name: [1, 1] for name in ("wind_speed_10m", "wind_gusts_10m", "rain", "showers", "snowfall")}}
        with patch.object(services, "_get_json", side_effect=full):
            with self.assertRaises(NeedWeather) as need:
                services.fetch_weather([(40.0, -100.0)], "2026-12-27", "2026-12-28")
            [url] = need.exception.urls
            answer = {url: {"hourly": hourly, "utc_offset_seconds": 0, "timezone": "UTC"}}
            self.assertEqual(services.fetch_weather([(40.0, -100.0)], "2026-12-27", "2026-12-28", answer)[(40.0, -100.0)].at(0)["rain"], 2)
            with self.assertRaises(NeedWeather):
                services.fetch_weather([(40.0, -100.0)], "2026-12-27", "2026-12-28")
            with self.assertRaises(PlanError):
                services.fetch_weather([(40.0, -100.0)], "2026-12-27", "2026-12-28", {url: "nonsense"})

    def test_page_is_told_what_to_fetch(self):
        with patch("planner.views.make_plan", side_effect=NeedWeather(["https://example.test/w"])):
            body = {"origin": "A", "destination": "B", "departure": "2030-01-01T10:00", "load_lb": 1, "interval": 25}
            self.assertEqual(self.client.post("/api/plan", body, content_type="application/json").json(), {"need_weather": ["https://example.test/w"]})
