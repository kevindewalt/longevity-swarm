'use strict'
const reducedMotion = matchMedia('(prefers-reduced-motion:reduce)')
;(()=>{
const root=document.getElementById('ls-yours'),canvas=root.querySelector('canvas'),ctx=canvas.getContext('2d')
let w,h,t=0,phase=0,last=0,visible=true
let seed=19
const random=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296)
const {sin,cos,PI,exp}=Math
const threads=Array.from({length:125},(_,i)=>({a:random()*6.28,b:random()*6.28,s:random(),o:random(),g:i%5,d:random()-.5}))
function paint(){
ctx.clearRect(0,0,w,h)
const narrow=w<=720,R=narrow?Math.min(w*.32,112):Math.min(w*.207,h*.435),X=narrow?w*.5:w*.765,Y=narrow?h-129:h*.5
ctx.save();ctx.translate(X,Y);ctx.globalCompositeOperation='lighter'
function point(l,u){
 let a=u*PI*2,v=l.g*1.2566+.26*sin(t*.29+l.g)+.36*sin(2*a+l.b*.17)+l.d*.38
 let q=.95+l.d*.13+.12*cos(3*a+l.g+t*.25)
 let x=cos(a)*q,y=sin(a)*cos(v)*q,z=sin(a)*sin(v)*q
 let b=t*.062+.58,x1=x*cos(b)-z*sin(b),z1=x*sin(b)+z*cos(b)
 let k=.46+.13*cos(t*.16)
 return [(x1*cos(k)-y*sin(k))*R,(x1*sin(k)+y*cos(k))*R,z1]
}
for(let l of threads){
 let start=(l.o+t*(.021+.014*l.s))%1
 let col=l.g===1&&l.s>.74?'#ed33b5':l.g===2?'#3685ef':'#27cfff'
 ctx.strokeStyle=col;ctx.globalAlpha=(.040+l.s*.103)*(1-phase*.76);ctx.lineWidth=.55;ctx.beginPath()
 for(let i=0;i<=95;i++){let [x,y]=point(l,start+i*.007);ctx.lineTo(x,y)}ctx.stroke()
 ctx.fillStyle=col
 for(let i=0;i<68;i++){
 let [x,y,z]=point(l,start+i*.0142),s=(1-i/68),r=(.58+1.16*s*s)*(.85+.26*z)
 ctx.globalAlpha=(.25+s*.72)*(.64+.34*z)*(1-phase*.82)
 ctx.fillRect(x,y,r,r)
 }
}
function glow(x,y,r,c){let g=ctx.createRadialGradient(x,y,0,x,y,r);g.addColorStop(0,c);g.addColorStop(.14,c+'88');g.addColorStop(1,c+'00');ctx.fillStyle=g;ctx.fillRect(x-r,y-r,r*2,r*2)}
for(let l of threads.slice(0,27)){let [x,y,z]=point(l,l.o+t*.034);ctx.globalAlpha=(.5+z*.3)*(1-phase*.83);glow(x,y,6+l.s*8,l.g==1?'#ff35c3':'#3ddcff');ctx.fillStyle='#e9fcff';ctx.beginPath();ctx.arc(x,y,1.5,0,7);ctx.fill()}
ctx.restore()
}
function size(){w=root.clientWidth;h=root.clientHeight;let k=Math.min(2,devicePixelRatio||1);canvas.width=w*k;canvas.height=h*k;ctx.setTransform(k,0,0,k,0,0);paint()}
new ResizeObserver(size).observe(root)
new IntersectionObserver(entries=>{visible=entries[0].isIntersecting}).observe(root)
function frame(now){if(!root.isConnected)return
if(!document.body.classList.contains("film-playing")&&visible&&!reducedMotion.matches&&now-last>=32){let dt=Math.min((now-last)/1000,.06);t+=dt;last=now;paint()}requestAnimationFrame(frame)}
size();requestAnimationFrame(frame)

})()

;

(()=>{
const page=document.getElementById('swarm-flow'),el=page.querySelector('#ls-end')
const {sin,cos,PI}=Math,tau=2*PI
let seed=128,time=0,last=0
const rand=()=>((seed=seed*16807%2147483647)/2147483647)
const points=Array.from({length:1350},(_,i)=>[i,rand(),rand(),rand(),rand()])
const art=[...el.querySelectorAll('canvas')].map((canvas,k)=>{
 const ctx=canvas.getContext('2d')
 let w,h,visible=false
 function light(x,y,r,col){let glow=ctx.createRadialGradient(x,y,0,x,y,r);glow.addColorStop(0,col);glow.addColorStop(.25,col+'55');glow.addColorStop(1,col+'00');ctx.fillStyle=glow;ctx.fillRect(x-r,y-r,r*2,r*2)}
 function draw(){
 const t=time
 ctx.clearRect(-w/2,-h/2,w,h)
 ctx.globalCompositeOperation='lighter'
 for(const [i,a,b,c,d] of points){
 let x,y,z,col='#3ad9ff',size=.45+d*.92
 if(k===0){
 let j=i%5,u=j*2.4+t*.07,r=12+Math.sqrt(j)*29,angle=a*tau+t*(.27+b*.3),radius=Math.sqrt(c)*(13+(j%3)*5+3*sin(t+j))
 x=1.46*r*cos(u)+radius*cos(angle);y=.54*r*sin(u)+radius*.71*sin(angle);z=sin(angle);if(j===3)col='#957bff'
 }else if(k===1){
 let j=i%2,u=(a+t*.049)%1,v=u*tau+1.1*t+b*.8
 x=(u-.5)*230;y=(j?1:-1)*(25*sin(v*.96)+11*sin(u*13-t*.36))+9*(c-.5)+7*cos(v+b*3);z=sin(v+b);if(j)col='#ff37bf'
 }else if(k===2){
 let j=i%5,u=tau*a+t*(.23+j*.048),r=39+j*9+3*c
 x=r*cos(u);y=15*(2-j)+r*.26*sin(u)+2*sin(t+j)+3*(b-.5);z=sin(u);col=['#2764fd','#2689ff','#30adff','#38dcff','#86faff'][j]
 }else{
 let u=(a+.078*t)%1,r=4+u*u*62,theta=u*5.2+i%9*tau/9+t*.55+.13*b
 x=r*cos(theta)*(1+.14*sin(t*.68))+(c-.5)*u*11;y=r*sin(theta)*.87+6*(b-.5);z=sin(theta);if(i%9===1)col='#dc36cf'
 }
 ctx.globalAlpha=.38+.22*z+.3*c;ctx.fillStyle=col;ctx.fillRect(x,y,size,size)
 if(i%89===0){ctx.globalAlpha=.77;light(x,y,8,col);ctx.fillStyle='#e0ffff';ctx.fillRect(x-1,y-1,2.2,2.2)}
 }
 }
 function resize(){if(!canvas.clientWidth)return
 let s=Math.min(canvas.clientHeight/133,canvas.clientWidth/255),d=Math.min(2,devicePixelRatio||1)
 w=canvas.clientWidth/s;h=canvas.clientHeight/s;canvas.width=Math.round(w*d*s);canvas.height=Math.round(h*d*s);ctx.setTransform(s*d,0,0,s*d,canvas.width/2,canvas.height/2);draw()}
 new ResizeObserver(resize).observe(canvas);new IntersectionObserver(([e])=>visible=e.isIntersecting).observe(canvas);resize()
 return ()=>{if(visible&&w)draw()}
})
function frame(now){if(!page.isConnected)return
 if(now-last>33){if(!reducedMotion.matches&&!document.body.classList.contains("film-playing")){time+=.64*Math.min((now-last)/1000,.06);for(let draw of art)draw()}last=now}requestAnimationFrame(frame)}
requestAnimationFrame(frame)
})()
