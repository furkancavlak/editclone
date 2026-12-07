(() => {
  "use strict";
  const p = window.EDITCLONE_PARAMS, c = document.getElementById("c"), g = c.getContext("2d");
  const clamp = x => Math.max(0, Math.min(1, x));
  const ease = x => 1 - Math.pow(1 - clamp(x), 3);
  function draw(time) {
    const u = ease(time * p.fps / Math.max(1, p.duration_f - 1));
    g.clearRect(0, 0, c.width, c.height);
    const cx = c.width * .5, cy = c.height * .31, cardW = c.width * .78, cardH = c.height * .35;
    g.save(); g.fillStyle = "rgba(255,255,255,.96)"; g.shadowColor = "rgba(0,0,0,.12)"; g.shadowBlur = c.width * .035;
    g.beginPath(); g.roundRect(cx-cardW/2, cy-cardH/2, cardW, cardH, c.width*.035); g.fill(); g.restore();
    const angle = (p.angle_from + (p.angle_to-p.angle_from)*u) * Math.PI / 180;
    const gw = cardW*.58, gh = cardH*.62;
    g.save(); g.translate(cx, cy); g.rotate(angle); g.strokeStyle = p.accent; g.lineWidth = Math.max(2,c.width*.003);
    for (let i=0;i<=p.columns;i++){const x=-gw/2+gw*i/p.columns;g.beginPath();g.moveTo(x,-gh/2);g.lineTo(x,gh/2);g.stroke();}
    for (let i=0;i<=p.rows;i++){const y=-gh/2+gh*i/p.rows;g.beginPath();g.moveTo(-gw/2,y);g.lineTo(gw/2,y);g.stroke();}
    g.fillStyle=p.accent; g.font=`700 ${Math.round(c.width*.035)}px Arial,sans-serif`; g.textAlign="center"; g.fillText(p.column_label,0,-gh/2-c.height*.018);
    g.save(); g.translate(-gw/2-c.width*.045,0); g.rotate(-Math.PI/2); g.fillText(p.row_label,0,0); g.restore(); g.restore();
  }
  window.addEventListener("hf-seek", e => draw(e.detail.time)); draw(0);
})();
