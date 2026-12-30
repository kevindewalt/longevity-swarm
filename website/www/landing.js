(() => {
  const get = id => document.getElementById(id)
  const form = get('access')
  const header = get('join').querySelector('header')
  const interests = get('interests')
  const thanks = get('thanks')
  let receipt
  function step(target) {
    for (const node of [form,interests,thanks]) node.hidden = node !== target
    header.hidden = target !== form
    target.querySelector('h3').focus({preventScroll:true})
    get('join').scrollIntoView({block:'nearest'})
  }
  for (const link of document.querySelectorAll('a[href="#join"]')) {
    link.onclick = e => {
      e.preventDefault()
      const target = form.hidden ? get('join').querySelector('div:not([hidden]) > h3') : form.querySelector('input')
      target.focus({preventScroll:true})
      get('join').scrollIntoView({block:'center'})
    }
  }
  async function save(container, data) {
    const button = container.querySelector('button')
    const message = container.querySelector('.error')
    button.disabled = true
    message.hidden = true
    try {
      const response = await fetch('/api/early-access', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify(data), signal:AbortSignal.timeout(15000)
      })
      if (!response.ok) throw response
      const result = await response.json()
      if (result.ok !== true) throw new Error()
      return result
    } catch (err) {
      message.textContent = err.status === 429 ? 'Please wait a few minutes and try again.'
        : container === interests ? 'Your email is on the list. We couldn’t save your interests. Please try again.'
        : err.status === 400 ? 'Please check your email address.'
        : 'We couldn’t confirm your request. Please try again.'
      message.hidden = false
    } finally {
      button.disabled = false
    }
  }
  form.onsubmit = async e => {
    e.preventDefault()
    const result = await save(form,{email:form.querySelector('input').value.trim()})
    if (!result) return
    receipt = result.receipt
    form.reset()
    step(interests)
  }
  form.querySelector('button').disabled = false
  interests.querySelector('button').onclick = async () => {
    const roles = [...interests.querySelectorAll('input:checked')].map(box => box.value)
    if (roles.length && !await save(interests,{receipt,roles})) return
    receipt = null
    step(thanks)
  }
})()
