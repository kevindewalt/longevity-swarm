// A folded, rotating sheet of particles. The same points travel between
// petal-shaped folds and three drifting currents, independent of site data.
const canvas = document.querySelector('.art canvas')
const ctx = canvas.getContext('2d', {alpha:false})
const halo = canvas.cloneNode()
canvas.after(halo)
const glow = halo.getContext('2d')
const control = document.querySelector('#motion')
const motion = matchMedia('(prefers-reduced-motion: reduce)')
let manualPause = false
try { manualPause = sessionStorage.swarm === 'paused' } catch {}
let paused = motion.matches || manualPause
let visible = false, frame, last = 0, time = 0, count
const tau = Math.PI * 2
const {sin,cos,pow} = Math
const points = Array.from({length:44000}, (_, i) => {
  const u = Math.random(), v = Math.random()
  return {u,v,phase:Math.random()*tau, scatter:(Math.random()-.5)*pow(Math.random(),4),
    arm:i%6, size: .8 + pow(Math.random(),4)*1.34}
})
function paint() {
  const w = canvas.width, h = canvas.height, small = w/h > 1.9
  const scale = small ? Math.min(w*.46,h*.84) : Math.min(w*.54,h*.55)
  const t = time*tau/28
  const drift = pow((1-cos(t))/2,2)
  ctx.globalCompositeOperation='source-over'
  ctx.fillStyle='#000'
  ctx.fillRect(0,0,w,h)
  ctx.globalCompositeOperation='lighter'
  const ratio = w/canvas.clientWidth
  const turn = t*.47, ripple = t*2
  for(let i=0;i<count;i++){
    const {u,v,phase,scatter,arm,size}=points[i]
    const a = (u+time*.022)%1
    const b = Math.PI*v
    const fold = sin(a*Math.PI)
    const r = .085 + fold*(.8+.09*sin(arm*4+turn)-.19*v*v) + scatter*.23
    const angle = arm*tau/6 + turn + 1.65*r + .62*cos(a*Math.PI)*(1-.85*v*v)
      + .055*sin(arm+ripple+a*5) + scatter*.19
    const z = fold*(.24*sin(b+a*4+turn)+.08*cos(arm+ripple)) + scatter*.2
    const depth = 1/(1-.38*z)
    const x = r*cos(angle)*depth
    const y = (r*sin(angle)*.93 + z*.22)*depth
    const flow = a*5 + t*2 + arm%3*2
    const f = drift*(.9+.1*sin(phase+turn))
    const px = w*(small ? .52 : .585) + scale*(x+f*((a-.5)*2.65-x)+.006*sin(phase+t))
    const py = h*.48 + scale*(y+f*(.34*sin(flow)+.14*cos(b+flow)+scatter*.6-y)+.005*cos(phase+t))
    const opacity = Math.min(1,a*10,(1-a)*6)*(.64+.28*cos(b))*depth
    const s = ratio*size*depth
    ctx.globalAlpha=Math.min(1,opacity)
    ctx.fillStyle = i%4 ? '#065aff' : '#30caff'
    ctx.fillRect(px,py,s,s)
    if(size>1.75){
      ctx.globalAlpha=opacity*.09
      ctx.fillRect(px-s,py-s,s*3,s*3)
    }
  }
  ctx.globalAlpha=1
  glow.drawImage(canvas,0,0,halo.width,halo.height)
}
function tick(now){
  if(now-last>=30){
    if(last)time+=Math.min(.08,(now-last)/1000)
    last=now
    paint()
  }
  frame=requestAnimationFrame(tick)
}
function update(){
  cancelAnimationFrame(frame)
  last=0
  control.classList.toggle('still',paused)
  control.title=paused?'Play animation':'Pause animation'
  control.setAttribute('aria-label',control.title)
  if(visible && !document.hidden && !paused) frame=requestAnimationFrame(tick)
}
if(ctx && glow){
  new ResizeObserver(()=>{
    const dpr=Math.min(devicePixelRatio,1.75)
    canvas.width=Math.round(canvas.clientWidth*dpr)
    canvas.height=Math.round(canvas.clientHeight*dpr)
    halo.width=canvas.width/3
    halo.height=canvas.height/3
    count=canvas.clientWidth<480?12000:points.length
    paint()
  }).observe(canvas)
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;update()}).observe(canvas)
  control.hidden=false
  control.onclick=()=>{
    paused=!paused
    manualPause=paused
    try { sessionStorage.swarm=paused?'paused':'playing' } catch {}
    update()
  }
  motion.onchange=()=>{paused=motion.matches || manualPause;update()}
  document.addEventListener('visibilitychange',update)
  update()
}
