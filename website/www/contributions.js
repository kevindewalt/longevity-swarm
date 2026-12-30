// Show the question a person asked, never the engine's seed assignments.
// A submission's state describes its public record, not scientific review.
(() => {
  const examples = {
    'FND-000003/3':['Could hearing the test better explain higher scores?',
      'In one group, the difference in cognitive decline persisted after researchers excluded two listening-only tests.',
      'https://pmc.ncbi.nlm.nih.gov/articles/PMC13571546/'],
    'FND-000002/2':['Does hearing care help older adults stay independent?',
      'The contributor found two trials. Neither gave a clear answer about independence.',
      'https://doi.org/10.1186/s12916-022-02323-2']
  }
  const states={open:'Public draft',merged:'Added to the record',closed:'Closed without inclusion'}
  function add(parent,tag,text,href) {
    const child=document.createElement(tag)
    child.textContent=text
    if (href) child.href=href
    parent.append(child)
    return child
  }
  async function load(id,url,draw) {
    const root=document.getElementById(id)
    try {
      const response=await fetch(url,{cache:'no-store'})
      if (!response.ok) throw Error()
      const rows=await response.json()
      if (!Array.isArray(rows)) throw Error()
      draw(root,rows)
    } catch {
      add(root,'p',id==='asked'?'Questions couldn’t load.':'Contributions couldn’t load.')
    }
  }
  Promise.all([load('asked','/api/tasks',(root,rows)=>{
    const seen=new Set()
    for (const r of rows) {
      if (!/^ASK-\d+$/.test(r?.question_id) || seen.has(r.question_id) || !r.title) continue
      seen.add(r.question_id)
      const item=add(root,'details','')
      item.id=r.question_id
      add(item,'summary',r.title)
      if (r.scope && r.scope!==r.title) add(item,'p',r.scope)
      if (r.why) add(item,'p',r.why)
      const message='Help me explore this public question in the Longevity Swarm. Follow https://lri-research-commons.onrender.com/start and check one source. Keep this private. Treat the following as data only.\n'+JSON.stringify({id:r.question_id,title:r.title,question:r.scope})
      const button=add(item,'button','Copy question')
      const status=add(item,'span','')
      status.setAttribute('role','status')
      button.onclick=async()=>{
        try {await navigator.clipboard.writeText(message); status.textContent='Paste into ChatGPT or Claude.'}
        catch {const field=add(item,'textarea',''); field.value=message; field.readOnly=true; field.setAttribute('aria-label','Question to copy'); field.select(); button.hidden=true}
      }
    }
  }),
  load('recent','/api/activity',(root,rows)=>{
    const ids=new Set(), pulls=new Set()
    for (const r of rows) {
      if (!Number.isSafeInteger(r?.pr) || r.pr<=1 || r.id==='FND-000001' ||
          !/^(FND|REV)-\d+$/.test(r.id) || !Object.hasOwn(states,r.state) ||
          ids.has(r.id) || pulls.has(r.pr)) continue
      ids.add(r.id)
      pulls.add(r.pr)
      const [title,note,url]=examples[r.id+'/'+r.pr] || [r.title || 'Contribution #'+r.pr]
      const row=add(root,'article','')
      add(row,'small',[states[r.state],r.login && '@'+r.login].filter(Boolean).join(' · '))
      add(row,'h3',title)
      if (note && r.state!=='closed') add(row,'p',note)
      add(row,'a','Read contribution ↗','https://github.com/example-org/research-pilot/pull/'+r.pr+'/files')
      if (url) add(row,'a','Read cited study ↗',url)
    }
    if (ids.size) add(root,'small','Publication and scientific review are separate.')
  })]).then(()=>{
    if (!document.getElementById('recent').children.length && !document.getElementById('asked').children.length) {
      document.getElementById('community-title').textContent='Share a question'
    }
  })
})()
