import test from 'node:test';
import assert from 'node:assert/strict';
import { LEVELS, PALETTE, duration, localTime, pointAlong, truckAt } from './risk.js';

test('each level starts in its own legend colour', () => {
  LEVELS.forEach(({ color }, level) => {
    const i = Math.ceil((level / 5) * 255) * 4;
    assert.equal(`#${[0, 1, 2].map((c) => PALETTE[i + c].toString(16).padStart(2, '0')).join('')}`, color);
  });
});
test('the truck moves between checkpoints and disappears after arrival', () => {
  const stops = [{ mile: 0, eta: 1000 }, { mile: 50, eta: 4600 }, { mile: 80, eta: 8200 }];
  assert.equal(truckAt(stops, 1000, 0), 0);
  assert.equal(truckAt(stops, 1000, 1800), 25);
  assert.equal(truckAt(stops, 1000, 5400), 65);
  assert.equal(truckAt(stops, 1000, 9000), null);
  assert.deepEqual(pointAlong([[0, 0], [10, 0]], 0.25), [2.5, 0]);
});
test('times', () => {
  assert.equal(duration(3599), '1 h 0 min'); assert.equal(duration(1500), '25 min');
  assert.equal(localTime(1798352728, -25200), 'Sat 11:25 PM');
});
