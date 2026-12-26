// Draws the weather field on a small canvas that the map stretches over the trip corridor.
// The slow part, finding each pixel's nearest forecast points, happens once per trip.
// Moving the slider only does a weighted sum, so it stays smooth.
import { PALETTE } from './risk.js';

const NEAREST = 5;
const mercator = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
const latitude = (y) => (Math.atan(Math.exp(y)) * 360) / Math.PI - 90;
const RAD = Math.PI / 180;

export function buildHeatmap(cells, longSide = 260) {
  const xs = cells.map((c) => c.lon * RAD);
  const ys = cells.map((c) => mercator(c.lat));
  let [west, east, south, north] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];

  // How far colour spreads from a forecast point: about twice the usual gap between points.
  const gaps = xs.map((x, i) => Math.min(...xs.map((x2, j) => (i === j ? Infinity : Math.hypot(x - x2, ys[i] - ys[j]))))).sort((a, b) => a - b);
  const reach = Math.max(gaps[Math.floor(gaps.length * 0.9)] * 2, 0.0008);
  west -= reach; east += reach; south -= reach; north += reach;
  const step = Math.max(east - west, north - south) / longSide;
  const width = Math.ceil((east - west) / step);
  const height = Math.ceil((north - south) / step);

  const pixels = []; const index = []; const weight = []; const fade = [];
  for (let row = 0; row < height; row++) {
    for (let col = 0; col < width; col++) {
      const x = west + (col + 0.5) * step; const y = north - (row + 0.5) * step;
      const near = [];
      for (let i = 0; i < xs.length; i++) {
        const d = Math.hypot(xs[i] - x, ys[i] - y);
        if (d < reach) near.push([d, i]);
      }
      if (!near.length) continue;
      near.sort((a, b) => a[0] - b[0]);
      const used = near.slice(0, NEAREST);
      const raw = used.map(([d]) => (1 - d / reach) ** 2 / (d / reach + 0.05) ** 2 + 1e-6);
      const sum = raw.reduce((a, b) => a + b);
      pixels.push(row * width + col);
      fade.push(Math.min(1, (1 - used[0][0] / reach) * 2.5));
      for (let k = 0; k < NEAREST; k++) { index.push(used[k]?.[1] ?? 0); weight.push(used[k] ? raw[k] / sum : 0); }
    }
  }

  const canvas = document.createElement('canvas');
  canvas.width = width; canvas.height = height;
  const context = canvas.getContext('2d');
  const image = context.createImageData(width, height);
  const now = new Float32Array(cells.length);

  function draw(hour) {
    const h = Math.min(Math.floor(hour), 47); const part = hour - h;
    cells.forEach((c, i) => { now[i] = c.scores[h] + (c.scores[h + 1] - c.scores[h]) * part; });
    for (let p = 0; p < pixels.length; p++) {
      let score = 0;
      for (let k = p * NEAREST; k < (p + 1) * NEAREST; k++) score += now[index[k]] * weight[k];
      const colour = Math.min(255, Math.round((score / 5) * 255)) * 4;
      const at = pixels[p] * 4;
      image.data[at] = PALETTE[colour]; image.data[at + 1] = PALETTE[colour + 1]; image.data[at + 2] = PALETTE[colour + 2];
      image.data[at + 3] = PALETTE[colour + 3] * fade[p];
    }
    context.putImageData(image, 0, 0);
  }

  const [w, e, n, s] = [west / RAD, (west + width * step) / RAD, latitude(north), latitude(north - height * step)];
  return { canvas, draw, corners: [[w, n], [e, n], [e, s], [w, s]] };
}
