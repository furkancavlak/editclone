(() => {
  "use strict";
  const p=window.EDITCLONE_PARAMS,c=document.getElementById("c"),g=c.getContext("2d");
  const clamp=x=>Math.max(0,Math.min(1,x));
  function line(x1,y1,x2,y2,color,glow,width){g.save();g.strokeStyle=color;g.lineWidth=width;g.lineCap="round";g.shadowColor=color;g.shadowBlur=glow;g.beginPath();g.moveTo(x1,y1);g.lineTo(x2,y2);g.stroke();g.restore();}
  function draw(time){const u=clamp(time*p.fps/Math.max(1,p.duration_f-1));g.clearRect(0,0,c.width,c.height);const top=c.height*.105,bottom=c.height*.49,left=c.width*.22,right=c.width*.78;
    g.fillStyle="rgba(8,10,13,.98)";g.fillRect(0,0,c.width,c.height*.54);g.fillStyle="rgba(255,255,255,.045)";for(let y=top*.35;y<bottom*1.08;y+=c.width*.028)for(let x=c.width*.06;x<c.width*.95;x+=c.width*.028){g.beginPath();g.arc(x,y,1.4,0,Math.PI*2);g.fill();}
    g.fillStyle="#fff";g.font=`800 ${Math.round(c.width*.067)}px Arial,sans-serif`;g.textAlign="center";g.fillText(p.title,c.width*.5,c.height*.075);
    line(left,top,left,bottom,p.color,c.width*.035,c.width*.022);line(right,top,right,bottom,p.color,c.width*.035,c.width*.022);
    const n=p.steps.length,active=p.active>=0?p.active:Math.min(n-1,Math.floor(u*n));
    for(let i=0;i<n;i++){const y=bottom-(bottom-top)*(i+.5)/n,lit=i<=active,color=lit?p.color:"#591725";line(left,y,right,y,color,lit?c.width*.03:c.width*.008,c.width*.018);g.fillStyle=lit?"#fff":"#a28b90";g.font=`700 ${Math.round(c.width*.029)}px Arial`;g.fillText(p.steps[i],c.width*.5,y+c.height*.006);}
  }
  window.addEventListener("hf-seek",e=>draw(e.detail.time));draw(0);
})();
