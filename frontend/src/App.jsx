import { useEffect, useState } from 'react';
import RouteMap from './RouteMap.jsx';
import { LEVELS, describe, duration, localTime } from './risk.js';

const soon = () => {
  const d = new Date(Date.now() + 3600e3);
  return new Date(d - d.getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
};

// Usually the server gets the weather. When the free service refuses it, the server lists what it needs and we fetch it here.
async function requestPlan(form) {
  const weather = {};
  for (let round = 0; round < 4; round++) {
    const response = await fetch('/api/plan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...form, weather }) })
      .catch(() => { throw new Error('We can’t reach the server. Check your connection and try again.'); });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error ?? 'Something went wrong. Please try again.');
    if (!data.need_weather) return data;
    await Promise.all(data.need_weather.map(async (url) => {
      const answer = await fetch(url).then((r) => (r.ok ? r.json() : Promise.reject())).catch(() => { throw new Error('The weather service isn’t answering. Please try again in a few minutes.'); });
      for (const place of [answer].flat()) place.hourly.time.length = 1; // The server only needs the first hour.
      weather[url] = answer;
    }));
  }
  throw new Error('The weather service isn’t answering. Please try again in a few minutes.');
}

export default function App() {
  const [form, setForm] = useState({ origin: 'Denver, CO', destination: 'Chicago, IL', departure: soon(), load_lb: '42000', interval: '25' });
  const [plan, setPlan] = useState(null);
  const [selected, setSelected] = useState(null);
  const [hour, setHour] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [showHeat, setShowHeat] = useState(true);
  const [state, setState] = useState({ busy: false, error: '' });
  const field = (name) => ({ name, value: form[name], onChange: (e) => setForm({ ...form, [name]: e.target.value }), required: true });

  async function submit(event) {
    event.preventDefault();
    setState({ busy: true, error: '' });
    try {
      const data = await requestPlan(form);
      setPlan(data); setSelected(data.routes[0].id); setHour(0); setPlaying(false);
      setState({ busy: false, error: '' });
    } catch (error) { setState({ busy: false, error: error.message }); }
  }

  useEffect(() => {
    if (!playing) return undefined;
    let last = performance.now(); let frame;
    const tick = (now) => {
      const passed = (now - last) / 1000; last = now;
      setHour((h) => { if (h + passed * 4 >= 48) { setPlaying(false); return 48; } return h + passed * 4; });
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  const route = plan?.routes.find((r) => r.id === selected);
  const startOffset = plan?.routes[0].checkpoints[0].utc_offset;
  return (
    <div className="app">
      <div className="side">
        <header><h1>Clear Haul</h1><p>Find the safest truck route for your load and the weather.</p></header>
        <form onSubmit={submit}>
          <label>From <input {...field('origin')} maxLength="200" /></label>
          <label>To <input {...field('destination')} maxLength="200" /></label>
          <label className="wide">Departure, local time at the start <input type="datetime-local" {...field('departure')} /></label>
          <label>Load weight (lb) <input type="number" min="0" max="100000" {...field('load_lb')} /></label>
          <label>Check weather every <select {...field('interval')}><option value="10">10 miles</option><option value="25">25 miles</option><option value="50">50 miles</option></select></label>
          <button className="primary wide" disabled={state.busy}>{state.busy ? 'Checking routes and weather…' : 'Compare routes'}</button>
          {state.error && <p className="error wide" role="alert">{state.error}</p>}
        </form>
        {plan && (
          <section aria-live="polite">
            <div className={plan.travel_advised ? 'verdict' : 'verdict stop'}>
              <h2>{plan.travel_advised ? `Take ${plan.routes[0].via}` : 'Don’t travel at this time'}</h2>
              <p>{plan.reason}</p>
              {!plan.truck_roads && <p>Trips over 930 miles don’t check truck limits such as low bridges. Check those yourself.</p>}
            </div>
            <div className="routes" role="radiogroup" aria-label="Routes, best first">
              {plan.routes.map((r, i) => <RouteCard key={r.id} route={r} best={i === 0 && plan.travel_advised} chosen={r.id === selected} onChoose={() => setSelected(r.id)} />)}
            </div>
            <Checkpoints route={route} />
          </section>
        )}
      </div>
      <main>
        <RouteMap plan={plan} selected={selected} onSelect={setSelected} hour={hour} showHeat={showHeat} />
        {plan && (
          <div className="time">
            <div className="time-row">
              <button type="button" onClick={() => { if (hour >= 48) setHour(0); setPlaying(!playing); }}>{playing ? 'Pause' : 'Play'}</button>
              <label className="slider"><span>Forecast {Math.round(hour)} h after departure: <b>{localTime(plan.departure + Math.round(hour) * 3600, startOffset)}</b></span>
                <input type="range" min="0" max="48" step="0.1" value={hour} aria-valuetext={`${Math.round(hour)} hours after departure`} onChange={(e) => { setPlaying(false); setHour(Number(e.target.value)); }} /></label>
              <label className="check"><input type="checkbox" checked={showHeat} onChange={(e) => setShowHeat(e.target.checked)} /> Heatmap</label>
            </div>
            <ul className="legend">{LEVELS.map((l) => <li key={l.name}><i style={{ background: l.color }} />{l.name}</li>)}<li><i className="ring" />Your truck</li></ul>
          </div>
        )}
      </main>
    </div>
  );
}

function RouteCard({ route, best, chosen, onChoose }) {
  const last = route.checkpoints.at(-1);
  return (
    <label className={chosen ? 'card chosen' : 'card'}>
      <input type="radio" name="route" checked={chosen} onChange={onChoose} />
      <span className="card-title">{route.via}{best && <em>Recommended</em>}</span>
      <span>{duration(route.duration_s)}, {Math.round(route.miles)} miles. Arrives {localTime(last.eta, last.utc_offset)}</span>
      <span className="bar" aria-hidden="true">{route.checkpoints.map((c) => <i key={c.mile} style={{ background: LEVELS[c.level].color }} />)}</span>
      <span className="miles">{route.miles_by_level.map((m, i) => (m > 0 ? `${LEVELS[i].name} ${Math.round(m)} mi` : null)).filter(Boolean).join(', ')}. Average risk {route.average_risk} of 4</span>
    </label>
  );
}

function Checkpoints({ route }) {
  return (
    <details>
      <summary>All {route.checkpoints.length} checkpoints on this route</summary>
      <table>
        <thead><tr><th>Mile</th><th>Arrival</th><th>Risk</th><th>Weather</th></tr></thead>
        <tbody>{route.checkpoints.map((c) => <tr key={c.mile}><td>{Math.round(c.mile)}</td><td>{localTime(c.eta, c.utc_offset)}</td><td><i className="dot" style={{ background: LEVELS[c.level].color }} />{LEVELS[c.level].name}</td><td>{describe(c)}</td></tr>)}</tbody>
      </table>
    </details>
  );
}
