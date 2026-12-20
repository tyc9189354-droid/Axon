import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { Thread } from '../../stores/threadModel.ts'

const EXAMPLES = [
  { name: 'Read a document', prompt: 'Summarize a document into a structured brief.' },
  { name: 'Work on a project', prompt: 'Plan a small coding task and identify tests.' },
  { name: 'Explain an architecture', prompt: 'Outline the components of a local-first application.' },
]

type Props = { thread: Thread; onSubmit: (input: string) => void }

export function Chat({ thread, onSubmit }: Props) {
  const [draft, setDraft] = useState('')
  const endRef = useRef<HTMLDivElement>(null)
  const hasMessages = thread.messages.length > 0
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'nearest' }) }, [thread.messages])

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!draft.trim()) return
    onSubmit(draft)
    setDraft('')
  }

  return (
    <section className="chat-column" aria-label="Conversation">
      <header className="conversation-header">
        <span className="eyebrow">Workspace / Session</span>
        <h1>{thread.title}</h1>
      </header>
      <div className="chat-body">
        {!hasMessages ? (
          <div className="empty-state">
            <div className="studio-emblem" aria-hidden="true"><i/><i/><i/></div>
            <h2>What are we working on?</h2>
            <p>Plan, read, and build with specialized agents. Explore the workflow in this offline interface preview.</p>
            <div className="examples">
              {EXAMPLES.map(({ name, prompt }) => (
                <button type="button" key={name} onClick={() => setDraft(prompt)}>
                  <span>{name}</span><span aria-hidden="true">↗</span>
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="message-list" aria-live="polite">
            {thread.messages.map((message) => (
              <article className={`message message-${message.role}`} key={message.id}>
                <div className="message-meta">
                  <span className="avatar" aria-hidden="true">{message.role === 'user' ? 'Y' : 'A'}</span>
                  <strong>{message.role === 'user' ? 'You' : 'Axon preview'}</strong>
                  {message.role === 'assistant' && <span className="mini-tag">Mock response</span>}
                </div>
                <p>{message.text}</p>
              </article>
            ))}
            <div ref={endRef}/>
          </div>
        )}
      </div>
      <form className="composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="prompt">Describe a task</label>
        <textarea id="prompt" value={draft} onChange={e => setDraft(e.target.value)}
          placeholder="Describe a task to preview…" rows={3} maxLength={4000}/>
        <div className="composer-footer">
          <span>Local preview · no model calls</span>
          <button className="primary-button" type="submit" disabled={!draft.trim()}>
            Preview send <span aria-hidden="true">↑</span>
          </button>
        </div>
      </form>
      <p className="conversation-note">Preview sessions are held in memory and reset when Axon reloads.</p>
    </section>
  )
}
