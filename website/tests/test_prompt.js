// Radical simplicity and agency. Exercise the real copy handler without using a real clipboard.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const vm = require('node:vm')
const read = file => require('node:fs').readFileSync(__dirname + '/../www/' + file, 'utf8')
const origin = 'https://lri-research-commons.onrender.com'
const prompt = read('prompt.inc').match(/<p id="message">([\s\S]*?)<\/p>/)[1].replace(/<[^>]+>/g, '')

for (const blocked of [false, true]) {
  test(blocked ? 'blocked clipboard selects the full prompt' : 'copy sends the exact invitation and guide', async () => {
    const button = {hidden:true, nextElementSibling:{}}
    const message = {textContent:prompt}
    const nodes = {'#copy':button, '#message':message}
    let selected, written
    const selection = {selectAllChildren(node){ selected = node }, toString(){ return selected.textContent }}
    vm.runInNewContext(read('beta.js'), {
      location:{protocol:'https:',origin},
      document:{querySelector:key=>nodes[key]},
      window:{getSelection:()=>selection},
      navigator:{clipboard:{writeText:async value=>{ if(blocked) throw Error(); written=value }}}
    })
    assert.equal(button.hidden,false)
    await button.onclick()
    assert.equal(prompt, 'Use the Longevity Swarm connection to ask me what I want to accomplish. Follow the instructions at https://mcp.longevityswarm.com/start')
    assert.equal(blocked ? selected.textContent : written, prompt)
    assert.doesNotMatch(button.nextElementSibling.textContent, /reply 1/i)
    if (!blocked) assert.equal(button.nextElementSibling.textContent, 'Copied!')
    assert.match(button.nextElementSibling.textContent,blocked ? /manually/ : /Copied/)
  })
}
