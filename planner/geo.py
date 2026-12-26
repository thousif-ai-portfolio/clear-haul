from bisect import bisect_left
from math import asin, atan2, cos, degrees, radians, sin, sqrt

EARTH_MILES = 3958.8


def miles_between(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_MILES * asin(sqrt(h))


def bearing(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    return degrees(atan2(sin(lon2 - lon1) * cos(lat2), cos(lat1) * sin(lat2) - sin(lat1) * cos(lat2) * cos(lon2 - lon1)))


def move(point, heading, miles):
    lat, lon, angle, d = radians(point[0]), radians(point[1]), radians(heading), miles / EARTH_MILES
    lat2 = asin(sin(lat) * cos(d) + cos(lat) * sin(d) * cos(angle))
    lon2 = lon + atan2(sin(angle) * sin(d) * cos(lat), cos(d) - sin(lat) * sin(lat2))
    return degrees(lat2), degrees(lon2)


def decode(text, precision=6):
    """Decode an encoded polyline into (lat, lon) points."""
    points, index, lat, lon, factor = [], 0, 0, 0, 10**precision
    while index < len(text):
        change = []
        for _ in range(2):
            shift = value = 0
            while True:
                byte = ord(text[index]) - 63
                index += 1
                value |= (byte & 31) << shift
                shift += 5
                if byte < 32:
                    break
            change.append(~(value >> 1) if value & 1 else value >> 1)
        lat, lon = lat + change[0], lon + change[1]
        points.append((lat / factor, lon / factor))
    return points


class Path:
    """A route line that knows its distance and driving time at every point."""

    def __init__(self, points, seconds):
        self.points, self.seconds = points, seconds
        self.miles = [0.0]
        for a, b in zip(points, points[1:]):
            self.miles.append(self.miles[-1] + miles_between(a, b))

    @property
    def length(self):
        return self.miles[-1]

    def at(self, mile):
        """Return (point, seconds) at a distance from the start."""
        i = min(max(bisect_left(self.miles, mile), 1), len(self.miles) - 1)
        span = self.miles[i] - self.miles[i - 1]
        t = min(max((mile - self.miles[i - 1]) / span, 0), 1) if span else 0
        (lat1, lon1), (lat2, lon2) = self.points[i - 1], self.points[i]
        seconds = self.seconds[i - 1] + (self.seconds[i] - self.seconds[i - 1]) * t
        return (lat1 + (lat2 - lat1) * t, lon1 + (lon2 - lon1) * t), seconds

    def heading(self, mile):
        return bearing(self.at(max(mile - 2, 0))[0], self.at(min(mile + 2, self.length))[0])

    def thinned(self, gap):
        """Drop points closer than `gap` miles, so the browser gets a light line."""
        kept, last = [self.points[0]], 0.0
        for point, mile in zip(self.points[1:-1], self.miles[1:-1]):
            if mile - last >= gap:
                kept.append(point)
                last = mile
        return [*kept, self.points[-1]]
