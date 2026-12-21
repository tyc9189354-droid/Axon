// Bounded authenticated desktop HTTP requests, separate from WebSocket lifecycle.
import { connection, safePath } from './protocol.ts'
import { cleanSSHAction, type SSHAction } from './ssh.ts'
import type { GitHubAction } from './github.ts'

export type RequestContext = {
  config: ReturnType<typeof connection> | null
  fetcher: typeof fetch
  ready: () => boolean
  current: () => boolean
}

// Credentials stay in memory; callers capture the socket generation.
export async function sshRequest(context:RequestContext, action?: SSHAction, signal?: AbortSignal): Promise<unknown> {
  const c = context.config
  if (!c || !context.ready() || signal?.aborted) throw Error('SSH setup unavailable')
  const payload = action ? cleanSSHAction(action) : undefined
  const timeout = AbortSignal.timeout(payload ? 120000 : 45000)
  const r = await context.fetcher(c.base_url + (payload ? '/api/ssh/action' : '/api/ssh/status'), {
    method: payload ? 'POST' : 'GET',
    headers: {Authorization: `Bearer ${c.session_token}`, ...(payload ? {'Content-Type':'application/json'} : {})},
    body: payload ? JSON.stringify(payload) : undefined,
    cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',
    signal: signal ? AbortSignal.any([signal,timeout]) : timeout,
  })
  if (!r.ok || !context.current() || !context.ready() || signal?.aborted) throw Error('SSH setup unavailable')
  const text = await r.text()
  if (text.length > 32768 || !context.current() || !context.ready() || signal?.aborted) throw Error('SSH setup unavailable')
  return JSON.parse(text) as unknown
}

export async function githubRequest(context:RequestContext, action: GitHubAction): Promise<unknown> {
  const c=context.config
  if(!c||!context.ready())throw Error('GitHub is unavailable while disconnected')
  const r=await context.fetcher(c.base_url+'/api/github/action',{
    method:'POST',headers:{Authorization:`Bearer ${c.session_token}`,'Content-Type':'application/json'},
    body:JSON.stringify(action),cache:'no-store',redirect:'error',credentials:'omit',
    referrerPolicy:'no-referrer',signal:AbortSignal.timeout(95000)
  })
  if(!context.current()||!context.ready())throw Error('Connection changed; inspect before retrying')
  const t=await r.text()
  if(t.length>600000)throw Error('GitHub response too large')
  if(!r.ok) {
    const d=JSON.parse(t) as {detail?:unknown}
    throw Error(typeof d.detail==='string'?d.detail.slice(0,300):'GitHub request failed')
  }
  return JSON.parse(t) as unknown
}

export async function fileRequest(context:RequestContext, path: string, limit: number, signal?: AbortSignal): Promise<Blob> {
  const c = context.config
  if (!c || !context.ready() || !safePath(path) || signal?.aborted) throw Error('File unavailable')
  const url = new URL(c.base_url + '/api/files')
  url.searchParams.set('path',path); url.searchParams.set('token',c.session_token)
  const r = await context.fetcher(url.href, {cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',signal:signal?AbortSignal.any([signal,AbortSignal.timeout(15000)]):AbortSignal.timeout(15000)})
  if (!r.ok || !r.body) throw Error('File unavailable')
  const reader = r.body.getReader()
  const chunks: Uint8Array<ArrayBuffer>[] = []
  let size = 0
  try {
    while (true) {
      const {done,value} = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > limit || !context.current() || signal?.aborted) throw Error('File too large or disconnected')
      chunks.push(new Uint8Array(value))
    }
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
  if (!context.current() || signal?.aborted) throw Error('Disconnected')
  return new Blob(chunks,{type:'application/octet-stream'})
}


export type ReleaseStatus = {state:'disabled'|'available'|'current'|'unavailable';tag:string|null}
export async function releaseRequest(context:RequestContext, open=false):Promise<ReleaseStatus|null> {
  const c=context.config
  if(!c||!context.ready())throw Error('Release check unavailable')
  const r=await context.fetcher(c.base_url+(open?'/api/releases/open':'/api/releases/status'),{
    method:open?'POST':'GET',headers:{Authorization:`Bearer ${c.session_token}`},
    cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',
    signal:AbortSignal.timeout(25000)
  })
  if(!r.ok||!context.current()||!context.ready())throw Error('Release check unavailable')
  const text=await r.text()
  if(text.length>4096||!context.current()||!context.ready())throw Error('Invalid release status')
  const value=JSON.parse(text)
  if(open){if(value?.ok!==true)throw Error('Release page unavailable');return null}
  if(!value||!['disabled','available','current','unavailable'].includes(value.state)
    ||(value.state==='available'?typeof value.tag!=='string'||!/^v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)-preview\.g[0-9a-f]{40}$/.test(value.tag):value.tag!==null))
    throw Error('Invalid release status')
  return value as ReleaseStatus
}
