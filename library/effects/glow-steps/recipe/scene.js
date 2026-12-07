(() => {
  "use strict";
  // Deterministic: every frame is drawn from the hf-seek time alone (no timers, no randomness).
  const p = window.EDITCLONE_PARAMS, c = document.getElementById("c"), g = c.getContext("2d");
  const W = c.width, H = c.height, clamp = x => Math.max(0, Math.min(1, x));
  const box = p.box || [0.22, 0.10, 0.78, 0.45];            // ladder [x0, y0, x1, y1], normalised
  const FONT = "Inter, 'Helvetica Neue', Arial, sans-serif";
  const n = p.steps.length, ramp = Math.max(1, p.light_frames || 5);

  // Frame (relative to the placement) at which step i lights: spoken-word times when given, else even spacing.
  function lightFrame(i) {
    if (Array.isArray(p.step_s) && p.step_s[i] != null) return Math.round(p.step_s[i] * p.fps) - p.start_f;
    if (p.active >= 0) return i <= p.active ? -ramp : Infinity;
    return Math.floor(i * (p.duration_f - 1) / n);
  }
  function rgba(hex, a) {
    const v = parseInt(hex.slice(1), 16);
    return `rgba(${(v >> 16) & 255},${(v >> 8) & 255},${v & 255},${a})`;
  }
  function bar(x, y, w, h, level) {   // level 0 = dark, 1 = fully lit; glow and core brightness follow it
    const r = Math.min(w, h) / 2;
    g.save();
    g.shadowColor = rgba(p.color, 0.9 * level);
    g.shadowBlur = W * (0.006 + 0.03 * level);
    g.fillStyle = rgba(p.color, 0.28 + 0.72 * level);
    g.beginPath(); g.roundRect(x, y, w, h, r); g.fill();
    g.shadowBlur = 0;
    const grad = g.createLinearGradient(0, y, 0, y + h);   // highlight band on the upper half
    grad.addColorStop(0, `rgba(255,255,255,${0.05 + 0.30 * level})`);
    grad.addColorStop(0.45, "rgba(255,255,255,0)");
    g.fillStyle = grad;
    g.beginPath(); g.roundRect(x, y, w, h, r); g.fill();
    g.restore();
  }
  function draw(time) {
    const rel = Math.round(time * p.fps);
    g.clearRect(0, 0, W, H);
    const top = H * box[1], bottom = H * box[3], left = W * box[0], right = W * box[2];
    // Dot field behind the graphic only (stops above the speaker area).
    g.fillStyle = "rgba(255,255,255,0.06)";
    const step = W * 0.026;
    for (let y = H * 0.02; y < bottom + H * 0.03; y += step)
      for (let x = step / 2; x < W; x += step) { g.beginPath(); g.arc(x, y, W * 0.0014, 0, Math.PI * 2); g.fill(); }
    // Title: plain word + italic emphasised word.
    g.textAlign = "left"; g.textBaseline = "alphabetic";
    const size = Math.round(W * 0.062), plain = p.title + " ", em = p.title_em || "";
    g.font = `800 ${size}px ${FONT}`; const w1 = g.measureText(plain).width;
    g.font = `italic 500 ${size}px Georgia, 'Times New Roman', serif`; const w2 = g.measureText(em).width;
    let tx = (W - w1 - w2) / 2; const ty = top - H * 0.03;
    g.fillStyle = "#ffffff"; g.font = `800 ${size}px ${FONT}`; g.fillText(plain, tx, ty);
    g.font = `italic 500 ${size}px Georgia, 'Times New Roman', serif`; g.fillText(em, tx + w1, ty);
    // Rails.
    const rail = W * 0.036;
    bar(left - rail, top, rail, bottom - top, 0.85);
    bar(right, top, rail, bottom - top, 0.85);
    // Rungs: bottom is step 0.
    const rungH = Math.max(W * 0.058, (bottom - top) / n * 0.36);
    let current = -1;
    for (let i = 0; i < n; i++) {
      const lit = clamp((rel - lightFrame(i)) / ramp);
      if (lit > 0) current = i;
      const y = bottom - (bottom - top) * (i + 0.5) / n - rungH / 2;
      bar(left, y, right - left, rungH, lit);
      g.textAlign = "center"; g.textBaseline = "middle";
      g.font = `700 ${Math.round(rungH * 0.6)}px ${FONT}`;
      g.fillStyle = `rgba(255,255,255,${0.45 + 0.55 * lit})`;
      g.fillText(p.steps[i], W / 2, y + rungH * 0.54);
    }
    // The step being said, large, under the ladder.
    if (current >= 0 && p.show_current !== false) {
      const pop = clamp((rel - lightFrame(current)) / ramp);
      g.save(); g.globalAlpha = pop; g.textAlign = "center"; g.textBaseline = "alphabetic";
      g.font = `800 ${Math.round(W * 0.07)}px ${FONT}`; g.fillStyle = "#ffffff";
      g.shadowColor = "rgba(0,0,0,0.6)"; g.shadowBlur = W * 0.01;
      g.fillText(p.steps[current].toLocaleLowerCase(p.locale || "en"), W / 2, H * (p.label_y || (box[3] + 0.07)));
      g.restore();
    }
  }
  window.addEventListener("hf-seek", e => draw(e.detail.time)); draw(0);
})();
