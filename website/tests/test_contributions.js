const {test}=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const script=require('node:fs').readFileSync(__dirname+'/../www/contributions.js','utf8')
async function render(data,questions=[]) {
  function node(){return {children:[],append(x){this.children.push(x)},setAttribute(){}}}
  const roots={recent:node(),asked:node(),'community-title':node()}
  const document={getElementById:id=>roots[id],createElement:node}
  const fetch=async path=>({ok:data!==null,json:async()=>path==='/api/activity'?data:questions})
  vm.runInNewContext(script,{document,fetch})
  await new Promise(resolve=>setImmediate(resolve))
  return roots
}
const draft={pr:3,id:'FND-000003',state:'open',login:'Reader'}
test('credit one real draft, direct provenance, no test or replay',async()=>{
  const {recent}=await render([{pr:1,id:'FND-000001',state:'merged'},draft,draft])
  const items=recent.children.filter(x=>x.children.length)
  assert.equal(items.length,1)
  assert.equal(items[0].children[0].textContent,'Public draft · @Reader')
  assert.equal(items[0].children[3].href,'https://github.com/example-org/research-pilot/pull/3/files')
})
test('no invented findings, no assignment queue or invented publication state',async()=>{
  const ask={question_id:'ASK-1',title:'Question?',scope:'Which group?'}
  const {recent,asked}=await render([{...draft,state:'closed'},{id:'REV-000004',pr:4,title:'New review',state:'merged'}],[{id:'TASK-1',title:'Seed'},ask,ask])
  assert.equal(asked.children.length,1)
  assert.equal(asked.children[0].children[0].textContent,'Question?')
  assert.match(recent.children[0].children[0].textContent,/Closed without inclusion/)
  assert.equal(recent.children[1].children[1].textContent,'New review')
  assert.equal(recent.children[1].children.length,3)
  assert.equal((await render([])).recent.children.length,0)
  assert.match((await render(null)).recent.children[0].textContent,/couldn’t load/)
})
