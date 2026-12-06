(() => {
  "use strict";

  const { expressions, neutral, accept, presentation, fixture } = window.MeccanoidEyes;
  const get = (id) => document.getElementById(id);
  const canvas = get("eyes");
  const ctx = canvas.getContext("2d");
  const display = canvas.parentElement;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const model = { expression: "neutral", activity: "idle", intensity: 0.65, x: 0.5, y: 0.5 };
  const demo = [
    ["neutral", "idle", 0.2, 0.5, 0.5], ["curious", "attending", 0.85, 0.78, 0.42],
    ["happy", "speaking", 0.9, 0.54, 0.48], ["surprised", "listening", 0.9, 0.27, 0.36],
    ["frustrated", "recovering", 0.8, 0.62, 0.61], ["sleepy", "idle", 0.85, 0.5, 0.61],
  ];
  let sample, paused = false, demoAt = 0, demoIndex = 0, lastFixture = 0;
  let blinkAt = -1000, nextBlink = performance.now() + 3100;
  let gazeX = 0.5, gazeY = 0.5, statusKey = "";
  let width = 0, height = 0;

  function fresh(now = performance.now()) {
    const wall = Date.now() / 1000;
    sample = accept(fixture(model.expression, model.activity, model.intensity,
      { x: model.x, y: model.y }, wall), wall, now);
    paused = false;
    lastFixture = now;
  }

  function label(word) { return word[0].toUpperCase() + word.slice(1); }

  function controls() {
    for (const button of get("expressions").children) {
      button.setAttribute("aria-pressed", String(button.dataset.expression === model.expression));
    }
    get("activity").value = model.activity;
    get("intensity").value = model.intensity;
    get("intensity-value").value = model.intensity.toFixed(2);
    get("gaze-x").value = model.x;
    get("gaze-y").value = model.y;
    get("x-value").value = model.x.toFixed(2);
    get("y-value").value = model.y.toFixed(2);
  }

  function stopDemo() {
    demoAt = 0;
    get("demo").setAttribute("aria-pressed", "false");
    get("demo").textContent = "Play demo";
  }

  function choose(fields) {
    stopDemo();
    Object.assign(model, fields);
    fresh();
    controls();
  }

  const group = get("expressions");
  for (const expression of Object.keys(expressions)) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.expression = expression;
    button.textContent = label(expression);
    button.addEventListener("click", () => choose({ expression }));
    group.append(button);
  }
  get("activity").addEventListener("change", (event) => choose({ activity: event.target.value }));
  get("intensity").addEventListener("input", (event) => choose({ intensity: Number(event.target.value) }));
  for (const axis of ["x", "y"]) {
    get("gaze-" + axis).addEventListener("input", (event) => choose({ [axis]: Number(event.target.value) }));
  }
  const clamp = (value) => Math.min(1, Math.max(0, value));
  display.addEventListener("pointermove", (event) => {
    if (paused || demoAt || event.pointerType !== "mouse") return;
    const box = display.getBoundingClientRect();
    choose({ x: clamp((event.clientX - box.left) / box.width),
      y: clamp((event.clientY - box.top) / box.height) });
  });

  function blink(now) {
    blinkAt = now;
    nextBlink = now + 3000 + Math.random() * 2100;
  }
  get("blink-now").addEventListener("click", () => blink(performance.now()));
  get("auto-blink").checked = !reduceMotion;
  get("expire").addEventListener("click", () => {
    stopDemo();
    if (paused) fresh();
    else {
      paused = true;
      sample = null;
    }
  });
  get("reset").addEventListener("click", () => choose({
    expression: "neutral", activity: "idle", intensity: 0.65, x: 0.5, y: 0.5,
  }));
  get("demo").addEventListener("click", () => {
    if (demoAt) return stopDemo();
    demoIndex = 0;
    demoAt = performance.now() || 1;
    get("demo").setAttribute("aria-pressed", "true");
    get("demo").textContent = "Pause demo";
  });

  function size() {
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    canvas.width = Math.max(1, Math.round(width * ratio));
    canvas.height = Math.max(1, Math.round(height * ratio));
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }
  new ResizeObserver(size).observe(canvas);
  size();

  function rounded(x, y, w, h, radius) {
    const r = Math.max(0, Math.min(radius, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function eye(cx, cy, scale, mirror, current, blinkAmount) {
    const style = expressions[current.expression];
    const mix = current.intensity;
    const open = (0.86 + (style.opening - 0.86) * mix)
      * (current.expression === "curious" && mirror === 1 ? 1 - 0.14 * mix : 1);
    const w = 0.93 * scale;
    const h = Math.max(scale * 0.035, scale * open * (1 - blinkAmount));
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate(mirror * style.tilt * mix);
    ctx.fillStyle = style.color;
    ctx.shadowColor = style.color;
    ctx.shadowBlur = scale * 0.19;
    rounded(-w / 2, -h / 2, w, h, scale * 0.27);
    ctx.fill();
    ctx.shadowBlur = 0;
    if (h > scale * 0.12) {
      ctx.save();
      ctx.clip();
      const pupilX = (gazeX - 0.5) * scale * 0.46;
      const pupilY = (gazeY - 0.5) * scale * 0.53;
      const pupil = scale * (0.18 + 0.04 * (style.pupil - 1) * mix);
      ctx.fillStyle = "#123732";
      rounded(pupilX - pupil, pupilY - pupil * 1.16, pupil * 2, pupil * 2.32, scale * 0.11);
      ctx.fill();
      ctx.fillStyle = "#e6fff1";
      ctx.globalAlpha = 0.9;
      ctx.beginPath();
      ctx.arc(pupilX - pupil * 0.28, pupilY - pupil * 0.43, scale * 0.044, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    const browY = -scale * (0.66 + style.brow * mix);
    ctx.globalAlpha = 0.45;
    rounded(-w * 0.32, browY, w * 0.64, scale * 0.045, scale * 0.023);
    ctx.fill();
    ctx.restore();
  }

  function frame(now) {
    if (demoAt && now >= demoAt) {
      const [expression, activity, intensity, x, y] = demo[demoIndex];
      Object.assign(model, { expression, activity, intensity, x, y });
      demoIndex = (demoIndex + 1) % demo.length;
      demoAt = now + 2800;
      fresh(now);
      controls();
    } else if (!paused && now - lastFixture > 1000) {
      fresh(now);
    }
    const current = presentation(sample, now);
    const stale = current === neutral;
    const nextKey = [current.activity, current.expression, stale].join("|");
    if (statusKey !== nextKey) {
      statusKey = nextKey;
      get("expression-state").textContent = label(current.expression);
      get("sample-state").textContent = stale ? "Fixture expired · neutral fallback" : "Fixture sample is fresh";
      get("state-dot").toggleAttribute("data-stale", stale);
      get("activity-tag").textContent = current.activity.toUpperCase();
      get("expire").textContent = stale ? "Resume fixtures" : "Expire fixture";
    }
    if (get("auto-blink").checked && now > nextBlink && !stale) blink(now);
    const phase = (now - blinkAt) / 165;
    const blinkAmount = phase >= 0 && phase <= 1 ? Math.sin(Math.PI * phase) ** 0.7 : 0;
    const ease = reduceMotion ? 1 : 0.17;
    gazeX += (current.x - gazeX) * ease;
    gazeY += (current.y - gazeY) * ease;
    ctx.clearRect(0, 0, width, height);
    const scale = Math.min(width * 0.25, height * 0.44);
    eye(width * 0.5 - scale * 0.65, height * 0.51, scale, -1, current, blinkAmount);
    eye(width * 0.5 + scale * 0.65, height * 0.51, scale, 1, current, blinkAmount);
    requestAnimationFrame(frame);
  }

  controls();
  fresh();
  requestAnimationFrame(frame);
})();
