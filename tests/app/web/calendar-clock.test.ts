import assert from 'node:assert/strict';
import test from 'node:test';
import {calendarClock} from '../../../src/app/web/src/calendar/calendar-clock.ts';

test('UTC and local clocks retain the leap second and its fractional part', () => {
  const utc = calendarClock(.1, 'UTC');
  const local = calendarClock(.1, 'Asia/Kolkata');
  assert.equal(utc('2016-12-31T23:59:60.125000000Z'), '23:59:60,125');
  assert.match(local('2016-12-31T23:59:60.125000000Z'), /^05:29:60,125/);
  assert.match(local('2017-01-01T00:00:00.125000000Z'), /^05:30:00,125/);
});

test('repeated local hour has distinct offsets in the two clock labels', () => {
  const berlin = calendarClock(7200, 'Europe/Berlin');
  const summer = berlin('2024-10-27T00:15:00Z');
  const winter = berlin('2024-10-27T01:15:00Z');
  assert.match(summer, /02:15.*\+2/);
  assert.match(winter, /02:15.*\+1/);
});
