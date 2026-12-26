"""The three outside services. All are free and need no key."""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from math import floor
from threading import Lock
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.core.cache import cache

from .geo import Path, bearing, decode, miles_between, move

GEOCODER = "https://photon.komoot.io/api/"
BACKUP_GEOCODER = "https://nominatim.openstreetmap.org/search"
ROUTER = "https://valhalla1.openstreetmap.de/route"
LONG_ROUTER = "https://router.project-osrm.org/route/v1/driving/"
WEATHER = "https://api.open-meteo.com/v1/forecast"
EMPTY_TRUCK_LB = 33_000
TRUCK_ROUTER_MILES = 930
TRUCK_TIME = 1.1  # How much longer a truck takes than a car.
USA = "-125,24,-66,50"

log = logging.getLogger(__name__)
_nominatim_turn = Lock()


class PlanError(Exception):
    """A problem we can explain to the user."""


class NeedWeather(Exception):
    """The weather service has refused this server, so the visitor's browser should ask it."""

    def __init__(self, urls):
        super().__init__("weather needed")
        self.urls = urls


def _get_json(url, body=None, timeout=25):
    headers = {"User-Agent": "weather-routing-demo/1.0", "Content-Type": "application/json"}
    data = json.dumps(body).encode() if body else None
    with urlopen(Request(url, data=data, headers=headers), timeout=timeout) as response:
        return json.load(response)


def _photon(text):
    query = {"q": text, "limit": 5, "lang": "en", "bbox": USA}
    features = _get_json(f"{GEOCODER}?{urlencode(query)}", timeout=10)["features"]
    match = next((f for f in features if f["properties"].get("countrycode") == "US"), None)
    if not match:
        return None
    info, (lon, lat) = match["properties"], match["geometry"]["coordinates"]
    street = " ".join(filter(None, (info.get("housenumber"), info.get("street"))))
    return [info.get("name") or street, info.get("city"), info.get("state")], lat, lon


def _nominatim(text):
    query = {"q": text, "format": "jsonv2", "limit": 1, "countrycodes": "us", "viewbox": USA, "bounded": 1, "addressdetails": 1, "accept-language": "en"}
    with _nominatim_turn:  # Its rules allow one request a second.
        try:
            places = _get_json(f"{BACKUP_GEOCODER}?{urlencode(query)}", timeout=10)
        finally:
            sleep(1)
    if not places:
        return None
    info = places[0]["address"]
    street = " ".join(filter(None, (info.get("house_number"), info.get("road"))))
    town = info.get("city") or info.get("town") or info.get("village")
    return [places[0].get("name") or street, town, info.get("state")], float(places[0]["lat"]), float(places[0]["lon"])


def geocode(text):
    key = "geo:" + urlencode({"q": text.lower()})
    if found := cache.get(key):
        return found
    # Photon refuses some hosting companies, so there is a second search.
    for search in (_photon, _nominatim):
        try:
            match = search(text)
            break
        except (URLError, TimeoutError, ValueError, KeyError) as error:
            log.warning("%s failed: %s", search.__name__, error)
    else:
        raise PlanError("The address search isn't answering. Please try again in a minute.")
    if not match:
        raise PlanError(f"We couldn't find “{text}” in the mainland United States. Try a city and state, such as Denver, CO.")
    parts, lat, lon = match
    found = {"label": ", ".join(dict.fromkeys(p for p in parts if p)), "lat": lat, "lon": lon}
    cache.set(key, found, 24 * 3600)
    return found


def _ask_router(url, body=None):
    try:
        return _get_json(url, body, timeout=40)
    except HTTPError as error:
        log.warning("%s answered %s", url.split("?")[0][:60], error.code)
        if error.code in (403, 429):
            raise PlanError("The routing service is busy. Please try again in a minute.") from error
        raise PlanError("No truck route was found between these places for this load.") from error
    except (URLError, TimeoutError, ValueError) as error:
        raise PlanError("The routing service isn't answering. Please try again in a minute.") from error


def _truck_routes(stops, load_lb, alternates):
    truck = {"weight": round((load_lb + EMPTY_TRUCK_LB) * 0.000453592, 1)}
    body = {"locations": stops, "costing": "truck", "costing_options": {"truck": truck}, "alternates": alternates, "units": "miles"}
    answer = _ask_router(ROUTER, body)
    routes = []
    for trip in (answer["trip"], *(a["trip"] for a in answer.get("alternates", []))):
        steps = []
        for leg in trip["legs"]:
            shape = decode(leg["shape"])
            for step in leg["maneuvers"]:
                line = shape[step["begin_shape_index"] : step["end_shape_index"] + 1]
                steps.append((line, step["time"], step["length"], next(iter(step.get("street_names", [])), "")))
        routes.append(_join(steps))
    return routes


def _long_routes(stops, _load_lb, alternates):
    """The truck router stops at 1,500 km. Longer trips use a car router, slowed down to truck speed."""
    places = ";".join(f"{s['lon']:.5f},{s['lat']:.5f}" for s in stops)
    query = {"overview": "false", "steps": "true", "geometries": "polyline6", "alternatives": alternates or "false"}
    answer = _ask_router(f"{LONG_ROUTER}{places}?{urlencode(query)}")
    return [
        _join([
            (decode(step["geometry"]), step["duration"] * TRUCK_TIME, step["distance"] / 1609.344, step.get("ref", "").split(";")[0] or step["name"])
            for leg in route["legs"] for step in leg["steps"]
        ])
        for route in answer["routes"]
    ]


def _join(steps):
    """Build one path from (line, seconds, miles, road) steps, spreading each step's time along its line."""
    points, seconds, roads, clock = [], [], {}, 0.0
    for line, time, miles, road in steps:
        along = [0.0]
        for a, b in zip(line, line[1:]):
            along.append(along[-1] + miles_between(a, b))
        for point, done in zip(line, along):
            if not points or point != points[-1]:
                points.append(point)
                seconds.append(clock + time * (done / along[-1] if along[-1] else 0))
        clock += time
        if road:
            roads[road] = roads.get(road, 0) + miles
    seconds[-1] = clock
    return {"path": Path(points, seconds), "roads": roads}


def _name(route, others):
    """The longest road, then the road that most sets this route apart from the others."""
    roads = route["roads"]
    if not roads:
        return "local roads"
    longest = max(roads, key=roads.get)
    extra = {road: miles - max((o["roads"].get(road, 0) for o in others), default=0) for road, miles in roads.items() if road != longest}
    second = max(extra, key=extra.get, default=None)
    # A short street is no help to a driver choosing between routes.
    return f"{longest} and {second}" if second and extra[second] > route["path"].length * 0.03 else longest


def _every_half_mile(path):
    return (path.at(half / 2)[0] for half in range(int(path.length * 2) + 1))


def _is_new(route, others):
    """True if at least 15% of the route is more than a mile from every other route."""
    path = route["path"]
    samples = [path.at(path.length * i / 60)[0] for i in range(61)]
    for other in others:
        cells = {(round(lat * 50), round(lon * 50)) for lat, lon in _every_half_mile(other["path"])}
        near = sum(any((round(lat * 50) + a, round(lon * 50) + b) in cells for a in (-1, 0, 1) for b in (-1, 0, 1)) for lat, lon in samples)
        if near / len(samples) > 0.85:
            return False
    return True


def truck_roads(origin, destination):
    """Whether the trip is short enough for the router that knows truck limits."""
    return miles_between((origin["lat"], origin["lon"]), (destination["lat"], destination["lon"])) < TRUCK_ROUTER_MILES


def find_routes(origin, destination, load_lb, wanted=3):
    key = f"routes:{origin['lat']}:{origin['lon']}:{destination['lat']}:{destination['lon']}:{load_lb}:{wanted}"
    if not (routes := cache.get(key)):
        routes = _find_routes(origin, destination, load_lb, wanted)
        cache.set(key, routes, 600)
    return routes


def _find_routes(origin, destination, load_lb, wanted):
    ends = [{"lat": p["lat"], "lon": p["lon"]} for p in (origin, destination)]
    ask = _truck_routes if truck_roads(origin, destination) else _long_routes
    routes = []
    for route in ask(ends, load_lb, wanted - 1):
        if _is_new(route, routes):
            routes.append(route)
    # The router sometimes offers fewer than three. Then ask for a route through a point off to each side.
    main = routes[0]["path"]
    middle, _ = main.at(main.length / 2)
    heading = bearing(main.points[0], main.points[-1])
    for share, side in ((0.12, 90), (0.12, -90), (0.22, 90), (0.22, -90)):
        if len(routes) >= wanted:
            break
        lat, lon = move(middle, heading + side, max(main.length * share, 2))
        via = {"lat": lat, "lon": lon, "type": "through", "radius": 2000}
        try:
            route = ask([ends[0], via, ends[1]], load_lb, 0)[0]
        except PlanError:
            continue
        if route["path"].seconds[-1] < main.seconds[-1] * 1.8 and _is_new(route, routes):
            routes.append(route)
    return [{"path": r["path"], "via": _name(r, [o for o in routes if o is not r])} for r in routes[:wanted]]


class Forecast:
    """Hourly weather for one place."""

    def __init__(self, data):
        hourly = data["hourly"]
        self.utc_offset, self.zone = data["utc_offset_seconds"], data["timezone"]
        self.start = hourly["time"][0]
        self.wind, self.gusts = hourly["wind_speed_10m"], hourly["wind_gusts_10m"]
        self.rain = [None if r is None else r + (s or 0) for r, s in zip(hourly["rain"], hourly["showers"])]
        self.snow = hourly["snowfall"]

    def at(self, timestamp):
        position = (timestamp - self.start) / 3600
        hour = floor(position)
        if hour < 0 or hour + 1 >= len(self.wind):
            raise PlanError("The forecast doesn't reach the end of this trip. Choose an earlier departure.")
        part = position - hour
        # Wind is measured on the hour. Rain and snow are totals for the hour before, so 14:20 needs the 15:00 value.
        values = (self.wind[hour], self.wind[hour + 1], self.gusts[hour], self.gusts[hour + 1], self.rain[hour + 1], self.snow[hour + 1])
        if None in values:
            raise PlanError("The forecast has a gap for part of this trip. Choose an earlier departure.")
        wind, wind2, gust, gust2, rain, snow = values
        return {"wind": wind + (wind2 - wind) * part, "gust": gust + (gust2 - gust) * part, "rain": rain, "snow": snow}


def fetch_weather(places, first_day, last_day, supplied=None):
    """Return {place: Forecast}. Places are (lat, lon) pairs.

    `supplied` maps weather addresses to answers the visitor's browser fetched.
    """
    supplied = supplied or {}
    keys = {f"wx:{first_day}:{last_day}:{p[0]}:{p[1]}": p for p in dict.fromkeys(places)}
    found = {keys[k]: forecast for k, forecast in cache.get_many(keys).items()}
    missing = [p for p in keys.values() if p not in found]

    def address(group):
        query = {
            "latitude": ",".join(str(p[0]) for p in group), "longitude": ",".join(str(p[1]) for p in group),
            "hourly": "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall", "wind_speed_unit": "mph", "precipitation_unit": "inch",
            "timeformat": "unixtime", "timezone": "auto", "start_date": first_day, "end_date": last_day,
        }
        return f"{WEATHER}?{urlencode(query, safe=',')}"

    def load(group):
        url = address(group)
        answer = supplied.get(url) or _get_json(url)
        return dict(zip(group, map(Forecast, answer if isinstance(answer, list) else [answer])))

    groups = [missing[i : i + 100] for i in range(0, len(missing), 100)]
    try:
        with ThreadPoolExecutor(4) as pool:
            for group, result in zip(groups, pool.map(load, groups)):
                found.update(result)
                if address(group) in supplied:
                    continue  # Never share one visitor's data with another.
                cache.set_many({f"wx:{first_day}:{last_day}:{p[0]}:{p[1]}": f for p, f in result.items()}, 1800)
    except HTTPError as error:
        log.warning("Weather answered %s", error.code)
        if error.code == 429:  # Hosting companies share addresses, so other apps can use up the free limit.
            raise NeedWeather([url for url in map(address, groups) if url not in supplied]) from error
        raise PlanError("The weather service refused this trip's dates or places.") from error
    except (URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        raise PlanError("The weather service isn't answering. Please try again in a minute.") from error
    return found
