export const LEVELS = [
  { name: 'Low', color: '#2f9e5b' }, { name: 'Moderate', color: '#e3b505' }, { name: 'High', color: '#ef7d1a' },
  { name: 'Severe', color: '#d1282e' }, { name: 'No Travel', color: '#6b1d7c' },
];

const rgb = LEVELS.map(({ color }) => [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16)));

// A table of 256 colours for scores 0 to 5. Each level starts at its own colour and blends into the next.
export const PALETTE = new Uint8ClampedArray(256 * 4);
for (let i = 0; i < 256; i++) {
  const score = (i / 255) * 5;
  const level = Math.min(Math.floor(score), 4);
  const next = rgb[Math.min(level + 1, 4)];
  const mix = Math.max(0, (score - level - 0.6) / 0.4); // Stay on the level's colour, then blend near the edge.
  for (let c = 0; c < 3; c++) PALETTE[i * 4 + c] = rgb[level][c] + (next[c] - rgb[level][c]) * mix;
  PALETTE[i * 4 + 3] = score < 1 ? 70 + score * 60 : 165; // Calm weather stays faint.
}

export function duration(seconds) {
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

// The clock at that place, not the clock of the person looking at the screen.
export function localTime(timestamp, utcOffset) {
  return new Date((timestamp + utcOffset) * 1000).toLocaleString('en-US', { timeZone: 'UTC', weekday: 'short', hour: 'numeric', minute: '2-digit' });
}

export const describe = (c) => `Wind ${c.wind} mph, rain ${c.rain} in/hr, snow ${c.snow} in/hr`;

// Where the truck is after some seconds. Returns null after arrival.
export function truckAt(checkpoints, departure, seconds) {
  const now = departure + seconds;
  const i = checkpoints.findIndex((c) => c.eta >= now);
  if (i < 0) return null;
  if (i === 0) return checkpoints[0].mile;
  const [a, b] = [checkpoints[i - 1], checkpoints[i]];
  return a.mile + ((b.mile - a.mile) * (now - a.eta)) / (b.eta - a.eta);
}

export function pointAlong(line, share) {
  const lengths = [0];
  for (let i = 1; i < line.length; i++) {
    const k = Math.cos((line[i][1] * Math.PI) / 180);
    lengths.push(lengths[i - 1] + Math.hypot((line[i][0] - line[i - 1][0]) * k, line[i][1] - line[i - 1][1]));
  }
  const target = share * lengths.at(-1);
  const i = Math.max(1, lengths.findIndex((l) => l >= target));
  const t = (target - lengths[i - 1]) / (lengths[i] - lengths[i - 1] || 1);
  return [0, 1].map((k) => line[i - 1][k] + (line[i][k] - line[i - 1][k]) * t);
}
