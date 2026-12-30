// Native playback first. Keep the non-video player independent of the signup form.
(() => {
  const get = id => document.getElementById(id)
  const film = get('film')
  const play = get('play-film')
  const pause = get('pause-film')
  const canvas = get('film-frames')
  const access = document.querySelector('.film-access')
  const label = play.querySelector('.duration')
  const status = get('playback-error')
  let alternate = new URLSearchParams(location.search).get('film') === 'frames'
  let attempt = 0
  let timeout
  let audio
  let animation
  let sheets = new Map()
  function mediaSession(type) {
    try { if (navigator.audioSession) navigator.audioSession.type = type } catch {}
  }

  function poster(text, action, message = '') {
    ++attempt
    clearTimeout(timeout)
    document.body.classList.remove('film-playing')
    film.controls = false
    pause.hidden = true
    play.hidden = false
    play.disabled = false
    play.classList.toggle('retry', alternate && canvas.hidden)
    label.textContent = text
    play.setAttribute('aria-label', action + ' film with sound, 20 seconds')
    status.textContent = message
    if (document.activeElement === film || document.activeElement === pause) play.focus({preventScroll:true})
  }

  function playing() {
    clearTimeout(timeout)
    play.hidden = access.hidden = true
    pause.hidden = !alternate
    document.body.classList.add('film-playing')
  }

  function finish() {
    cancelAnimationFrame(animation)
    mediaSession('auto')
    if (audio) {
      audio.close()
      audio = null
    }
    for (const sheet of sheets.values()) sheet.then(image => image.close(), () => {})
    sheets = new Map()
    canvas.hidden = true
  }

  function ended() {
    finish()
    if (!alternate) film.load()
    poster('Replay','Replay')
    access.hidden = false
  }

  function switchPlayer() {
    if (alternate || !film.controls) return
    alternate = true
    film.pause()
    poster('Play without streaming','Play','Video unavailable. Play the film using still frames and sound.')
  }

  // Each WebP contains one second of the approved film in 4 columns and 6 rows.
  // Hold compressed files and decode only the current and next sheets.
  async function download(path) {
    const response = await fetch('/candles/' + path, {signal:AbortSignal.timeout(30000)})
    if (!response.ok) throw Error('Film unavailable')
    return response
  }

  async function startFrames(id) {
    mediaSession('playback')
    if (audio) {
      await audio.resume()
      if (id === attempt) playing()
      return
    }
    const context = audio = new AudioContext()
    const sound = download('sound.wav').then(r => r.arrayBuffer()).then(b => context.decodeAudioData(b))
    const files = Array.from({length:20}, (_, i) =>
      download('frames/' + String(i).padStart(2,'0') + '.webp').then(r => r.blob()))
    const [,buffer,images] = await Promise.all([context.resume(),sound,Promise.all(files)])
    if (id !== attempt) return
    const ctx = canvas.getContext('2d')
    const sheet = i => {
      if (!sheets.has(i)) sheets.set(i,createImageBitmap(images[i]))
      return sheets.get(i)
    }
    await Promise.all([sheet(0),sheet(1)])
    if (id !== attempt) return
    const source = context.createBufferSource()
    source.buffer = buffer
    source.connect(context.destination)
    source.onended = () => { if (audio === context) ended() }
    const start = context.currentTime + .08
    let last = -1
    async function draw() {
      if (context !== audio) return
      const frame = Math.max(0,Math.min(479,Math.floor((context.currentTime-start)*24)))
      if (frame !== last) {
        const second = Math.floor(frame/24)
        const image = await sheet(second)
        if (context !== audio) return
        ctx.drawImage(image,frame%4*640,Math.floor(frame%24/4)*360,640,360,0,0,640,360)
        if (Math.floor(last/24) !== second) {
          for (const [index,old] of sheets) if (index < second) {
            old.then(bitmap => bitmap.close(), () => {})
            sheets.delete(index)
          }
          if (second < 19) sheet(second+1).catch(() => {})
        }
        last = frame
      }
      animation = requestAnimationFrame(() => draw().catch(() => frameError(context)))
    }
    await draw()
    if (context !== audio) return
    canvas.hidden = false
    playing()
    source.start(start)
  }

  function frameError(context) {
    if (audio !== context) return
    finish()
    poster('Try again','Retry','Could not load the film. Please try again.')
  }

  function pauseFrames() {
    if (!audio) return
    if (pause.hidden) {
      if (play.disabled) {
        finish()
        poster('Play film','Play')
      }
      return
    }
    audio.suspend()
    mediaSession('auto')
    poster('Resume','Resume')
  }

  play.onclick = () => {
    const bounds = film.getBoundingClientRect()
    if (bounds.top < 0 || bounds.bottom > window.innerHeight) {
      film.scrollIntoView({block:bounds.height > window.innerHeight * .55 ? 'start' : 'center', behavior:'instant'})
    }
    const current = ++attempt
    access.hidden = true
    status.textContent = ''
    play.disabled = true
    if (alternate) timeout = setTimeout(() => frameError(audio),35000)
    label.textContent = 'Loading…'
    if (alternate) {
      startFrames(current).catch(() => { if (attempt === current) frameError(audio) })
      return
    }
    film.controls = true
    timeout = setTimeout(() => {
      if (current === attempt && !(film.currentTime > 0)) switchPlayer()
    },12000)
    film.play().catch(reason => {
      if (current !== attempt) return
      if (reason.name === 'NotAllowedError') poster('Tap to play','Play')
      else switchPlayer()
    })
  }
  film.querySelector('source:last-of-type').onerror = switchPlayer
  film.onerror = switchPlayer
  film.onplaying = () => {
    if (alternate) { film.pause(); return }
    ++attempt
    playing()
  }
  film.onpause = () => document.body.classList.remove('film-playing')
  film.onended = () => { if (!alternate) ended() }
  pause.onclick = pauseFrames
  new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting) return
    if (alternate) pauseFrames()
    else if (document.body.classList.contains('film-playing')) film.pause()
  }).observe(film)
  document.addEventListener('visibilitychange', () => { if (document.hidden) pauseFrames() })
  poster('0:20','Play')
})()
