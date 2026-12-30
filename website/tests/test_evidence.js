// Actual portable records, no network or central decision maker.
const R=require('../www/evidence.js')
const record=require('../www/notes.json')
const assert=require('node:assert/strict')
;(async()=>{
  const roots=Object.keys(record.notes).filter(k=>!record.notes[k].links)
  for (const id of Object.keys(record.notes)) assert.equal(await R.key(record.notes[id]),id)
  assert.equal((await R.bundle(record.notes)).edition,record.edition)
  for (const root of roots) {
    const linked={[root]:record.notes[root]}
    for (const [id,n] of Object.entries(record.notes)) {
      if (Object.keys(n.links||{}).some(ref=>linked[ref])) linked[id]=n
    }
    const original=await R.bundle(linked)
    const prompt=R.prompt(original,root)
    assert(prompt.includes('/start') && prompt.includes('Do not post') && prompt.includes(linked[root].question))
    for (const n of Object.values(linked)) if (n.source) assert(prompt.includes(n.source)&&prompt.includes(n.where))
    for(const [id,n] of Object.entries(linked)) if (n.question) {
      const ask=R.prompt(original,id)
      assert(ask.includes(n.question+'\nFocus on note '+id+'.'))
    }
    const target=Object.keys(linked).find(i=>linked[i].source)
    const check={target,kind:'challenges',text:'Does this establish an outcome?',by:'Reader',privateGoal:'do not copy'}
    const first=await R.add(original,check)
    assert(!JSON.stringify(first).includes(check.privateGoal))
    const saved=JSON.parse(JSON.stringify(first.copy))
    const reopened=await R.compare(original,saved,root)
    assert.deepEqual(reopened.inFile,[first.id])
    const reply=await R.add(reopened.copy,{target:first.id,kind:'corrects',text:'Check the measurement.'})
    const quote=R.excerpt(reply.copy,reply.id)
    for (const value of [linked[target].source,linked[target].where,check.text,'Check the measurement.',linked[root].question]) assert(quote.includes(value))
    assert(!prompt.includes(check.text))
    assert.deepEqual((await R.compare(reply.copy,original,root)).onPage,[first.id,reply.id])
    await assert.rejects(R.add(first.copy,check))
    await assert.rejects(R.add(original,{...check,target:'missing'}))
    await assert.rejects(R.add(original,{...check,source:'https://example.org/'}))
    await assert.rejects(R.compare(original,record,root))
    saved.notes[first.id].text='silently changed'
    await assert.rejects(R.compare(original,saved,root))
    assert.deepEqual((await R.compare(original,original,root)).inFile,[])
  }
  const q={question:'What would change your mind?'}
  const root=await R.key(q)
  const empty=await R.bundle({[root]:q})
  const note=await R.add(empty,{kind:'uses',target:root,text:'First note',source:'https://example.org/',where:'Table A'})
  assert.equal((await R.compare(empty,note.copy,root)).inFile.length,1)
  console.log('Portable notes, private inquiry, first source, challenge, correction, duplicate, comparison and integrity checks passed.')
})().catch(err=>{console.error(err);process.exitCode=1})
