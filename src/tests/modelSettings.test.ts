import {test} from 'node:test'
import assert from 'node:assert/strict'
import {getModelSettings,saveModelSettings,detectLocalServices,parseModelSettings} from '../api/modelSettings.ts'
import {connection} from '../api/protocol.ts'

const sample={storage_available:true,restart_required:false,settings:{local_base_url:null,local_model:null,gemini_model:'flash',gemini_escalation_model:'pro',local_api_key_configured:false,gemini_api_key_configured:true}}
test('settings decoder allowlists fields and never returns keys',()=>{
  const parsed=parseModelSettings({...sample,settings:{...sample.settings,gemini_api_key:'SECRET'}})
  assert.deepEqual(parsed,sample)
  assert.throws(()=>parseModelSettings({...sample,storage_available:'yes'}))
})
test('authenticated loopback requests are explicit, bounded, and do not leak failing responses',async()=>{
  const requests:{url:string,init?:RequestInit}[]=[]
  const c={config:connection('http://127.0.0.1:1234','a'.repeat(64)),ready:()=>true,current:()=>true,
    fetcher:async (url:RequestInfo|URL,init?:RequestInit)=>{requests.push({url:String(url),init});return Response.json(sample)}}
  await getModelSettings(c)
  await saveModelSettings(c,{local_base_url:null,local_model:null,gemini_model:'flash',gemini_escalation_model:'pro',gemini_api_key:'secret'})
  assert.equal(requests[0]?.url,'http://127.0.0.1:1234/api/models/settings')
  assert.equal(requests[0]?.init?.method,'GET')
  assert.equal(requests[1]?.init?.method,'POST')
  assert.equal(requests[1]?.init?.redirect,'error')
  assert.equal(requests[1]?.init?.credentials,'omit')
  assert.ok(JSON.stringify(requests[1]?.init?.headers).includes('Bearer'))
  await assert.rejects(getModelSettings({...c,ready:()=>false}),/unavailable/)
  await assert.rejects(getModelSettings({...c,fetcher:async()=>new Response('SECRET',{status:422})}),e=>e instanceof Error&&!e.message.includes('SECRET'))
  await assert.rejects(getModelSettings({...c,current:()=>false}),/unavailable/)
})
test('service detection is an explicit POST without credentials in the body',async()=>{
  const c={config:connection('http://127.0.0.1:1234','a'.repeat(64)),ready:()=>true,current:()=>true,
    fetcher:async (url:RequestInfo|URL,init?:RequestInit)=>{assert.match(String(url),/\/api\/models\/detect$/);assert.equal(init?.body,'{}');return Response.json({services:[{id:'ollama',base_url:'http://127.0.0.1:11434/v1',reachable:true}]})}}
  assert.equal((await detectLocalServices(c))[0]?.id,'ollama')
})
