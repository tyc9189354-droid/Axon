// Phase 1 mock state, deliberately independent from transports and providers.
export const MODES = ['hybrid', 'gemini_only', 'local_only'] as const
export type RunMode = (typeof MODES)[number]

export type MockMessage = {
  id: string
  role: 'user' | 'assistant'
  text: string
}
export type Thread = {
  thread_id: string
  title: string
  mode: RunMode
  active_skills: string[]
  messages: MockMessage[]
}
export type StudioState = {
  threads: Record<string, Thread>
  activeThreadId: string
}

const mediaSkill = 'media'

function newThread(id: string): Thread {
  return { thread_id: id, title: 'New session', mode: 'local_only', active_skills: [], messages: [] }
}

export function initialStudio(id: string): StudioState {
  return { threads: { [id]: newThread(id) }, activeThreadId: id }
}

export function addThread(state: StudioState, id: string): StudioState {
  if (state.threads[id]) return state
  return { ...state, threads: { ...state.threads, [id]: newThread(id) }, activeThreadId: id }
}

export function selectThread(state: StudioState, id: string): StudioState {
  return state.threads[id] ? { ...state, activeThreadId: id } : state
}

function updateThread(state: StudioState, id: string, update: (thread: Thread) => Thread): StudioState {
  const thread = state.threads[id]
  if (!thread) return state
  const changed = update(thread)
  if (changed === thread) return state
  return { ...state, threads: { ...state.threads, [id]: changed } }
}

export function setMode(state: StudioState, id: string, mode: RunMode): StudioState {
  if (!MODES.includes(mode)) return state
  return updateThread(state, id, (thread) => ({ ...thread, mode }))
}

export function setMediaEnabled(state: StudioState, id: string, enabled: boolean): StudioState {
  return updateThread(state, id, (thread) => ({
    ...thread,
    active_skills: enabled ? [mediaSkill] : [],
  }))
}

export function appendMockExchange(
  state: StudioState, id: string, input: string, userId: string, responseId: string,
): StudioState {
  const prompt = input.trim()
  if (!prompt) return state
  return updateThread(state, id, (thread) => {
    const title = thread.messages.length === 0
      ? prompt.slice(0, 45) + (prompt.length > 45 ? '…' : '')
      : thread.title
    return {
      ...thread,
      title,
      messages: [...thread.messages,
        { id: userId, role: 'user', text: prompt },
        {
          id: responseId, role: 'assistant',
          text: 'Your request has been captured in this preview session. Agent routing, model responses, and artifact generation are not connected yet. No request was sent to a model or server.',
        },
      ],
    }
  })
}
