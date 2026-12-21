import { useTranslation, useDocumentLocale } from "./i18n/index.ts"
import { useEffect, useState, type FormEvent } from 'react'
import { invoke, isTauri } from '@tauri-apps/api/core'
import { Chat } from './components/chat/Chat'
import { AgentPanel } from './components/agents/AgentPanel'
import { useStudio } from './stores/studioStore'
import { MODES, type RunMode } from './stores/threadModel.ts'
import SSHOnboarding from './components/setup/SSHOnboarding.tsx'
import GitHubSync from './components/setup/GitHubSync'
import UpdateControl from './components/setup/UpdateControl.tsx'
import ModelSettings from './components/setup/ModelSettings'

const MODE_LABELS: Record<RunMode,string>={hybrid:'Hybrid',gemini_only:'Gemini only',local_only:'Local only'}
const LABEL={connected:'Connected',disconnected:'Disconnected',connecting:'Connecting…',reconnecting:'Reconnecting…',error:'Connection unavailable'}

function ConnectionPanel(){
  const {t}=useTranslation()
  const s=useStudio()
  const [base,setBase]=useState('http://127.0.0.1:8000')
  const [token,setToken]=useState('')
  const [notice,setNotice]=useState('')
  const desktop=isTauri()
  useEffect(()=>{
    if(!desktop)return
    let active=true
    let timer:ReturnType<typeof setTimeout>|undefined
    let attempts=0
    async function connect(){
      try{
        const cfg=await invoke<{base_url:string;session_token:string}>('backend_connection')
        if(active) await useStudio.getState().connect(cfg.base_url,cfg.session_token)
      }catch(e){
        if(!active)return
        if(typeof e==='string' && e==='Backend starting.' && attempts++<55) timer=setTimeout(()=>void connect(),500)
        else setNotice('Desktop backend is not ready. Verify the prepared backend, then retry.')
      }
    }
    void connect()
    return()=>{active=false;clearTimeout(timer)}
  },[desktop])
  async function connect(event:FormEvent){
    event.preventDefault();setNotice('')
    try{
      if(desktop){const cfg=await invoke<{base_url:string;session_token:string}>('backend_connection');await s.connect(cfg.base_url,cfg.session_token)}
      else await s.connect(base,token)
      setToken('')
    }catch{setNotice('Connection unavailable. Use a valid local backend address and session token.')}
  }
  return <form className="connection-panel" onSubmit={connect}>
    <div><strong>{t(desktop?'Desktop sidecar':'Local backend')}</strong><small>{t(s.linkNote||'Connect only to your local Axon service.')}</small></div>
    {!desktop && <><label>{t("Backend address")}<input value={base} onChange={e=>setBase(e.target.value)} autoComplete="off" disabled={s.link==='connected'}/></label>
      <label>{t("Session token")}<input type="password" value={token} onChange={e=>setToken(e.target.value)} autoComplete="off" disabled={s.link==='connected'}/></label></>}
    <div className="action-buttons">
      {s.link==='connected'?<button className="secondary-button" type="button" onClick={s.disconnect}>{t("Disconnect")}</button>:<button type="submit" className="primary-button" disabled={['connecting','reconnecting'].includes(s.link)||(!desktop&&!token)}>{t("Connect")}</button>}
      {s.link==='error'&&<button type="button" className="secondary-button" onClick={s.reconnect}>{t("Reconnect")}</button>}
    </div>
    {notice&&<p className="notice" role="alert">{t(notice)}</p>}
  </form>
}

export default function App(){
  const {t,preference,setPreference}=useTranslation()
  useDocumentLocale()
  const s=useStudio()
  const active=s.threads[s.activeThreadId]
  const [resumeId,setResumeId]=useState('')
  const [resumeError,setResumeError]=useState('')
  const [connectionVisible,setConnectionVisible]=useState(false)
  if(!active)return <main>{t("Session unavailable. Reload to start again.")}</main>
  const connected=s.link==='connected'
  return <div className="app-shell">
    <header className="topbar">
      <div className="brand"><div className="brand-mark" aria-hidden="true"><span>A</span></div><span>Axon <span className="brand-secondary">{t("Studio")}</span></span></div>
      <button type="button" className="topbar-status status-button" onClick={()=>setConnectionVisible(!connectionVisible)} aria-expanded={!connected||connectionVisible}>
        <span className={`state-dot ${connected?'online':''}`}/>{t(LABEL[s.link])}
      </button>
      <div className="mode-control">{isTauri()&&<><SSHOnboarding connected={connected}/><GitHubSync connected={connected}/><ModelSettings connected={connected}/><UpdateControl/></>}<label htmlFor="mode">{t("Run mode")}</label><select id="mode" value={active.mode} disabled={active.modeLocked}
        onChange={e=>s.setSessionMode(active.thread_id,e.target.value as RunMode)}>{MODES.map(m=><option key={m} value={m}>{t(MODE_LABELS[m])}</option>)}</select></div>
      <div className="locale-control"><label htmlFor="language">{t('Language')}</label>
        <select id="language" value={preference} aria-label={t('Language')} onChange={e=>{const v=e.target.value;if(v==='system'||v==='en'||v==='zh-TW')setPreference(v)}}>
          <option value="system">{t('System default')}</option><option value="en" lang="en">English</option><option value="zh-TW" lang="zh-TW">繁體中文</option>
        </select>
      </div>
    </header>
    <div hidden={connected&&!connectionVisible}><ConnectionPanel/></div>
    <div className="studio-layout">
      <aside className="sidebar" aria-label={t("Workspace sessions")}>
        <div className="workspace-label">{t("Workspace")}</div>
        <button type="button" className="new-session" onClick={s.newSession}><span aria-hidden="true">+</span> {t("New session")}</button>
        <nav aria-label={t("Sessions")}><div className="sidebar-title">{t("Sessions")}</div>
          {Object.values(s.threads).reverse().map(thread=><button key={thread.thread_id} type="button" className={`session-button ${thread.thread_id===active.thread_id?'selected':''}`}
            aria-current={thread.thread_id===active.thread_id?'page':undefined} onClick={()=>s.selectSession(thread.thread_id)}><span aria-hidden="true">◇</span><span className="truncate">{thread.title==='New session'&&!thread.messages.length?t(thread.title):thread.title}</span></button>)}
        </nav>
        <form className="restore-form" onSubmit={e=>{e.preventDefault();if(s.restoreSession(resumeId.trim())){setResumeError('');setResumeId('')}else setResumeError('Enter a valid thread UUID while connected.')}}>
          <label htmlFor="resume-id">{t("Thread ID to restore")}</label><input id="resume-id" value={resumeId} onChange={e=>setResumeId(e.target.value)} placeholder={t("Existing UUID")} maxLength={36}/>
          <button className="secondary-button" disabled={!connected||!resumeId.trim()}>{t("Restore session")}</button>{resumeError&&<small role="alert">{t(resumeError)}</small>}
        </form>
        <div className="local-notice"><span className={`state-dot ${connected?'online':''}`}/>{t(connected?'Authenticated local backend':'No model calls while disconnected')}</div>
      </aside>
      <main className="workspace"><Chat key={active.thread_id} thread={active} link={s.link} skills={s.skills}
        onSubmit={(p,a)=>s.submit(active.thread_id,p,a)} onDecide={(action,decision)=>s.decide(active.thread_id,action,decision)} onCancel={()=>s.cancel(active.thread_id)}/></main>
      <AgentPanel key={active.thread_id+":"+s.link} thread={active} skills={s.skills} connected={connected} onToggle={(id,enabled)=>s.toggleSkill(active.thread_id,id,enabled)}/>
    </div>
    <footer className="statusbar"><span>{t("Axon Studio · Live workspace")}</span><span>{t(active.modeLocked?'Mode fixed for this thread · New session to change':'Select mode before sending a task')}</span></footer>
  </div>
}
