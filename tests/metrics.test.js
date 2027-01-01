"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const stats = require("../static/metrics");

test("counts and ratios use platform totals and preserve actual zeros", () => {
  const raw = { view: 1200, danmaku: 150, reply: 12, favorite: 60, coin: 0, like: 450 };
  assert.deepEqual(stats.measure(raw), {
    ...raw, per_danmaku: 8, per_reply: 100, per_favorite: 20, per_like: 1200 / 450,
  });
  assert.equal(stats.format("per_like", stats.measure(raw).per_like), "2.67");
  assert.equal(stats.format("coin", 0), "0");
  assert.equal(stats.measure({ view: 0, reply: 1 }).per_reply, 0);
});

test("missing or invalid values and zero denominators never produce infinity", () => {
  const item = stats.measure({ view: 30, danmaku: 0, reply: -1, favorite: "2" });
  for (const key of Object.keys(stats.ratios)) {
    assert.equal(item[key], null);
    assert.equal(stats.format(key, item[key]), "—");
  }
  assert.equal(stats.measure({ reply: 1 }).per_reply, null);
});

test("fall back to the initial counters without confusing downloaded comments with platform totals", () => {
  const v = { play_count: 50, reply_count: 5, comment_count: 2, like_count: 3, latest_json: '{"view":80,"like":0}' };
  const current = stats.measure(stats.latest(v), stats.cached(v));
  assert.equal(current.per_reply, 16);
  assert.equal(current.per_like, null);
  assert.equal(stats.cached({ comment_count: 4 }).reply, null);
  assert.deepEqual(stats.latest({ latest_json: "invalid" }), {});
});

test("every metric supports numeric ascending and descending with missing values last", () => {
  for (const key of [...Object.keys(stats.counts), ...Object.keys(stats.ratios)]) {
    const rows = [null, 2, 12, 0].map((n) => ({ metrics: { [key]: n } }));
    for (const desc of [false, true]) {
      const sorted = stats.sort(rows.slice(), key, desc).map((item) => item.metrics[key]);
      assert.deepEqual(sorted, desc ? [12, 2, 0, null] : [0, 2, 12, null]);
    }
  }
});

test("keep newest-first ties and compare full ratios before rounding", () => {
  const rows = [1001, 1002, 1001].map((view, id) => ({
    id, metrics: stats.measure({ view, like: 1000 }),
  }));
  assert.deepEqual(stats.sort(rows.slice(), "time", true), rows);
  assert.deepEqual(stats.sort(rows.slice(), "time", false), [...rows].reverse());
  assert.deepEqual(stats.sort(rows, "per_like", true).map((v) => v.id), [1, 0, 2]);
});
