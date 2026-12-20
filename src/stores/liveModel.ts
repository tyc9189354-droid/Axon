import type { Artifact, Message, PendingAction, RunStatus, ServerEvent, Snapshot } from '../api/protocol.ts'
import { artifact, pending } from '../api/protocol.ts'
import type { RunMode } from './threadModel.ts'

export type LiveThread = {
  thread_id: string; title: string; mode: RunMode; active_skills: string[]; messages: Message[];
  artifacts: Artifact[]; status: RunStatus; seq: number; agent: string | null;
  pending: PendingAction | null; approvalReady: boolean; modeLocked: boolean;
  provider: string | null; usage: string | null; error: string | null; stream: string;
}
export function newThread(id: string): LiveThread {
  return { thread_id: id, title: 'New session', mode: 'local_only', active_skills: [], messages: [], artifacts: [],
    status: 'idle', seq: 0, agent: null, pending: null, approvalReady: false, modeLocked: false,
    provider: null, usage: null, error: null, stream: '' }
}
function title(text: string): string { return text.length > 45 ? text.slice(0,45) + '…' : text }
export function runStarted(thread: LiveThread, prompt: string): LiveThread {
  return {...thread, title: thread.messages.length ? thread.title : title(prompt), modeLocked: true,
    status: 'running', agent: null, pending: null, approvalReady: false, error: null, stream: '',
    messages: [...thread.messages, {id: `user-${thread.messages.length}-${thread.seq}`, role: 'user', text: prompt}] }
}
export function restore(thread: LiveThread, snapshot: Snapshot): LiveThread {
  if (snapshot.thread_id !== thread.thread_id || snapshot.seq_id < thread.seq) return thread
  return {...thread, mode: snapshot.mode, modeLocked: true, active_skills: snapshot.active_skills, status: snapshot.status,
    messages: snapshot.messages, artifacts: snapshot.artifacts, seq: snapshot.seq_id,
    title: title(snapshot.messages.find(m => m.role === 'user')?.text || thread.title),
    agent: snapshot.current_agent, pending: snapshot.pending_action, approvalReady: false,
    error: snapshot.status === 'error' ? 'Run failed. See agent state.' : null, stream: '' }
}
export function onEvent(thread: LiveThread, ev: ServerEvent): LiveThread {
  if (ev.thread_id !== thread.thread_id || ev.seq_id <= thread.seq) return thread
  const next = {...thread, seq: ev.seq_id}
  const p = ev.payload
  switch (ev.event_type) {
    case 'node_start': return {...next, status: 'running', agent: typeof p.agent === 'string' ? p.agent : null, pending: null, approvalReady: false}
    case 'token_stream': return typeof p.text === 'string' ? {...next, stream: thread.stream + p.text} : next
    case 'artifact_created': {
      const a = artifact(p.artifact)
      return a ? {...next, artifacts: [...thread.artifacts.filter(x => x.rel_path !== a.rel_path), a]} : next
    }
    case 'hitl_required': {
      const action = pending(p.pending_action)
      return action ? {...next, status: 'awaiting_approval', pending: action, approvalReady: false} : next
    }
    case 'model_switched': return {...next, provider: typeof p.model === 'string' ? p.model : null}
    case 'usage_update': return {...next, usage: typeof p.total_tokens === 'number' && Number.isSafeInteger(p.total_tokens) ? `${p.total_tokens} tokens` : null}
    case 'error': return {...next, status: 'error', error: 'The backend could not confirm the action. Reconnect or restore state before retrying.', pending: null, approvalReady: false, stream: ''}
    case 'cancelled': return {...next, status: 'cancelled', pending: null, approvalReady: false, stream: ''}
    case 'done': {
      // A checkpoint can already contain the final assistant answer if captured
      // concurrently with its token_stream notification.
      const last = thread.messages.at(-1)
      const duplicate = last?.role === 'assistant' && last.text === thread.stream
      return {...next, status: p.status === 'rejected' ? 'rejected' : 'completed', pending:null, approvalReady:false,
        stream: '', messages: thread.stream && !duplicate
          ? [...thread.messages,{id:`event-${ev.seq_id}`,role:'assistant',text:thread.stream}] : thread.messages}
    }
  }
}
