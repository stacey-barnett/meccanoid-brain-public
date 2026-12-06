const test = require("node:test");
const assert = require("node:assert/strict");
const { expressions, neutral, accept, presentation, fixture } = require("./eyes.js");

test("the fixture uses schema fields from the Brain expression endpoint", () => {
  for (const expression of Object.keys(expressions)) {
    const packet = fixture(expression, "attending", 0.7, { x: 0.2, y: null }, 100);
    const state = accept(packet, 100, 4000);
    assert.equal(state.expression, expression);
    assert.equal(state.x, 0.2);
    assert.equal(state.y, 0.5);
    assert.equal(state.deadline, 8000);
  }
});

test("expiry and connection loss return to neutral using local monotonic time", () => {
  const state = accept(fixture("curious", "thinking", 1, null, 100, 2), 101, 800);
  assert.equal(presentation(state, 1799).expression, "curious");
  assert.equal(presentation(state, 1800), neutral);
  assert.equal(presentation(null, 800), neutral);
});

test("unsupported schemas, bad clock, ranges and expressions are rejected", () => {
  const base = fixture("happy", "speaking", 0.5, null, 100);
  for (const edit of [
    { schema_version: 2 }, { observed_at: 105 }, { expires_at: 99 },
    { intensity: 1.5 }, { gaze: { x: -0.2, y: 0.5 } }, { expression: "other" },
    { activity: "other" },
  ]) assert.equal(accept({ ...base, ...edit }, 100, 0), null);
});
