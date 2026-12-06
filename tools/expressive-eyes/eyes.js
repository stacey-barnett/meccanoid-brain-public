/* Pure display contract adapter. Fixture data never reaches a network or device. */
(function (root) {
  "use strict";

  const expressions = Object.freeze({
    neutral:    { color: "#82f3ce", opening: 0.86, tilt: 0, brow: 0, pupil: 1 },
    curious:    { color: "#8ef8e3", opening: 0.92, tilt: 0.08, brow: 0.07, pupil: 0.92 },
    happy:      { color: "#c4fa88", opening: 0.60, tilt: -0.02, brow: 0.11, pupil: 0.82 },
    surprised:  { color: "#f9df88", opening: 1.10, tilt: 0, brow: 0.18, pupil: 0.72 },
    frustrated: { color: "#ffa77f", opening: 0.66, tilt: -0.14, brow: -0.05, pupil: 0.86 },
    sleepy:     { color: "#b8b8f7", opening: 0.37, tilt: 0.03, brow: -0.07, pupil: 0.77 },
  });
  const activities = ["idle", "attending", "listening", "speaking", "thinking", "exploring", "recovering"];
  const neutral = Object.freeze({ activity: "idle", expression: "neutral", intensity: 0, x: 0.5, y: 0.5 });
  const within = (value) => Number.isFinite(value) && value >= 0 && value <= 1;

  function accept(payload, wallSeconds, localMs) {
    if (!payload || payload.schema_version !== 1 || !Object.hasOwn(expressions, payload.expression)
        || !activities.includes(payload.activity) || !within(payload.intensity)
        || !Number.isFinite(payload.observed_at) || !Number.isFinite(payload.expires_at)
        || payload.observed_at > wallSeconds + 2 || payload.expires_at <= wallSeconds
        || payload.expires_at < payload.observed_at) {
      return null;
    }
    const gaze = payload.gaze;
    if (gaze !== null && (!gaze || typeof gaze !== "object"
        || !(gaze.x === null || within(gaze.x)) || !(gaze.y === null || within(gaze.y)))) {
      return null;
    }
    return {
      activity: payload.activity,
      expression: payload.expression,
      intensity: payload.intensity,
      x: gaze?.x ?? 0.5,
      y: gaze?.y ?? 0.5,
      deadline: localMs + (payload.expires_at - wallSeconds) * 1000,
    };
  }

  function presentation(sample, localMs) {
    return sample && sample.deadline > localMs ? sample : neutral;
  }

  function fixture(expression, activity, intensity, gaze, now, lifetime = 4) {
    return { schema_version: 1, activity, expression, intensity, attention_target: null,
      gaze, observed_at: now, expires_at: now + lifetime };
  }

  const api = { expressions, neutral, accept, presentation, fixture };
  if (typeof module === "object") module.exports = api;
  else root.MeccanoidEyes = api;
})(globalThis);
