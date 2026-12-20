// Strict validation of the local backend's JSON wire envelope.
import { MODES, type RunMode } from '../stores/threadModel.ts'

export type Artifact = { type: string; rel_path: string; description: string }
export type Skill = { id: string; name: string; description: string; dependencies_ready: boolean }
export type PendingAction = Record<string, unknown> & { action_id: string }
export type Message = { role: 'user' | 'assistant' | 'system'; text: string; id: string }
export type RunStatus = 'idle' | 'running' | 'awaiting_approval' | 'completed' | 'rejected' | 'cancelled' | 'failed' | 'error'
const statuses = ['idle', 'running', 'awaiting_approval', 'completed', 'rejected', 'cancelled', 'failed', 'error'] as const
const eventKinds = ['node_start', 'token_stream', 'model_switched', 'usage_update', 'artifact_created', 'hitl_required', 'error', 'cancelled', 'done'] as const
export type EventKind = (typeof eventKinds)[number]
export type ServerEvent = { thread_id: string; seq_id: number; event_type: EventKind; timestamp: string; payload: Record<string, unknown> }
export type Snapshot = {
  thread_id: string; seq_id: number; mode: RunMode; status: RunStatus;
  messages: Message[]; artifacts: Artifact[]; active_skills: string[];
  current_agent: string | null; pending_action: PendingAction | null; final_answer: string | null;
}

export function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}

export const isThreadId = (value: unknown): value is string =>
  typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)

export function safePath(value: unknown, scope = ['documents', 'projects', 'media_outputs']): value is string {
  if (typeof value !== 'string' || value.length > 1024 || /[\\:\u0000-\u001f\u007f]/.test(value)) return false
  const parts = value.split('/')
  return parts.length > 1 && scope.includes(parts[0]!) && parts.every(p => !!p && !p.startsWith('.') &&
    !/[<>:"|?*]/.test(p) && !/[ .]$/.test(p) && !/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(p))
}

export function artifact(value: unknown): Artifact | null {
  const a = record(value)
  return a && typeof a.type === 'string' && safePath(a.rel_path) && typeof a.description === 'string'
    ? { type: a.type, rel_path: a.rel_path, description: a.description } : null
}
export function pending(value: unknown): PendingAction | null {
  const a = record(value)
  return a && typeof a.action_id === 'string' && a.action_id.length > 0 && a.action_id.length <= 200
    ? a as PendingAction : null
}
export function mode(value: unknown): value is RunMode { return MODES.includes(value as RunMode) }

export function parseEvent(raw: unknown): ServerEvent | null {
  if (typeof raw !== 'string' || raw.length > 1024 * 1024) return null
  try {
    const o = record(JSON.parse(raw))
    const payload = record(o?.payload)
    if (!o || !isThreadId(o.thread_id) || !Number.isSafeInteger(o.seq_id) || Number(o.seq_id) <= 0 ||
      !eventKinds.includes(o.event_type as EventKind) || typeof o.timestamp !== 'string' ||
      !Number.isFinite(Date.parse(o.timestamp)) || !payload) return null
    if (o.event_type === 'hitl_required' && !pending(payload.pending_action)) return null
    if (o.event_type === 'artifact_created' && !artifact(payload.artifact)) return null
    if (o.event_type === 'token_stream' && typeof payload.text !== 'string') return null
    return { thread_id: o.thread_id, seq_id: o.seq_id as number, event_type: o.event_type as EventKind, timestamp: o.timestamp, payload }
  } catch { return null }
}

export function parseSnapshot(raw: unknown, id: string): Snapshot {
  const o = record(raw)
  if (!o || o.thread_id !== id || !Number.isSafeInteger(o.seq_id) || Number(o.seq_id) < 0 ||
    !mode(o.mode) || !statuses.includes(o.status as RunStatus) || !Array.isArray(o.messages) ||
    !Array.isArray(o.artifacts) || !Array.isArray(o.active_skills) ||
    !o.active_skills.every(s => typeof s === 'string')) throw Error('Invalid thread state')
  const messages = o.messages.map((v, i): Message => {
    const m = record(v)
    if (!m || (m.role !== 'user' && m.role !== 'assistant' && m.role !== 'system') || typeof m.content !== 'string') throw Error('Invalid message')
    return { id: `checkpoint-${i}`, role: m.role, text: m.content }
  })
  if (!o.artifacts.every(v => artifact(v))) throw Error('Invalid artifact state')
  const p = pending(o.pending_action)
  if (o.status === 'awaiting_approval' && !p) throw Error('Missing pending action')
  return {
    thread_id: id, seq_id: Number(o.seq_id), mode: o.mode, messages, artifacts: o.artifacts.map(v => artifact(v)!),
    status: o.status === "failed" ? "error" : o.status as RunStatus, active_skills: o.active_skills, current_agent: typeof o.current_agent === 'string' ? o.current_agent : null,
    pending_action: p, final_answer: typeof o.final_answer === 'string' ? o.final_answer : null,
  }
}

export function parseSkills(raw: unknown): Skill[] {
  if (!Array.isArray(raw)) throw Error('Invalid skill metadata')
  return raw.map(v => {
    const s = record(v)
    if (!s || typeof s.id !== 'string' || typeof s.name !== 'string' || typeof s.description !== 'string' || typeof s.dependencies_ready !== 'boolean') throw Error('Invalid skill metadata')
    return { id: s.id, name: s.name, description: s.description, dependencies_ready: s.dependencies_ready }
  })
}

export function connection(base: string, token: string): { base_url: string; session_token: string } {
  const url = new URL(base.trim())
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(url.hostname) ||
      url.username || url.password || !url.port || url.pathname !== '/' || url.search || url.hash ||
      !/^[A-Za-z0-9._~-]{1,512}$/.test(token)) throw Error('Use an HTTP loopback address with a port and a valid session token.')
  return { base_url: url.origin, session_token: token }
}
