# Clear Haul

**Live app:** https://clear-haul-yiq6.onrender.com (the first visit can take about a minute, because the free server sleeps)

Clear Haul helps a truck driver choose the safest route. It compares three routes using the weather **at the hour the truck reaches each point**, the load weight and the travel time.

Built with Django and React. It needs no API keys.

## Run it

You need Python 3.12 or newer and Node 22 or newer.

```sh
pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..
python manage.py runserver
```

Open http://localhost:8000. While changing the page, run `npm run dev` in `frontend` as well and use the address it prints.

Tests: `python manage.py test`, and `npm test` in `frontend`.

## How it works

1. **Places.** [Photon](https://photon.komoot.io) turns the text into coordinates. If it refuses the request, [Nominatim](https://nominatim.org) does it.
2. **Routes.** [Valhalla](https://valhalla.github.io/valhalla/) returns up to three truck routes for the load. If there are fewer, the app asks for routes through a point on each side of the main one. Near copies are dropped.
3. **Arrival times.** Each road step has its own driving time, so arrival at a checkpoint depends on the roads before it, not on an average speed.
4. **Weather.** [Open-Meteo](https://open-meteo.com) gives hourly wind, rain and snow at every checkpoint. The free limit is per address, and hosting companies share addresses. If the server is refused, the visitor’s browser fetches the weather and sends it back for that plan only.
5. **Risk.** The worst of wind, rain and snow sets the level. The load rules can then raise it.
6. **Recommendation.** Routes are sorted by the rules below.

| Code | Job |
|---|---|
| `planner/risk.py` | The risk table, load rules and ranking. No network, easy to check |
| `planner/plan.py` | Builds the plan: checkpoints, weather, heatmap |
| `planner/services.py` | The outside services |
| `planner/geo.py` | Distances and route lines |
| `frontend/src/heatmap.js` | Draws the heatmap |
| `frontend/src/RouteMap.jsx` | The map |

## Choices where the brief left room

- **Edges.** The table has small gaps (34 to 35 mph) and shared edges (0.25 in/hr). A value on an edge takes the more serious level. Exactly 1.00 in/hr of rain and 3.0 in/hr of snow stay Severe, because the table says "above" for No Travel.
- **Miles at each level.** A checkpoint stands for the road halfway to its neighbours.
- **No Travel.** The brief's order starts with Severe miles. I put No Travel miles before it. If every route has some, the app says not to travel.
- **Average risk** is compared to one decimal. In testing, exact comparison chose a route 8 hours longer to gain 0.01.
- **Wind** means steady wind, as in the table. Gusts are shown when you click a checkpoint.
- **Rain and snow** are totals for the hour the truck is there. An arrival at 14:20 uses 14:00 to 15:00.
- **The slider** starts at departure, so the heatmap matches the trip. A marker shows where the truck would be.

## The heatmap

The server sends one score per hour for points on and beside the routes. The browser works out once which points affect each pixel. Moving the slider then only recalculates colours, which took about 0.7 ms per frame for a 1,000-mile trip.

## Limits

- Trips over about 930 miles in a straight line use [OSRM](https://project-osrm.org), because the free truck router stops there. It doesn't know truck limits such as low bridges. The app adds 10% to its driving time and tells the user.
- Driving time leaves out rest stops.
- On long trips with close checkpoints, nearby points share a forecast to stay inside the free weather limit.
- Mainland United States only, up to 10 days ahead.

Built with help from Claude Code.
