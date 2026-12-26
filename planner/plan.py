from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import risk, services
from .geo import move
from .services import PlanError

HEATMAP_HOURS = 48
MAX_CELLS = 400  # Keeps one plan inside the weather service's free limit of 600 places a minute.


def make_plan(origin_text, destination_text, departure_text, load_lb, interval, supplied=None):
    with ThreadPoolExecutor(2) as pool:
        origin, destination = pool.map(services.geocode, (origin_text, destination_text))
    if abs(origin["lat"] - destination["lat"]) + abs(origin["lon"] - destination["lon"]) < 0.02:
        raise PlanError("The start and the destination are the same place.")

    departure = _local_departure(origin, departure_text, supplied)
    routes = services.find_routes(origin, destination, load_lb)
    stops = [_checkpoints(r["path"], interval) for r in routes]
    corridor = _corridor([r["path"] for r in routes])

    size = 0.1
    while len({_cell(p, size) for group in (*stops, corridor) for p in (_place(x) for x in group)}) > MAX_CELLS:
        size = round(size + 0.05, 2)
    cells = [_cell(_place(x), size) for group in (*stops, corridor) for x in group]
    longest = max(r["path"].seconds[-1] for r in routes)
    last_moment = departure + timedelta(seconds=max(longest, HEATMAP_HOURS * 3600))
    first_day, last_day = departure.date() - timedelta(days=1), last_moment.date() + timedelta(days=1)
    last_day = min(last_day, datetime.now(UTC).date() + timedelta(days=15))
    weather = services.fetch_weather(cells, first_day.isoformat(), last_day.isoformat(), supplied)

    start = departure.timestamp()
    results = []
    for number, (route, checkpoints) in enumerate(zip(routes, stops), 1):
        path = route["path"]
        points = [_assess(c, weather[_cell(_place(c), size)], start, load_lb) for c in checkpoints]
        results.append({
            "id": number, "via": route["via"], "miles": round(path.length, 1), "duration_s": round(path.seconds[-1]),
            "line": [[round(lon, 5), round(lat, 5)] for lat, lon in path.thinned(max(path.length / 6000, 0.02))],
            "checkpoints": points, **risk.summarise(points, path.length),
        })
    results.sort(key=risk.rank_key)
    best = results[0]
    return {
        "origin": origin, "destination": destination, "departure": round(start), "load_lb": load_lb, "interval": interval,
        "routes": results, "travel_advised": best["miles_by_level"][risk.NO_TRAVEL] == 0, "reason": _reason(results),
        "heatmap": _heatmap(corridor, weather, size, start, load_lb), "weather_grid_degrees": size, "truck_roads": services.truck_roads(origin, destination),
    }


def _local_departure(origin, text, supplied):
    """The driver types the time shown on a clock at the starting place."""
    try:
        local = datetime.fromisoformat(text)
    except ValueError as error:
        raise PlanError("Enter a valid departure date and time.") from error
    today = datetime.now(UTC).date().isoformat()
    place = (round(origin["lat"], 1), round(origin["lon"], 1))
    zone = ZoneInfo(services.fetch_weather([place], today, today, supplied)[place].zone)
    departure = local.replace(tzinfo=zone).astimezone(UTC)
    now = datetime.now(UTC)
    if departure < now - timedelta(hours=1):
        raise PlanError("That departure time has passed. Choose a time from now on.")
    if departure > now + timedelta(days=10):
        raise PlanError("Choose a departure in the next 10 days. Forecasts don't go far enough after that.")
    return departure


def _checkpoints(path, interval):
    miles = [float(m) for m in range(0, int(path.length) + 1, interval)]
    if path.length - miles[-1] > interval * 0.25 or len(miles) == 1:
        miles.append(path.length)
    else:
        miles[-1] = path.length  # Avoid two checkpoints almost on top of each other at the end.
    out = []
    for mile in miles:
        (lat, lon), seconds = path.at(mile)
        out.append({"mile": round(mile, 1), "lat": lat, "lon": lon, "seconds": seconds})
    return out


def _assess(point, forecast, start, load_lb):
    eta = start + point["seconds"]
    now = forecast.at(eta)
    score, cause = risk.assess(now["wind"], now["rain"], now["snow"], load_lb)
    return {
        "mile": point["mile"], "lat": round(point["lat"], 5), "lon": round(point["lon"], 5),
        "eta": round(eta), "utc_offset": forecast.utc_offset, "level": int(score), "cause": cause,
        "wind": round(now["wind"], 1), "gust": round(now["gust"], 1), "rain": round(now["rain"], 2), "snow": round(now["snow"], 2),
    }


def _corridor(paths):
    """Points on and beside every route, for the heatmap."""
    points = []
    for path in paths:
        width = min(max(path.length * 0.08, 6), 35)
        count = min(max(int(path.length / 12), 6), 30)
        for i in range(count + 1):
            mile = path.length * i / count
            centre, heading = path.at(mile)[0], path.heading(mile)
            points += [centre, move(centre, heading + 90, width), move(centre, heading - 90, width)]
    return points


def _heatmap(corridor, weather, size, start, load_lb):
    out = []
    for lat, lon in dict.fromkeys(_cell(p, size) for p in corridor):
        forecast = weather[(lat, lon)]
        scores = []
        for hour in range(HEATMAP_HOURS + 1):
            now = forecast.at(start + hour * 3600)
            scores.append(round(risk.assess(now["wind"], now["rain"], now["snow"], load_lb)[0], 2))
        out.append({"lat": lat, "lon": lon, "scores": scores})
    return out


def _place(x):
    return (x["lat"], x["lon"]) if isinstance(x, dict) else x


def _cell(point, size):
    return round(round(point[0] / size) * size, 2), round(round(point[1] / size) * size, 2)


def _reason(routes):
    best = routes[0]
    miles = best["miles_by_level"]
    if miles[risk.NO_TRAVEL]:
        return f"Every route has No Travel conditions. The least affected still has {miles[risk.NO_TRAVEL]:g} such miles. Wait, or choose another departure."
    if len(routes) == 1:
        return "This is the only truck route we found."
    other = routes[1]
    theirs = other["miles_by_level"]
    for level in (risk.NO_TRAVEL, risk.SEVERE, risk.HIGH):
        if miles[level] != theirs[level]:
            return f"It has {miles[level]:g} {risk.LEVELS[level]} miles. The next best route has {theirs[level]:g}."
    if round(best["average_risk"], 1) != round(other["average_risk"], 1):
        return f"Severe and High miles are equal, and its average risk is lower: {best['average_risk']:g} against {other['average_risk']:g}."
    minutes = round((other["duration_s"] - best["duration_s"]) / 60)
    return f"The weather risk is about the same on the best two routes, and this one is {minutes} minutes faster."
