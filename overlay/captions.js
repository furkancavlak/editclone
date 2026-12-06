"use strict";

(function () {
  const FONT_STACK = '"Segoe UI", "Arial", sans-serif';
  const SAFE_X_MIN = 0.06;
  const SAFE_X_MAX = 0.94;
  const SAFE_Y_MIN = 0.10;
  const SAFE_Y_MAX = 0.80;
  const BASE_FONT_SIZE = 82;
  const MIN_FONT_SCALE = 0.70;
  // Stroke and shadow are paint outside measureText's glyph box. Keep a full
  // 64 px inside the contract safe edge so those pixels remain inside too.
  const SAFE_INSET_PX = 64;

  function displayText(text, letterCase) {
    return letterCase === "upper" ? String(text).toLocaleUpperCase("tr") : String(text);
  }

  function setFont(ctx, size) {
    ctx.font = `900 ${size}px ${FONT_STACK}`;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
  }

  function lineWidth(ctx, words, size) {
    setFont(ctx, size);
    const space = ctx.measureText(" ").width;
    return words.reduce((sum, word, index) => {
      return sum + ctx.measureText(word.display).width + (index ? space : 0);
    }, 0);
  }

  function balancedLines(ctx, words, size, maxWidth) {
    if (lineWidth(ctx, words, size) <= maxWidth || words.length === 1) {
      return [words];
    }
    let best = null;
    for (let split = 1; split < words.length; split += 1) {
      const left = words.slice(0, split);
      const right = words.slice(split);
      const leftWidth = lineWidth(ctx, left, size);
      const rightWidth = lineWidth(ctx, right, size);
      const score = Math.max(leftWidth, rightWidth) + Math.abs(leftWidth - rightWidth) * 0.25;
      if (best === null || score < best.score) {
        best = { score, lines: [left, right] };
      }
    }
    return best.lines;
  }

  function fitLines(ctx, words, preferredSize, maxWidth) {
    let size = preferredSize;
    let lines = balancedLines(ctx, words, size, maxWidth);
    let widest = Math.max(...lines.map((line) => lineWidth(ctx, line, size)));
    if (widest > maxWidth) {
      size = Math.max(preferredSize * MIN_FONT_SCALE, preferredSize * maxWidth / widest);
      lines = balancedLines(ctx, words, size, maxWidth);
      widest = Math.max(...lines.map((line) => lineWidth(ctx, line, size)));
    }
    if (widest > maxWidth) {
      size *= maxWidth / widest;
      lines = balancedLines(ctx, words, size, maxWidth);
    }
    return { size, lines };
  }

  function layoutGroup(ctx, group, frame, width, height) {
    const style = group.style || {};
    const letterCase = style.case === "mixed" ? "mixed" : "upper";
    const words = group.words.map((word, index) => ({
      index,
      source: word,
      display: displayText(word.text, letterCase),
    }));
    const safeLeft = width * SAFE_X_MIN;
    const safeRight = width * SAFE_X_MAX;
    const safeTop = height * SAFE_Y_MIN;
    const safeBottom = height * SAFE_Y_MAX;
    const maxWidth = safeRight - safeLeft - SAFE_INSET_PX * 2;
    const preferredSize = Number(style.font_size_px) > 0 ? Number(style.font_size_px) : BASE_FONT_SIZE;
    const fitted = fitLines(ctx, words, preferredSize, maxWidth);
    const lineHeight = fitted.size * 1.18;
    const blockHeight = fitted.lines.length * lineHeight;
    const requestedCenter = height * (Number.isFinite(Number(style.y_norm)) ? Number(style.y_norm) : 0.72);
    const centerY = Math.max(
      safeTop + SAFE_INSET_PX + blockHeight / 2,
      Math.min(safeBottom - SAFE_INSET_PX - blockHeight / 2, requestedCenter),
    );
    const entryFrame = Math.max(0, frame - group.out_start_f);
    const popScale = entryFrame >= 3 ? 1 : 0.92 + (0.08 * entryFrame / 3);
    const boxes = [];
    const lineData = [];
    const top = centerY - blockHeight / 2;
    setFont(ctx, fitted.size);
    const space = ctx.measureText(" ").width;

    fitted.lines.forEach((line, lineIndex) => {
      const measured = lineWidth(ctx, line, fitted.size);
      let x = width / 2 - measured / 2;
      const baseline = top + lineIndex * lineHeight + fitted.size;
      const lineWords = [];
      line.forEach((word, wordIndex) => {
        if (wordIndex) x += space;
        const measuredWord = ctx.measureText(word.display);
        const box = {
          index: word.index,
          text: word.source.text,
          displayed_text: word.display,
          x,
          y: baseline - measuredWord.actualBoundingBoxAscent,
          w: measuredWord.width,
          h: measuredWord.actualBoundingBoxAscent + measuredWord.actualBoundingBoxDescent,
          baseline,
          active: frame >= word.source.out_start_f && frame < word.source.out_end_f,
        };
        boxes.push(box);
        lineWords.push(box);
        x += measuredWord.width;
      });
      lineData.push({ baseline, words: lineWords });
    });

    const scaleBox = (box) => ({
      ...box,
      x: width / 2 + (box.x - width / 2) * popScale,
      y: centerY + (box.y - centerY) * popScale,
      w: box.w * popScale,
      h: box.h * popScale,
      baseline: centerY + (box.baseline - centerY) * popScale,
    });
    const scaledBoxes = boxes.map(scaleBox);
    const byIndex = new Map(scaledBoxes.map((box) => [box.index, box]));
    return {
      displayed_text: words.map((word) => word.display).join(" "),
      font_size_px: fitted.size,
      scale: popScale,
      center_y: centerY,
      lines: lineData.map((line) => ({ words: line.words.map((word) => byIndex.get(word.index)) })),
      words: scaledBoxes,
      safe_area: { x0: safeLeft, x1: safeRight, y0: safeTop, y1: safeBottom },
    };
  }

  function groupAtFrame(timeline, frame) {
    return (timeline.captions || []).find((group) => frame >= group.out_start_f && frame < group.out_end_f) || null;
  }

  function debugAtFrame(timeline, frame, ctx, width, height) {
    const group = groupAtFrame(timeline, frame);
    if (!group) return { frame, group: null };
    return { frame, group: layoutGroup(ctx, group, frame, width, height) };
  }

  function drawAtFrame(timeline, frame, ctx, width, height) {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const group = groupAtFrame(timeline, frame);
    if (!group) return { frame, group: null };
    const layout = layoutGroup(ctx, group, frame, width, height);
    const style = group.style || {};
    const activeColor = style.active_color || "#FFE14A";
    const activeWord = Boolean(style.active_word);
    setFont(ctx, layout.font_size_px);
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.strokeStyle = "rgba(8, 8, 12, 0.96)";
    ctx.lineWidth = Math.max(8, layout.font_size_px * 0.13);
    ctx.shadowColor = "rgba(0, 0, 0, 0.82)";
    ctx.shadowBlur = Math.max(8, layout.font_size_px * 0.18);
    ctx.shadowOffsetY = Math.max(3, layout.font_size_px * 0.055);

    layout.lines.forEach((line) => {
      line.words.forEach((word) => {
        ctx.strokeText(word.displayed_text, word.x, word.baseline);
      });
    });
    ctx.shadowColor = "transparent";
    layout.lines.forEach((line) => {
      line.words.forEach((word) => {
        ctx.fillStyle = activeWord && word.active ? activeColor : "#FFFFFF";
        ctx.fillText(word.displayed_text, word.x, word.baseline);
      });
    });
    return { frame, group: layout };
  }

  window.EditCloneCaptions = { drawAtFrame, debugAtFrame, displayText };
})();
