// Individual agency and radical simplicity. Exercise the shipped player with a fake clock.
const {test} = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const script = require('node:fs').readFileSync(__dirname+'/../www/film.js','utf8')
const flush = () => new Promise(resolve=>setImmediate(resolve))
function player(search='',offline=false) {
  const last = {}, label = {}, access = {}, pause = {}, draws = [], requests = []
  const button = {classList:{toggle(){}},querySelector:()=>label,setAttribute(){},focus(){}}
  const film = {
    querySelector:()=>last, getBoundingClientRect:()=>({top:0,bottom:120}),
    pause(){this.paused=true}, load(){}, play(){return Promise.resolve()}
  }
  const canvas = {hidden:true,getContext:()=>({drawImage:(...args)=>draws.push(args)})}
  const nodes = {film,'play-film':button,'pause-film':pause,'film-frames':canvas,'playback-error':{}}
  const body = {classList:new Set()}
  body.classList.remove=body.classList.delete
  body.classList.contains=body.classList.has
  let intersect, timer, draw, current, source
  class AudioContext {
    constructor(){ current=this;this.currentTime=0 }
    resume(){this.paused=false}
    suspend(){this.paused=true}
    close(){this.closed=true}
    decodeAudioData(){return {}}
    createBufferSource(){source={connect(){},start(){}};return source}
  }
  vm.runInNewContext(script, {
    document:{body,getElementById:key=>nodes[key],querySelector:()=>access,addEventListener(){}},
    window:{innerHeight:640}, navigator:{audioSession:{}}, location:{search},URLSearchParams, AbortSignal,
    setTimeout:fn=>{timer=fn},clearTimeout:()=>{timer=null},
    requestAnimationFrame:fn=>{draw=fn},cancelAnimationFrame:()=>{},
    IntersectionObserver:class {constructor(fn){intersect=fn} observe(){}},
    AudioContext,createImageBitmap:async file=>({file,close(){}}),
    fetch:async path=>{requests.push(path);return {ok:!offline,arrayBuffer:()=>new ArrayBuffer(0),blob:()=>path}}
  })
  return {film,button,label,last,body,access,pause,draws,requests,canvas,
    hide:()=>intersect([{isIntersecting:false}]),timeout:()=>timer(),context:()=>current,
    tick:time=>{current.currentTime=time;return draw()},end:()=>source.onended()}
}
test('ordinary inline playback loads no backup files and preserves the replay CTA',()=>{
  const p=player()
  p.button.onclick()
  p.hide()
  assert.notEqual(p.film.paused,true)
  p.film.onplaying()
  assert.equal(p.film.controls,true)
  assert.equal(p.button.hidden,true)
  p.hide()
  assert.equal(p.film.paused,true)
  p.film.onended()
  assert.equal(p.label.textContent,'Replay')
  assert.equal(p.access.hidden,false)
  assert.equal(p.requests.length,0)
})
for(const event of ['error4','lastSource','rejected','timeout']){
  test(event+' leaves the visitor an independent way to play',async()=>{
    const p=player()
    if(event==='rejected') p.film.play=()=>Promise.reject(Error('unsupported'))
    p.button.onclick()
    if(event==='error4'){ p.film.error={code:4};p.film.onerror() }
    if(event==='lastSource') p.last.onerror()
    if(event==='timeout') p.timeout()
    await flush()
    assert.equal(p.label.textContent,'Play without streaming')
    assert.equal(p.button.disabled,false)
    assert.equal(p.requests.length,0)
    p.film.play=()=>assert.fail('must not use video again')
    p.button.onclick()
    await flush()
    assert.equal(p.requests.length,21)
    assert.equal(p.requests.some(path=>/mp4|m3u8/.test(path)),false)
    assert.equal(p.canvas.hidden,false)
    assert.equal(p.pause.hidden,false)
    p.end()
  })
}
test('frames follow the soundtrack through pause, resume, final second and cleanup',async()=>{
  const p=player('?film=frames')
  p.button.onclick()
  await flush()
  assert.equal(p.draws[0][0].file,'/candles/frames/00.webp')
  p.pause.onclick()
  assert.equal(p.label.textContent,'Resume')
  assert.equal(p.context().paused,true)
  p.button.onclick()
  await flush()
  assert.equal(p.context().paused,false)
  await p.tick(19.6)
  assert.equal(p.draws.at(-1)[0].file,'/candles/frames/19.webp')
  p.end()
  assert.equal(p.context().closed,true)
  assert.equal(p.label.textContent,'Replay')
  assert.equal(p.access.hidden,false)
})
test('offline backup restores a usable button',async()=>{
  const p=player('?film=frames',true)
  p.button.onclick()
  await flush()
  assert.equal(p.context().closed,true)
  assert.equal(p.button.disabled,false)
  assert.equal(p.label.textContent,'Try again')
})
