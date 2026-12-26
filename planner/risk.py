"""The risk table, load rules and route ranking from the assessment brief."""

LEVELS = ("Low", "Moderate", "High", "Severe", "No Travel")
LOW, MODERATE, HIGH, SEVERE, NO_TRAVEL = range(5)

# Where each level above Low begins. The table leaves small gaps (34 to 35 mph) and shared
# edges (0.25 in/hr), so a value on an edge always takes the more serious level.
WIND = (25, 35, 45, 55)
RAIN = (0.10, 0.25, 0.50, 1.00)
SNOW = (0.5, 1.0, 2.0, 3.0)


def _score(value, limits, top_inclusive):
    """A smooth 0 to 5 score. Its whole part is the level, so the heatmap and the table always agree."""
    if value > limits[3] or (top_inclusive and value == limits[3]):
        return 4 + min((value - limits[3]) / limits[3], 0.999)
    edges = (0, *limits)
    for level in range(3, -1, -1):
        if value >= edges[level]:
            return level + min((value - edges[level]) / (edges[level + 1] - edges[level]), 0.999)
    return 0.0


def wind_score(mph, load_lb):
    score = _score(mph, WIND, top_inclusive=True)
    if int(score) == HIGH and load_lb > 40_000:
        return score + 1
    if int(score) == SEVERE and load_lb > 30_000:
        return score + 1
    return score


def assess(wind_mph, rain_in, snow_in, load_lb):
    """Return (score, cause). The worst of the three conditions decides."""
    # The table says "No Travel" only above 1.00 in/hr of rain and 3.0 in/hr of snow.
    scores = {
        "wind": wind_score(wind_mph, load_lb),
        "rain": _score(rain_in, RAIN, top_inclusive=False),
        "snow": _score(snow_in, SNOW, top_inclusive=False),
    }
    cause = max(scores, key=scores.get)
    return scores[cause], cause


def summarise(checkpoints, total_miles):
    """Miles at each level. A checkpoint stands for the road halfway to each neighbour."""
    miles = [0.0] * 5
    for i, point in enumerate(checkpoints):
        start = 0 if i == 0 else (checkpoints[i - 1]["mile"] + point["mile"]) / 2
        end = total_miles if i == len(checkpoints) - 1 else (point["mile"] + checkpoints[i + 1]["mile"]) / 2
        miles[point["level"]] += end - start
    average = sum(level * m for level, m in enumerate(miles)) / total_miles if total_miles else 0
    return {"miles_by_level": [round(m, 1) for m in miles], "average_risk": round(average, 2)}


def rank_key(route):
    """The brief's order: fewest Severe miles, fewest High miles, lowest average risk, shortest time.

    No Travel miles come first because no other advantage can make such a route acceptable.
    Average risk is compared to one decimal. Otherwise a gain of 0.01 could cost hours of driving.
    """
    miles = route["miles_by_level"]
    return (miles[NO_TRAVEL], miles[SEVERE], miles[HIGH], round(route["average_risk"], 1), route["duration_s"])
