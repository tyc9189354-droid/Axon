import { connection, isThreadId, parseEvent, parseSkills, parseSnapshot, safePath, pending, type PendingAction, type Skill, type Snapshot, type ServerEvent } from './protocol.ts'
import type { GitHubAction } from './github.ts'
import type { LiveThread } from '../stores/liveModel.ts'
import { cleanSSHAction, isSSHResultAction, parseSSHResult, parseSSHStatus, type SSHAction, type SSHStatus, type SSHResult } from './ssh.ts'

export type LinkStatus = 'disconnected' | 'connecting' | 'connected' | 'reconnecting' | 'error'
type Config = ReturnType<typeof connection>
type Callbacks = {
  threads: () => Record<string, LiveThread>;
  link: (status: LinkStatus, note?: string) => void;
  skills: (skills: Skill[]) => void;
  snapshot: (snapshot: Snapshot) => void;
  event: (event: ServerEvent) => void;
  clearApprovals: () => void;
  offer: (id: string, action: PendingAction) => void;
}
export type Socket = {
  readyState: number;
  onopen: (() => void) | null;
  onmessage: ((ev: {data: unknown}) => void) | null;
  onerror: (() => void) | null;
  onclose: (() => void) | null;
  send: (message: string) => void;
  close: () => void;
}
export const sameAction = (a: PendingAction | null, b: PendingAction | null) =>
  a !== null && b !== null && JSON.stringify(a) === JSON.stringify(b)

export class LocalClient {
  private config: Config | null = null
  private socket: Socket | null = null
  private generation = 0
  private timer: ReturnType<typeof setTimeout> | null = null
  private retryCount = 0
  private ready = false
  private offered = new Map<string, PendingAction>()
  private consumed = new Set<string>()
  private requestedCancel = new Set<string>()
  private callbacks: Callbacks
  private fetcher: typeof fetch
  private makeSocket: (url:string)=>Socket
  constructor(callbacks: Callbacks, fetcher: typeof fetch = (...args) => globalThis.fetch(...args),
    makeSocket: (url:string)=>Socket = url=>new WebSocket(url) as unknown as Socket) {
    this.callbacks=callbacks; this.fetcher=fetcher; this.makeSocket=makeSocket
  }

  matches(base: string, token: string): boolean {
    try { return JSON.stringify(connection(base, token)) === JSON.stringify(this.config) } catch { return false }
  }
  disconnect(forget = true) {
    this.generation++
    this.ready = false
    if (this.timer !== null) clearTimeout(this.timer)
    this.timer = null
    const s = this.socket
    this.socket = null
    if (s) { s.onopen = s.onmessage = s.onerror = s.onclose = null; s.close() }
    this.offered.clear()
    this.consumed.clear()
    this.requestedCancel.clear()
    this.callbacks.clearApprovals()
    if (forget) { this.config = null; this.callbacks.skills([]) }
    this.callbacks.link('disconnected')
  }
  private async get(path: string) {
    const c = this.config
    if (!c) throw Error('Not connected')
    return this.fetcher(c.base_url + path, {
      headers: {Authorization: `Bearer ${c.session_token}`}, cache:'no-store', redirect:'error',
      credentials:'omit', referrerPolicy:'no-referrer', signal: AbortSignal.timeout(10000),
    })
  }
  private async reconcile(gen: number) {
    // Restore before opening the socket so persisted thread IDs are registered
    // for pending-action re-delivery. Restore again after OPEN to bridge races.
    await Promise.all(Object.keys(this.callbacks.threads()).map(async id => {
      if (!isThreadId(id)) return
      const r = await this.get(`/api/threads/${id}/state`)
      if (gen !== this.generation || r.status === 404) return
      if (!r.ok) throw Error('State unavailable')
      const state = parseSnapshot(await r.json(), id)
      if (gen !== this.generation) return
      this.callbacks.snapshot(state)
    }))
  }
  async connect(base: string, token: string) {
    const c = connection(base, token)
    this.disconnect(false)
    this.config = c
    this.retryCount = 0
    await this.open(this.generation, false)
  }
  reconnect() {
    if (!this.config) return
    this.disconnect(false)
    this.retryCount = 0
    void this.open(this.generation, true)
  }
  private async open(gen: number, retry: boolean) {
    if (gen !== this.generation || !this.config) return
    this.callbacks.link(retry ? 'reconnecting' : 'connecting')
    try {
      const r = await this.get('/api/skills')
      if (gen !== this.generation) return
      if (!r.ok) throw Error('Authentication failed')
      const skills = parseSkills(await r.json())
      if (gen !== this.generation) return
      this.callbacks.skills(skills)
      await this.reconcile(gen)
      if (gen !== this.generation || !this.config) return
      const url = new URL(this.config.base_url + '/ws/agent')
      url.protocol = 'ws:'
      url.searchParams.set('token', this.config.session_token)
      const s = this.makeSocket(url.href)
      this.socket = s
      const buffer: ServerEvent[] = []
      const current = () => gen === this.generation && this.socket === s
      s.onopen = () => {
        void (async () => {
          try {
            await this.reconcile(gen)
            if (!current()) return
            for (const ev of buffer) this.handle(ev)
            this.ready = true
            this.retryCount = 0
            this.callbacks.link('connected')
          } catch { if (current()) s.close() }
        })()
      }
      s.onmessage = data => {
        if (!current()) return
        const ev = parseEvent(data.data)
        if (!ev) { s.close(); return }
        if (!this.callbacks.threads()[ev.thread_id]) return // never import another thread from broadcast
        if (!this.ready) {
          if (buffer.length >= 256) { s.close(); return }
          buffer.push(ev)
        } else this.handle(ev)
      }
      s.onerror = () => { if (current()) s.close() }
      s.onclose = () => {
        if (!current()) return
        this.socket = null
        this.ready = false
        this.offered.clear()
        this.consumed.clear()
        this.requestedCancel.clear()
        this.callbacks.clearApprovals()
        this.retry(gen)
      }
    } catch {
      if (gen !== this.generation) return
      if (retry) this.retry(gen)
      else this.callbacks.link('error','Backend authentication or connection failed. Check the local address and session token.')
    }
  }
  private retry(gen: number) {
    if (gen !== this.generation || !this.config) return
    if (this.retryCount >= 5) {
      this.callbacks.link('error','Connection lost. Reconnect to restore the latest checkpoint.')
      return
    }
    this.callbacks.link('reconnecting', 'Restoring checkpoint; actions are never replayed.')
    const wait = Math.min(500 * 2 ** this.retryCount++, 8000)
    this.timer = setTimeout(() => { this.timer = null; void this.open(gen, true) }, wait)
  }
  private handle(ev: ServerEvent) {
    const t = this.callbacks.threads()[ev.thread_id]
    if (!t) return
    this.callbacks.event(ev)
    if (ev.event_type === 'hitl_required') {
      const action = pending(ev.payload.pending_action)
      const current = this.callbacks.threads()[ev.thread_id]
      // This event was delivered on this actual socket. Snapshot by itself is
      // not authorization, even when it contains identical pending parameters.
      if (action && current && sameAction(action,current.pending) && !this.consumed.has(ev.thread_id)) {
        this.offered.set(ev.thread_id, action)
        this.callbacks.offer(ev.thread_id, action)
      }
    } else if (ev.seq_id > t.seq && ['done','cancelled','error'].includes(ev.event_type)) {
      this.offered.delete(ev.thread_id)
      this.requestedCancel.delete(ev.thread_id)
      const gen = this.generation
      // Terminal/error event is not necessarily a successful action. Restore
      // authoritative checkpoint rather than infer completion of side effects.
      void this.refresh(ev.thread_id, gen)
    }
  }
  private async refresh(id: string, gen: number) {
    try {
      const r = await this.get(`/api/threads/${id}/state`)
      if (r.ok && gen === this.generation) {
        const state = parseSnapshot(await r.json(),id)
        const current = this.callbacks.threads()[id]
        if (gen === this.generation && current?.status !== "running") this.callbacks.snapshot(state)
      }
    } catch { /* run result remains unconfirmed; user can reconnect */ }
  }
  private send(payload: object): boolean {
    if (!this.ready || this.socket?.readyState !== 1) return false
    try { this.socket.send(JSON.stringify(payload)); return true } catch { return false }
  }
  run(thread: LiveThread, prompt: string, attachments: string[]): boolean {
    if (!prompt.trim() || prompt.length > 8000 || !isThreadId(thread.thread_id) ||
        ['running','awaiting_approval'].includes(thread.status) || attachments.length > 4 ||
        attachments.some(p => !safePath(p,['documents'])) || this.consumed.has(thread.thread_id)) {
      // Rotate the socket before a later approval on this thread; never reuse
      // the prior approval capability. User explicitly resubmits after reconnect.
      if (this.consumed.has(thread.thread_id)) this.reconnect()
      return false
    }
    return this.send({action:'run',thread_id:thread.thread_id,prompt,mode:thread.mode,
      active_skills:thread.active_skills,attachments})
  }
  decide(id: string, displayed: PendingAction, decision: 'approve'|'reject'): boolean {
    const t = this.callbacks.threads()[id]
    if (!t?.approvalReady || !sameAction(displayed,t.pending) ||
        !sameAction(displayed,this.offered.get(id) ?? null) || this.consumed.has(id)) return false
    if (!this.send({action:'hitl_response',thread_id:id,decision})) return false
    this.consumed.add(id); this.offered.delete(id); return true
  }
  cancel(id: string): boolean {
    const t = this.callbacks.threads()[id]
    if (!t || !['running','awaiting_approval'].includes(t.status) || this.requestedCancel.has(id)) return false
    if (!this.send({action:'cancel',thread_id:id})) return false
    this.requestedCancel.add(id); this.offered.delete(id); this.consumed.add(id)
    return true
  }
  // Dedicated authenticated, bounded native setup API. Never attach credentials
  // to a URL or automatically replay a mutation on reconnect.
  private async sshRequest(action?: SSHAction, signal?: AbortSignal): Promise<unknown> {
    const c = this.config
    if (!c || !this.ready || signal?.aborted) throw Error('SSH setup unavailable')
    const gen = this.generation
    const payload = action ? cleanSSHAction(action) : undefined
    const timeout = AbortSignal.timeout(payload ? 120000 : 45000)
    const r = await this.fetcher(c.base_url + (payload ? '/api/ssh/action' : '/api/ssh/status'), {
      method: payload ? 'POST' : 'GET',
      headers: {Authorization: `Bearer ${c.session_token}`, ...(payload ? {'Content-Type':'application/json'} : {})},
      body: payload ? JSON.stringify(payload) : undefined,
      cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',
      signal: signal ? AbortSignal.any([signal,timeout]) : timeout,
    })
    if (!r.ok || gen !== this.generation || !this.ready || signal?.aborted) throw Error('SSH setup unavailable')
    const text = await r.text()
    if (text.length > 32768 || gen !== this.generation || !this.ready || signal?.aborted) throw Error('SSH setup unavailable')
    return JSON.parse(text) as unknown
  }
  async sshStatus(signal?: AbortSignal): Promise<SSHStatus> {
    return parseSSHStatus(await this.sshRequest(undefined,signal))
  }
  async sshAction(action: SSHAction, signal?: AbortSignal): Promise<SSHStatus | SSHResult> {
    const raw = await this.sshRequest(action,signal)
    return isSSHResultAction(action) ? parseSSHResult(raw) : parseSSHStatus(raw)
  }
  async githubAction(action: GitHubAction): Promise<unknown> {
    const c=this.config
    if(!c||!this.ready)throw Error('GitHub is unavailable while disconnected')
    const gen=this.generation
    const r=await this.fetcher(c.base_url+'/api/github/action',{
      method:'POST',headers:{Authorization:`Bearer ${c.session_token}`,'Content-Type':'application/json'},
      body:JSON.stringify(action),cache:'no-store',redirect:'error',credentials:'omit',
      referrerPolicy:'no-referrer',signal:AbortSignal.timeout(95000)
    })
    if(gen!==this.generation||!this.ready)throw Error('Connection changed; inspect before retrying')
    const t=await r.text()
    if(t.length>600000)throw Error('GitHub response too large')
    if(!r.ok) {
      const d=JSON.parse(t) as {detail?:unknown}
      throw Error(typeof d.detail==='string'?d.detail.slice(0,300):'GitHub request failed')
    }
    return JSON.parse(t) as unknown
  }
  async file(path: string, limit: number, signal?: AbortSignal): Promise<Blob> {
    const c = this.config
    if (!c || !this.ready || !safePath(path) || signal?.aborted) throw Error('File unavailable')
    const gen = this.generation
    const url = new URL(c.base_url + '/api/files')
    url.searchParams.set('path',path); url.searchParams.set('token',c.session_token)
    const r = await this.fetcher(url.href, {cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',signal:signal?AbortSignal.any([signal,AbortSignal.timeout(15000)]):AbortSignal.timeout(15000)})
    if (!r.ok || !r.body) throw Error('File unavailable')
    const reader = r.body.getReader()
    const chunks: Uint8Array<ArrayBuffer>[] = []
    let size = 0
    try {
      while (true) {
        const {done,value} = await reader.read()
        if (done) break
        size += value.byteLength
        if (size > limit || gen !== this.generation || signal?.aborted) throw Error('File too large or disconnected')
        chunks.push(new Uint8Array(value))
      }
    } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
    if (gen !== this.generation || signal?.aborted) throw Error('Disconnected')
    return new Blob(chunks,{type:'application/octet-stream'})
  }
}
