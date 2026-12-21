import assert from 'node:assert/strict'
import {test} from 'node:test'
import {releaseRequest,type RequestContext} from '../api/nativeRequests.ts'
const tag='v0.1.0-preview.g'+'a'.repeat(40)
const context=(fetcher:typeof fetch):RequestContext=>({
  config:{base_url:'http://127.0.0.1:8000',session_token:'test-session-token'},
  ready:()=>true,current:()=>true,fetcher,
})
test('release check sends credentials only to local fixed route',async()=>{
  const c=context(async (url,init)=>{
    assert.equal(url,'http://127.0.0.1:8000/api/releases/status')
    assert.equal((init?.headers as Record<string,string>).Authorization,'Bearer test-session-token')
    assert.equal(init?.redirect,'error')
    return new Response(JSON.stringify({state:'available',tag}))
  })
  assert.deepEqual(await releaseRequest(c),{state:'available',tag})
})
test('invalid status and arbitrary release URLs fail closed',async()=>{
  for(const value of [{state:'available',tag:'https://example.com'},{state:'current',tag},{state:'unknown',tag:null}]){
    const c=context(async()=>new Response(JSON.stringify(value)))
    await assert.rejects(()=>releaseRequest(c))
  }
})
test('opening a fixed page sends no URL or artifact path',async()=>{
  const c=context(async(url,init)=>{
    assert.equal(url,'http://127.0.0.1:8000/api/releases/open')
    assert.equal(init?.method,'POST')
    assert.equal(init?.body,undefined)
    return new Response('{"ok":true}')
  })
  assert.equal(await releaseRequest(c,true),null)
})
