import { useI18n } from '../../i18n/LanguageProvider.tsx'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { safePath, type PendingAction, type Skill } from '../../api/protocol.ts'
import type { LinkStatus } from '../../api/client.ts'
import type { LiveThread } from '../../stores/liveModel.ts'
import { PendingDiff } from '../editors/ArtifactPreview'
import { prepareMediaRun } from '../../stores/mediaMode.ts'

const EXAMPLES = [
  { name:'Read a document', prompt:'Summarize the attached document into a structured brief.'},
  { name:'Work on a project', prompt:'Plan a small coding task and identify tests.'},
  { name:'Work with GitHub', prompt:'/github Clone owner/repository branch main'},
  { name:'Explain an architecture', prompt:'Outline the components of a local-first application.'},
]
type Props = { thread: LiveThread; link: LinkStatus; skills: Skill[]; onSubmit: (input:string,attachments:string[])=>boolean;
  onDecide:(action:PendingAction,decision:'approve'|'reject')=>boolean; onCancel:()=>boolean }

export function Chat({thread,link,skills,onSubmit,onDecide,onCancel}: Props) {
  const {t:tr}=useI18n()
  const [draft,setDraft]=useState('')
  const [attachments,setAttachments]=useState('')
  const [notice,setNotice]=useState('')
  const [cancelSent,setCancelSent]=useState(false)
  const endRef=useRef<HTMLDivElement>(null)
  const busy = ['running','awaiting_approval'].includes(thread.status)
  const online = link === 'connected'
  useEffect(()=>{endRef.current?.scrollIntoView({block:'nearest'})},[thread.messages,thread.stream])
  useEffect(()=>{if(!busy || !online) setCancelSent(false)},[busy,online])
  function submit(event:FormEvent) {
    event.preventDefault()
    const paths=attachments.split(/\r?\n/).map(p=>p.trim()).filter(Boolean)
    if (paths.length>4 || paths.some(p=>!safePath(p,['documents']))) {setNotice('Enter up to four relative documents/ paths, one per line.');return}
    if (!draft.trim()) return
    const run=prepareMediaRun(thread.active_skills,draft,paths,skills)
    if(!run.ok){setNotice(run.error);return}
    if(onSubmit(draft.trim(),paths)) {setDraft('');setAttachments('');setNotice('')}
    else setNotice('Run not sent. Reconnect or wait for the current action before sending again.')
  }
  function decide(action:PendingAction,decision:'approve'|'reject') {
    if(onDecide(action,decision)) setNotice('Decision sent. Waiting for the backend.')
    else setNotice('Approval is no longer valid on this connection. Reconnect to restore the pending action.')
  }
  return (
    <section className="chat-column" aria-label={tr("Conversation")}>
      <header className="conversation-header">
        <span className="eyebrow">{tr("Workspace / Session")}</span>
        <h1>{thread.title==="New session"?tr("New session"):thread.title}</h1>
        <div className="thread-meta"><code>{thread.thread_id}</code><span>{tr(thread.status.replaceAll('_',' '))}</span></div>
      </header>
      <div className="chat-body">
        {thread.messages.length===0 && !thread.stream ? (
          <div className="empty-state">
            <div className="studio-emblem" aria-hidden="true"><i/><i/><i/></div>
            <h2>{tr("What are we working on?")}</h2>
            <p>{online?tr("Plan, read and build with your connected local backend."):tr("Connect the local backend to start a conversation. No request has been sent.")}</p>
            <div className="examples">{EXAMPLES.map(({name,prompt})=><button type="button" key={name} onClick={()=>setDraft(tr(prompt))}><span>{tr(name)}</span><span aria-hidden="true">↗</span></button>)}</div>
          </div>
        ) : (
          <div className="message-list" aria-live="polite">
            {thread.messages.map(message=><article className={`message message-${message.role}`} key={message.id}>
              <div className="message-meta"><span className="avatar" aria-hidden="true">{message.role==='user'?'Y':'A'}</span><strong>{message.role==='user'?tr("You"):message.role==='system'?tr("System"):'Axon'}</strong></div>
              <p>{message.text}</p>
            </article>)}
            {thread.stream && <article className="message message-assistant"><strong>Axon</strong><p>{thread.stream}</p></article>}
            <div ref={endRef}/>
          </div>
        )}
      </div>
      {thread.pending && <section className="approval-panel" aria-label={tr("Pending action")}>
        <h2>{tr("Action requires approval")}</h2>
        {thread.pending.kind==='media_cloud_generation'?<p>{tr("Paid cloud media generation may incur charges and sends the exact prompt below to the configured cloud provider. Approve only if you consent to both.")}</p>:<p>{tr("Review the exact backend-proposed action before approving. This includes the target and proposed content.")}</p>}
        {thread.pending.kind==='github_operation'&&<p>{tr("GitHub operations may change the local workspace or remote repository. Rerunning Actions can consume your GitHub Actions allowance. Review the repo, branch, operation and exact changes.")}</p>}
        <pre>{JSON.stringify(thread.pending,null,2)}</pre>
        <PendingDiff key={thread.pending.action_id} action={thread.pending} connected={online}/>
        {!thread.approvalReady && <p role="status">{tr("Waiting for the backend to offer this action on the current connection. Reconnect if needed.")}</p>}
        <div className="action-buttons">
          <button type="button" className="secondary-button" disabled={!online||!thread.approvalReady} onClick={()=>decide(thread.pending!,'reject')}>{tr("Reject action")}</button>
          <button type="button" className="primary-button" disabled={!online||!thread.approvalReady} onClick={()=>decide(thread.pending!,'approve')}>{tr("Approve action")}</button>
        </div>
      </section>}
      {thread.error && <p role="alert" className="notice">{tr(thread.error)}</p>}
      {notice && <p role="status" className="notice">{tr(notice)}</p>}
      <form className="composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="prompt">{tr("Describe a task")}</label>
        <textarea id="prompt" value={draft} onChange={e=>setDraft(e.target.value)} placeholder={tr("Describe a task…")} rows={3} maxLength={8000}/>
        {skills.some(s=>s.id==='media'&&s.dependencies_ready)&&<p className="conversation-note">{thread.active_skills.includes('media')?tr("Media is enabled for this session; turn it off in On-demand skills to return to ordinary tasks."):tr("Use /media followed by a prompt, or enable Media in On-demand skills.")}</p>}
        {skills.some(s=>s.id==='github'&&s.dependencies_ready)&&<p className="conversation-note">{tr("Connect in GitHub, then use /github with a repository and task. Review each operation; turn GitHub off in On-demand skills for ordinary chat.")}</p>}
        <label htmlFor="attachments" className="attachment-label">{tr("Document attachment paths (optional)")}</label>
        <textarea id="attachments" className="attachment-input" value={attachments} onChange={e=>setAttachments(e.target.value)} rows={1} maxLength={4100} placeholder="documents/notes.pdf" />
        <div className="composer-footer">
          <span>{thread.mode==='local_only'?tr("Local only · no cloud calls"):tr("Cloud-capable mode · explicit authorization")}</span>
          <div className="action-buttons">
            {busy && <button className="secondary-button" type="button" disabled={!online||cancelSent} onClick={()=>{if(onCancel()){setCancelSent(true);setNotice('Cancellation requested. Waiting for confirmation.')}}}>{tr("Cancel run")}</button>}
            <button className="primary-button" type="submit" disabled={!online||busy||!draft.trim()}>{tr("Send")}</button>
          </div>
        </div>
      </form>
      <p className="conversation-note">{tr("Files are referenced by workspace-relative paths. Session credentials remain in memory.")}</p>
    </section>
  )
}
