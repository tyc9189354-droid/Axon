import { Chat } from './components/chat/Chat'
import { AgentPanel } from './components/agents/AgentPanel'
import { useStudio } from './stores/studioStore'
import { MODES, type RunMode } from './stores/threadModel.ts'

const MODE_LABELS: Record<RunMode, string> = {
  hybrid: 'Hybrid',
  gemini_only: 'Gemini only',
  local_only: 'Local only',
}

export default function App() {
  const { threads, activeThreadId, newSession, selectSession, setSessionMode, toggleMedia, submitPreview } = useStudio()
  const activeThread = threads[activeThreadId]
  if (!activeThread) return <main>Session unavailable. Reload to start again.</main>
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-mark" aria-hidden="true"><span>A</span></div>
          <span>Axon <span className="brand-secondary">Studio</span></span>
        </div>
        <div className="topbar-status"><span className="state-dot"/> Offline preview</div>
        <div className="mode-control">
          <label htmlFor="mode">Run mode</label>
          <select id="mode" value={activeThread.mode}
            onChange={e => setSessionMode(activeThreadId, e.target.value as RunMode)}>
            {MODES.map(mode => <option value={mode} key={mode}>{MODE_LABELS[mode]}</option>)}
          </select>
        </div>
      </header>
      <div className="studio-layout">
        <aside className="sidebar" aria-label="Workspace sessions">
          <div className="workspace-label">Workspace</div>
          <button className="new-session" onClick={newSession} type="button"><span aria-hidden="true">+</span> New session</button>
          <nav aria-label="Sessions">
            <div className="sidebar-title">Sessions</div>
            {Object.values(threads).reverse().map(thread => (
              <button key={thread.thread_id} type="button"
                className={`session-button ${thread.thread_id === activeThreadId ? 'selected' : ''}`}
                aria-current={thread.thread_id === activeThreadId ? 'page' : undefined}
                onClick={() => selectSession(thread.thread_id)}>
                <span aria-hidden="true">◇</span><span className="truncate">{thread.title}</span>
              </button>
            ))}
          </nav>
          <div className="local-notice"><span className="state-dot"/> Local preview only</div>
        </aside>
        <main className="workspace">
          <Chat key={activeThreadId} thread={activeThread} onSubmit={input => submitPreview(activeThreadId, input)}/>
        </main>
        <AgentPanel thread={activeThread} onToggleMedia={enabled => toggleMedia(activeThreadId, enabled)}/>
      </div>
      <footer className="statusbar">
        <span>Phase 1 · UI foundation</span>
        <span>Provider not connected <span aria-hidden="true">·</span> No API calls</span>
      </footer>
    </div>
  )
}
