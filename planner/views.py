import json
import logging

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from .plan import make_plan
from .services import NeedWeather, PlanError

log = logging.getLogger(__name__)
PLANS_PER_MINUTE = 20  # One plan can take three requests when the browser fetches the weather.


def _read(request):
    try:
        data = json.loads(request.body)
        origin, destination, departure = (data[k].strip()[:200] for k in ("origin", "destination", "departure"))
        load, interval = int(data["load_lb"]), int(data["interval"])
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise PlanError("Fill in every field.") from error
    if not (origin and destination and departure):
        raise PlanError("Fill in every field.")
    if not 0 <= load <= 100_000:
        raise PlanError("Enter a load between 0 and 100,000 lb.")
    if interval not in (10, 25, 50):
        raise PlanError("Check the weather every 10, 25 or 50 miles.")
    weather = data.get("weather")
    return origin, destination, departure, load, interval, weather if isinstance(weather, dict) else None


@require_POST
def plan(request):
    # One visitor must not use up the free limits of the outside services.
    client = request.headers.get("X-Forwarded-For", request.META.get("REMOTE_ADDR", "")).split(",")[0].strip()[:60]
    key = f"plans:{client}"
    cache.add(key, 0, 60)
    if cache.incr(key) > PLANS_PER_MINUTE:
        return JsonResponse({"error": "Too many plans at once. Please wait a minute."}, status=429)
    try:
        return JsonResponse(make_plan(*_read(request)))
    except NeedWeather as need:
        return JsonResponse({"need_weather": need.urls})
    except PlanError as error:
        return JsonResponse({"error": str(error)}, status=400)
    except Exception:
        log.exception("Planning failed")
        return JsonResponse({"error": "Something went wrong. Please try again."}, status=500)


@require_GET
def health(request):
    return JsonResponse({"ok": True})
