"use strict";

(function () {
  const timeline = window.EDITMETRY_TIMELINE;
  const canvas = document.getElementById("captions");
  const ctx = canvas.getContext("2d", { alpha: true });
  const fps = Number(timeline.output.fps || 30);
  const width = Number(timeline.output.width || canvas.width);
  const height = Number(timeline.output.height || canvas.height);
  canvas.width = width;
  canvas.height = height;

  function frameForTime(time) {
    return Math.floor(Number(time) * fps + 0.001);
  }

  function renderAt(time) {
    const frame = frameForTime(time);
    const debug = window.EditmetryCaptions.drawAtFrame(timeline, frame, ctx, width, height);
    window.__EDITMETRY_LAST_DEBUG__ = debug;
    return debug;
  }

  window.__editmetryDebugAt = function (frame) {
    return window.EditmetryCaptions.debugAtFrame(timeline, Number(frame), ctx, width, height);
  };

  if (new URLSearchParams(window.location.search).has("debug")) {
    document.getElementById("debug-json").textContent = JSON.stringify({
      groups: (timeline.captions || []).map((group) => {
        const frame = group.out_start_f + Math.floor((group.out_end_f - group.out_start_f) / 2);
        return window.__editmetryDebugAt(frame);
      }),
    });
  }

  window.addEventListener("hf-seek", (event) => {
    renderAt(event.detail.time);
  });
  renderAt(0);
})();
