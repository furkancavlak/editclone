(() => {
  "use strict";
  const p=window.EDITCLONE_PARAMS,c=document.getElementById("c"),g=c.getContext("2d");
  const clamp=x=>Math.max(0,Math.min(1,x)), ease=x=>{x=clamp(x);return x*x*(3-2*x)};
  function phone(){const w=c.width*.48,h=c.height*.57,x=-w/2,y=-h/2;g.fillStyle="#141414";g.beginPath();g.roundRect(x,y,w,h,w*.09);g.fill();g.fillStyle="#f7f7f4";g.beginPath();g.roundRect(x+w*.035,y+h*.025,w*.93,h*.95,w*.065);g.fill();g.fillStyle="#111";g.font=`800 ${Math.round(w*.08)}px Arial`;g.textAlign="center";g.fillText(p.title,0,y+h*.12);for(let i=0;i<5;i++){g.fillStyle=i===3?p.accent:"#d9d9d5";g.beginPath();g.roundRect(x+w*.12,y+h*(.22+i*.13),w*.76,h*.075,w*.025);g.fill();}}
  function draw(time){const u=ease(time*p.fps/Math.max(1,p.duration_f-1)),s=1+(p.scale_to-1)*u;g.clearRect(0,0,c.width,c.height);g.save();g.translate(c.width*.5,c.height*.34);const tx=(p.target[0]+p.target[2]/2-.5)*c.width*.48,ty=(p.target[1]+p.target[3]/2-.5)*c.height*.57;g.scale(s,s);g.translate(-tx*u,-ty*u);phone();g.restore();}
  window.addEventListener("hf-seek",e=>draw(e.detail.time));draw(0);
})();
