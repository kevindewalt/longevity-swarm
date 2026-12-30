(() => {
  const el = id => document.getElementById(id)
  const base = JSON.parse(el('library').textContent)
  const root = document.querySelector('.starter').dataset.topic
  const R = SwarmRecord
  const prompt = el('prompt')
  // Copy only the published notes, even after a private file is opened.
  prompt.value = R.prompt(base,root)
  el('preview').hidden = false
  el('copy').hidden = false
  for (const button of document.querySelectorAll('.follow')) {
    button.hidden=false
    button.onclick=async()=>{
      const text=R.prompt(base,button.dataset.note)
      try {
        await navigator.clipboard.writeText(text)
        button.textContent='Copied. Paste into ChatGPT or Claude.'
      } catch { selectText(button,text) }
    }
  }
  function selectText(button,text) {
    const field=document.createElement('textarea')
    field.readOnly=true
    field.setAttribute('aria-label','Selected text to copy')
    field.value=text
    button.replaceWith(field)
    field.focus()
    field.select()
  }
  el('copy').onclick = async () => {
    try {
      await navigator.clipboard.writeText(prompt.value)
      el('copied').textContent = 'Copied. Paste into ChatGPT or Claude.'
    } catch {
      el('preview').open = true
      prompt.focus()
      prompt.select()
      el('copied').textContent = 'Copy the selected text below.'
    }
  }

  let copy = base, draft
  const form = el('write')
  const target = form.elements.target
  el('notebook').hidden = false
  function render() {
    el('history').replaceChildren()
    target.replaceChildren()
    for (const [id,n] of Object.entries(copy.notes)) {
      const label = R.label(n)
      target.add(new Option(label,id))
      if (base.notes[id]) continue
      const row = document.createElement('p')
      const parents = Object.entries(n.links || {}).map(([k,relation]) => relation+' “'+R.label(copy.notes[k])+'”')
      row.textContent = [R.describe(n),...parents].join('\n')
      const review=document.createElement('details')
      const summary=document.createElement('summary')
      summary.textContent='Preview what to copy'
      const choice=document.createElement('label')
      const include=document.createElement('input')
      include.type='checkbox'
      choice.append(include,' Include earlier notes and their sources')
      const preview=document.createElement('p')
      const cite=document.createElement('button')
      cite.type='button'
      const update=()=>{
        preview.textContent=include.checked ? R.excerpt(copy,id) : R.describe(n)
        cite.textContent=include.checked?'Copy with references':'Copy this note only'
      }
      include.onchange=update
      update()
      cite.onclick=async()=>{
        const text=preview.textContent
        try {
          await navigator.clipboard.writeText(text)
          cite.textContent='Copied'
        } catch { selectText(cite,text) }
      }
      review.append(summary,choice,preview,cite)
      el('history').append(row,review)
    }
  }
  function edit() {
    draft=undefined
    el('confirm').hidden=true
    form.hidden=false
    el('notice').textContent=''
  }
  function reset() {
    form.reset()
    edit()
    el('annotate').open=false
  }
  el('cancel').onclick=()=>{ reset(); el('annotate').querySelector('summary').focus() }
  el('edit').onclick=()=>{ edit(); form.elements.text.focus() }
  form.onsubmit=async event=>{
    event.preventDefault()
    try {
      draft=await R.add(copy,Object.fromEntries(new FormData(form)))
      el('draft').textContent=R.excerpt(draft.copy,draft.id)
      form.hidden=true
      el('notice').textContent=''
      el('confirm').hidden=false
      el('save').focus()
    } catch (err) { el('notice').textContent=err.message }
  }
  el('save').onclick=()=>{
    if (!draft) return
    copy=draft.copy
    reset()
    render()
    el('changes').textContent='Note added. Download your copy to keep it.'
    el('download').focus()
  }
  el('download').onclick=()=>{
    const a=document.createElement('a')
    a.href=URL.createObjectURL(new Blob([JSON.stringify(copy,null,2)],{type:'application/json'}))
    a.download='swarm-'+root.slice(0,12)+'.json'
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),30000)
  }
  el('open').onclick=()=>el('file').click()
  el('file').onchange=async()=>{
    const file=el('file').files[0]
    el('file').value=''
    if (!file) return
    try {
      const result=await R.compare(base,JSON.parse(await file.text()),root)
      const lines=result.onPage.map(id=>'Only on this page: '+R.describe(base.notes[id]))
      if (!lines.length) lines.push('Your file includes every note on this page.')
      if (result.inFile.length) {
        if (copy!==base || el('annotate').open) lines.push('Open this page in a new tab to compare without replacing your work.')
        else {
          copy=result.copy
          render()
          lines.push('Only in your file')
        }
      }
      el('changes').textContent=lines.join('\n')
    } catch (err) {
      el('changes').textContent=err.message.startsWith('This older file')?err.message:'Choose an intact copy of this question.'
    }
  }
  render()
})()
