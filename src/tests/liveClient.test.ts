import { test } from 'node:test'
import assert from 'node:assert/strict'
import { LocalClient, sameAction, type Socket, type LinkStatus } from '../api/client.ts'
import { connection, parseEvent, parseSnapshot, safePath, type ServerEvent } from '../api/protocol.ts'
import { newThread, onEvent, restore, runStarted, type LiveThread } from '../stores/liveModel.ts'

const a='d3d9b179-1b2c-4b9d-b3b7-31b0f2b27e88'
const b='8a65e516-5e04-4f95-8db9-b6ad1b6e2b34'
const act={action_id:'one',operation:{op:'write',path:'projects/demo/a.py',content:'hello'}}
const event=(id:string,seq:number,type:ServerEvent['event_type'],payload:Record<string,unknown>)=>({thread_id:id,seq_id:seq,event_type:type,timestamp:'2026-12-20T01:00:00Z',payload})
const snapshot=(id:string,overrides:Record<string,unknown>={})=>({thread_id:id,seq_id:0,status:'completed',mode:'local_only',messages:[],artifacts:[],active_skills:[],current_agent:'reader',pending_action:null,...overrides})
const wait=async (predicate:()=>boolean)=>{for(let i=0;i<60;i++){if(predicate())return;await new Promise(r=>setTimeout(r,5))}throw Error('timeout')}
class MockSocket implements Socket {
  readyState=0
  onopen:(()=>void)|null=null;onclose:(()=>void)|null=null;onerror:(()=>void)|null=null
  onmessage:((ev:{data:unknown})=>void)|null=null
  sent:object[]=[]
  send(msg:string){this.sent.push(JSON.parse(msg))}
  close(){this.readyState=3;this.onclose?.()}
  open(){this.readyState=1;this.onopen?.()}
  emit(ev:ServerEvent){this.onmessage?.({data:JSON.stringify(ev)})}
}
function harness(){
  let threads:Record<string,LiveThread>={[a]:newThread(a),[b]:newThread(b)}
  let status:LinkStatus='disconnected'
  const snapshots=new Map<string,unknown>()
  const sshStatus={platform:'windows',initialized:false,completed:false,client_available:true,remote_public_key:null,github_public_key:null,remote_profile:null,server_status:'not_detected'}
  let sshDelay:Promise<void>|null=null
  const calls:{url:string;options:RequestInit|undefined}[]=[]
  const sockets:MockSocket[]=[]
  const socketUrls:string[]=[]
  const fakeFetch=async(input:RequestInfo|URL,options?:RequestInit)=>{
    const url=String(input);calls.push({url,options})
    if(url.endsWith('/api/skills'))return Response.json([{id:'media',name:'Media',description:'Disabled',dependencies_ready:false}])
    if(url.endsWith('/api/ssh/status')){if(sshDelay)await sshDelay;return Response.json(sshStatus)}
    if(url.endsWith('/api/ssh/action'))return Response.json({ok:true,message:'Test response'})
    if(url.includes('/api/files?'))return new Response('file-content')
    const thread=Object.keys(threads).find(id=>url.includes(id))
    if(thread&&snapshots.has(thread))return Response.json(snapshots.get(thread))
    return new Response('',{status:404})
  }
  const client=new LocalClient({
    threads:()=>threads,link:s=>{status=s},skills:()=>{},snapshot:s=>{threads={...threads,[s.thread_id]:restore(threads[s.thread_id]!,s)}},
    event:e=>{threads={...threads,[e.thread_id]:onEvent(threads[e.thread_id]!,e)}},
    clearApprovals:()=>{threads=Object.fromEntries(Object.entries(threads).map(([id,t])=>[id,{...t,approvalReady:false}]))},
    offer:(id,action)=>{if(sameAction(action,threads[id]!.pending))threads[id]={...threads[id]!,approvalReady:true}},
  },fakeFetch as typeof fetch,url=>{socketUrls.push(url);const socket=new MockSocket();sockets.push(socket);return socket})
  const connect=async()=>{await client.connect('http://127.0.0.1:8765','TEST-session-token');sockets.at(-1)!.open();await wait(()=>status==='connected')}
  return {client,connect,sockets,socketUrls,calls,snapshots,sshDelay:(p:Promise<void>)=>{sshDelay=p},threads:()=>threads,status:()=>status}
}

test('loopback only and workspace-relative paths',()=>{
  assert.equal(connection('http://127.0.0.1:8888','test').base_url,'http://127.0.0.1:8888')
  for(const url of ['https://127.0.0.1:8888','http://10.0.0.2:8888','http://127.0.0.1:8080/path','http://foo@localhost:8000','http://localhost:8000/?token=x'])assert.throws(()=>connection(url,'test'))
  for(const path of ['../secret','documents/../secret','documents/.env','documents/CON','documents/a\\b','documents//a','projects/a:stream'])assert.equal(safePath(path),false)
  assert.equal(safePath('documents/中文案.pdf'),true)
})

test('wire parsing rejects malformed non-JSON and invalid state, accepts failed backend status',()=>{
  assert.equal(parseEvent('no'),null)
  assert.equal(parseEvent(JSON.stringify(event(a,0,'done',{}))),null)
  assert.equal(parseEvent(JSON.stringify(event(a,1,'artifact_created',{artifact:{type:'document',rel_path:'../bad',description:'bad'}}))),null)
  assert.equal(parseEvent(JSON.stringify(event(a,1,'hitl_required',{}))),null)
  assert.equal(parseSnapshot(snapshot(a,{status:'failed'}),a).status,'error')
  assert.throws(()=>parseSnapshot(snapshot(b),a))
})

test('event sequencing and thread isolation; checkpoint duplicate text suppressed',()=>{
  const t=runStarted(newThread(a),'hello')
  const x=onEvent(t,event(b,1,'token_stream',{text:'not ours'}))
  assert.equal(x,t)
  const first=onEvent(t,event(a,2,'token_stream',{text:'answer'}))
  assert.equal(onEvent(first,event(a,1,'token_stream',{text:'duplicate'})),first)
  let r=onEvent(first,event(a,3,'done',{status:'completed'}))
  assert.equal(r.messages[1]?.text,'answer')
  const s=parseSnapshot(snapshot(a,{seq_id:4,messages:[{role:'assistant',content:'answer'}]}),a)
  r=restore(r,s);r=onEvent(r,event(a,5,'token_stream',{text:'answer'}));r=onEvent(r,event(a,6,'done',{status:'completed'}))
  assert.equal(r.messages.length,1)
})

test('REST authentication and exact wire request; no run on disconnect or bad attachments',async()=>{
  const h=harness()
  try{
    assert.equal(h.client.run(h.threads()[a]!,'hello',[]),false)
    await h.connect()
    assert.equal(h.calls[0]?.options?.credentials,'omit')
    assert.equal(h.calls[0]?.options?.redirect,'error')
    assert.equal((h.calls[0]?.options?.headers as Record<string,string>).Authorization,'Bearer TEST-session-token')
    assert.match(h.socketUrls[0]!,/ws:\/\/127\.0\.0\.1:8765\/ws\/agent\?token=/)
    assert.equal(h.client.run(h.threads()[a]!,'hello',['projects/demo/a.py']),false)
    assert.equal(h.client.run(h.threads()[a]!,'hello',['documents/a.pdf']),true)
    assert.deepEqual(h.sockets[0]!.sent[0],{action:'run',thread_id:a,prompt:'hello',mode:'local_only',active_skills:[],attachments:['documents/a.pdf']})
    h.sockets[0]!.emit(event(a,1,'node_start',{agent:'reader'}))
    assert.equal(h.threads()[a]?.agent,'reader')
    assert.equal(h.threads()[b]?.agent,null)
    assert.equal(h.client.cancel(a),true)
    assert.equal(h.client.cancel(a),false)
    assert.deepEqual(h.sockets[0]!.sent[1],{action:'cancel',thread_id:a})
  }finally{h.client.disconnect()}
})

test('checkpoint pending is inert until exact current socket offer; approve single use',async()=>{
  const h=harness()
  try{
    h.snapshots.set(a,snapshot(a,{status:'awaiting_approval',pending_action:act,seq_id:2}))
    await h.connect()
    assert.equal(h.threads()[a]?.approvalReady,false)
    assert.equal(h.client.decide(a,act,'approve'),false)
    h.sockets[0]!.emit(event(a,3,'hitl_required',{pending_action:act}))
    assert.equal(h.client.decide(a,{...act,operation:{op:'delete'}},'approve'),false)
    assert.equal(h.client.decide(b,act,'approve'),false)
    assert.equal(h.client.decide(a,act,'approve'),true)
    assert.equal(h.client.decide(a,act,'approve'),false)
    assert.deepEqual(h.sockets[0]!.sent[0],{action:'hitl_response',thread_id:a,decision:'approve'})
  }finally{h.client.disconnect()}
})

test('reconnect restores state, disables stale approval and never replays requests',async()=>{
  const h=harness()
  try{
    await h.connect()
    h.sockets[0]!.emit(event(a,1,'hitl_required',{pending_action:act}))
    assert.equal(h.client.decide(a,act,'reject'),true)
    h.snapshots.set(a,snapshot(a,{status:'awaiting_approval',pending_action:{...act,action_id:'two'},seq_id:2}))
    h.client.reconnect()
    assert.equal(h.client.decide(a,act,'approve'),false)
    await wait(()=>h.sockets.length===2);h.sockets[1]!.open();await wait(()=>h.status()==='connected')
    assert.equal(h.sockets[1]!.sent.length,0)
    assert.equal(h.threads()[a]?.approvalReady,false)
    h.sockets[1]!.emit(event(a,3,'hitl_required',{pending_action:{...act,action_id:'two'}}))
    assert.equal(h.client.decide(a,act,'approve'),false)
    assert.equal(h.client.decide(a,{...act,action_id:'two'},'approve'),true)
  }finally{h.client.disconnect()}
})

test('events buffered during post-open snapshot cannot regress state or authorize old identities',async()=>{
  const h=harness()
  try{
    h.snapshots.set(a,snapshot(a,{status:'awaiting_approval',pending_action:act,seq_id:4}))
    await h.client.connect('http://localhost:8765','test')
    h.sockets[0]!.open()
    h.sockets[0]!.emit(event(a,4,'hitl_required',{pending_action:act}))
    h.sockets[0]!.emit(event(a,3,'node_start',{agent:'coder'}))
    await wait(()=>h.status()==='connected')
    assert.equal(h.threads()[a]?.approvalReady,true)
    assert.equal(h.threads()[a]?.seq,4)
    assert.equal(h.threads()[a]?.status,'awaiting_approval')
  }finally{h.client.disconnect()}
})

test('artifact fetch uses local authenticated URL, byte limit and abort signal',async()=>{
  const h=harness()
  try {
    await h.connect()
    const stop=new AbortController()
    stop.abort()
    await assert.rejects(h.client.file('media_outputs/a.png',100,stop.signal))
    assert.equal(h.calls.some(c=>c.url.includes('/api/files?')),false)
    await assert.rejects(h.client.file('media_outputs/../secret',100))
    const active=new AbortController()
    const blob=await h.client.file('media_outputs/a.png',100,active.signal)
    assert.equal(await blob.text(),'file-content')
    const request=h.calls.at(-1)!
    const url=new URL(request.url)
    assert.equal(url.origin,'http://127.0.0.1:8765')
    assert.equal(url.searchParams.get('path'),'media_outputs/a.png')
    assert.equal(url.searchParams.get('token'),'TEST-session-token')
    assert.equal(request.options?.credentials,'omit')
    assert.equal(request.options?.referrerPolicy,'no-referrer')
    active.abort()
    assert.equal(request.options?.signal?.aborted,true)
    await assert.rejects(h.client.file('media_outputs/a.png',1))
  } finally { h.client.disconnect() }
})

test('SSH setup uses fixed authenticated requests with no credential query parameters or mutation replay',async()=>{
  const h=harness()
  try {
    await assert.rejects(h.client.sshStatus())
    await h.connect()
    const status=await h.client.sshStatus()
    assert.equal(status.github_public_key,null)
    const result=await h.client.sshAction({action:'test_remote'})
    assert.deepEqual(result,{ok:true,message:'Action succeeded.'})
    const requests=h.calls.filter(c=>c.url.includes('/api/ssh/'))
    assert.deepEqual(requests.map(c=>new URL(c.url).pathname),['/api/ssh/status','/api/ssh/action'])
    for(const r of requests){
      assert.equal(new URL(r.url).search,'')
      assert.equal((r.options?.headers as Record<string,string>).Authorization,'Bearer TEST-session-token')
      assert.equal(r.options?.redirect,'error')
      assert.equal(r.options?.credentials,'omit')
    }
    assert.equal(requests[0]?.options?.method,'GET')
    assert.equal(requests[1]?.options?.method,'POST')
    assert.equal(requests[1]?.options?.body,JSON.stringify({action:'test_remote'}))
    await assert.rejects(h.client.sshAction({action:'open_github',url:'https://example.com'} as never))
    const stop=new AbortController();stop.abort()
    await assert.rejects(h.client.sshAction({action:'finish'},stop.signal))
    let release!:()=>void
    h.sshDelay(new Promise(r=>{release=r}))
    const old=h.client.sshStatus()
    h.client.disconnect();release()
    await assert.rejects(old)
    assert.equal(h.calls.filter(c=>c.url.endsWith('/api/ssh/action')).length,1)
  } finally {h.client.disconnect()}
})
