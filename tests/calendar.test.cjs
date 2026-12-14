// Unit tests for kit/FoamyCalendar.js (QML JS library, loaded in node
// through kit/node-loader.cjs, the way plugins load it).
// A zone with daylight saving, so a day step across the change is tested.
process.env.TZ = "Europe/Oslo";
const assert = require("assert");
const test = require("node:test");
const Calendar = require("../kit/node-loader.cjs").load("FoamyCalendar");

// Values from the library's vm context have its own prototypes.
const plain = (value) => JSON.parse(JSON.stringify(value));

test("keys name real local days only", () => {
  assert.strictEqual(Calendar.dateKey(2026, 11, 18), "2026-12-18");
  assert.strictEqual(Calendar.dateKey(2026, 11, 32), "2027-01-01");
  assert.deepStrictEqual(plain(Calendar.parseKey("2024-02-29")), { year: 2024, month: 1, day: 29 });
  for (const bad of ["2026-02-29", "2026-13-01", "2026-1-01", "2026-12-18T00:00", "", null, 20261218])
    assert.strictEqual(Calendar.parseKey(bad), null, JSON.stringify(bad));
});

test("addDays crosses months, years and daylight saving", () => {
  assert.strictEqual(Calendar.addDays("2026-12-31", 1), "2027-01-01");
  assert.strictEqual(Calendar.addDays("2024-03-01", -1), "2024-02-29");
  // Europe/Oslo and US zones change clocks in these weeks: one day each step.
  let key = "2026-03-25";
  for (let i = 0; i < 14; i++) key = Calendar.addDays(key, 1);
  assert.strictEqual(key, "2026-04-08");
  assert.strictEqual(Calendar.addDays("2026-11-05", -7), "2026-10-29");
  assert.throws(() => Calendar.addDays("2026-02-30", 1), /not a day key/);
});

test("ISO weeks at year boundaries", () => {
  assert.strictEqual(Calendar.isoWeek(2021, 0, 1), 53);
  assert.strictEqual(Calendar.isoWeek(2021, 0, 4), 1);
  assert.strictEqual(Calendar.isoWeek(2026, 11, 31), 53);
  assert.strictEqual(Calendar.isoWeek(2027, 0, 4), 1);
});

test("a month grid is six weeks from the week start, its month in place", () => {
  for (let start = 0; start < 7; start++) {
    const grid = Calendar.monthGrid(2024, 1, start, "2024-02-29");
    const days = grid.flatMap((w) => w.days);
    assert.strictEqual(grid.length, 6);
    assert.strictEqual(days.length, 42);
    assert.deepStrictEqual(plain(grid.map((w) => w.days[0].weekday)), Array(6).fill(start));
    assert.deepStrictEqual(plain(days.filter((d) => d.inMonth).map((d) => d.day)), Array.from({ length: 29 }, (_, i) => i + 1));
    assert.deepStrictEqual(plain(days.filter((d) => d.today).map((d) => d.key)), ["2024-02-29"]);
    for (let i = 1; i < days.length; i++) assert.strictEqual(Calendar.addDays(days[i - 1].key, 1), days[i].key);
  }
  // Each week's number is its Thursday's ISO week, whatever the start.
  for (const start of [0, 1, 6]) assert.deepStrictEqual(plain(Calendar.monthGrid(2021, 0, start, "").map((w) => w.week)), [53, 1, 2, 3, 4, 5]);
  assert.deepStrictEqual(plain(Calendar.weekdayOrder(6)), [6, 0, 1, 2, 3, 4, 5]);
});

test("stepMonth wraps years", () => {
  assert.deepStrictEqual(plain(Calendar.stepMonth(2026, 11, 1)), { year: 2027, month: 0 });
  assert.deepStrictEqual(plain(Calendar.stepMonth(2026, 0, -13)), { year: 2024, month: 11 });
});

test("a week start or month out of range is refused", () => {
  for (const bad of [-1, 7, 1.5, "1", null]) {
    assert.throws(() => Calendar.monthGrid(2026, 0, bad, ""), /week start/, JSON.stringify(bad));
    assert.throws(() => Calendar.weekdayOrder(bad), /week start/);
  }
  assert.throws(() => Calendar.monthGrid(2026, 12, 1, ""), /no month/);
});
