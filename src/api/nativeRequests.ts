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
