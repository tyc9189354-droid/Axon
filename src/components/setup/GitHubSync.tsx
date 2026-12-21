import { useTranslation } from "../../i18n/index.ts"
import {useState, useRef, useEffect} from 'react'
import {client, useStudio} from '../../stores/studioStore'
import {asRecord,parseGitHubStatus,parseGitHubPlan,type GitHubAction,type GitHubPlan} from '../../api/github'

export default function GitHubSync({connected}:{connected:boolean}){
  const {t}=useTranslation()
  const [open,setOpen]=useState(false),[busy,setBusy]=useState(false)
  const [login,setLogin]=useState<string|null>(null),[clientId,setClientId]=useState(import.meta.env.VITE_AXON_GITHUB_CLIENT_ID||'')
  const [code,setCode]=useState(''),[notice,setNotice]=useState('')
  const [owner,setOwner]=useState(''),[repo,setRepo]=useState(''),[branch,setBranch]=useState('main')
  const [paths,setPaths]=useState(''),[message,setMessage]=useState(''),[files,setFiles]=useState<string[]>([])
  const [workspace,setWorkspace]=useState(''),[plan,setPlan]=useState<GitHubPlan|null>(null)
  const dialog=useRef<HTMLDialogElement>(null)
  const active=useStudio(s=>Object.values(s.threads).some(t=>['running','awaiting_approval'].includes(t.status)))
  useEffect(()=>{if(open&&!dialog.current?.open)dialog.current?.showModal();else if(!open&&dialog.current?.open)dialog.current.close()},[open])
  useEffect(()=>{if(!connected){setOpen(false);setPlan(null);setCode('');setLogin(null);setFiles([])}},[connected])
  async function run(action:GitHubAction, success:(r:unknown)=>void){
    if(busy||!connected)return
    setBusy(true);setNotice('')
    try{success(await client.githubAction(action))}
    catch(e){setNotice(e instanceof Error?e.message:'GitHub request failed')}
    finally{setBusy(false)}
  }
  function status(value:unknown){const d=parseGitHubStatus(value);setLogin(d.login);if(d.connected)setCode('')}
  function show(){setOpen(true);void run({action:'status'},status)}
  function context(){return {owner:owner.trim(),repository:repo.trim(),branch:branch.trim()}}
  function prepare(direction:'pull'|'push'){
    if(active)return
    setPlan(null)
    void run({action:'prepare',...context(),direction,paths:paths.split('\n').map(s=>s.trim()).filter(Boolean),message:direction==='push'?message.trim():''},r=>setPlan(parseGitHubPlan(r)))
  }
  function apply(){
    if(!plan||active||busy)return
    const exact=plan
    setPlan(null)
    void run({action:'apply',approval:exact.id},r=>{
      const d=asRecord(r)
      setNotice(typeof d.commit==='string'?'GitHub commit: '+d.commit:typeof d.workspace==='string'?'Files downloaded to '+d.workspace:'Transfer completed')
    })
  }
  return <>
    <button className="secondary-button" disabled={!connected} onClick={show}>GitHub</button>
    <dialog ref={dialog} aria-label={t("GitHub repository sync")} className="ssh-dialog" onCancel={e=>{if(busy)e.preventDefault();else setOpen(false)}}>
      <div className="ssh-header"><h1>{t("GitHub repository sync")}</h1><button className="secondary-button" disabled={busy} onClick={()=>setOpen(false)}>{t("Close")}</button></div>
      <div className="ssh-body">
      {!login?<section className="ssh-section">
        <label>{t("GitHub App public Client ID")}<input value={clientId} maxLength={128} onChange={e=>setClientId(e.target.value)} placeholder={t("Client ID (not a secret)")} disabled={busy||!!code}/></label>
        {!code?<button className="primary-button" disabled={busy||!clientId.trim()} onClick={()=>void run({action:'start',client_id:clientId.trim()},r=>{const d=asRecord(r);if(typeof d.user_code!=='string')throw Error('Invalid sign-in response');setCode(d.user_code)})}>{t("Connect GitHub")}</button>:<>
          <p>{t("Enter this device code on GitHub, then authorize only your intended repositories.")}</p><code>{code}</code>
          <div className="action-buttons"><button className="secondary-button" disabled={busy} onClick={()=>void run({action:'open_device'},()=>setNotice('Enter the code at github.com/login/device.'))}>{t("Open GitHub")}</button>
          <button className="primary-button" disabled={busy} onClick={()=>void run({action:'poll'},r=>{const d=asRecord(r);if(d.pending){setNotice('Authorization pending. Try again in a few seconds.');return}status(r)})}>{t("Check authorization")}</button>
          <button className="secondary-button" disabled={busy} onClick={()=>void run({action:'disconnect'},r=>{status(r);setCode('')})}>{t("Cancel")}</button></div>
        </>}
        <small>{t("Requires an owner-registered GitHub App with device flow and repository Contents permission. No token is stored in the renderer.")}</small>
        <p>{t("For full Git history, branches, PRs or Actions, connect here, close this panel and use /github in chat. Full Git operations need Git installed; pull requests and Actions use the GitHub API.")}</p>
      </section>:<>
        <section className="ssh-section"><p>{t("Connected as")} <strong>{login}</strong></p><button className="secondary-button" disabled={busy} onClick={()=>void run({action:'disconnect'},r=>{status(r);setPlan(null);setFiles([])})}>{t("Disconnect")}</button></section>
        <section className="ssh-section">
          <label>{t("Repository owner")}<input value={owner} onChange={e=>{setOwner(e.target.value);setFiles([]);setPlan(null);setWorkspace('')}} maxLength={39} disabled={busy}/></label>
          <label>{t("Repository")}<input value={repo} onChange={e=>{setRepo(e.target.value);setFiles([]);setPlan(null);setWorkspace('')}} maxLength={100} disabled={busy}/></label>
          <label>{t("Branch")}<input value={branch} onChange={e=>{setBranch(e.target.value);setFiles([]);setPlan(null)}} maxLength={128} disabled={busy}/></label>
          <button className="secondary-button" disabled={busy||!owner.trim()||!repo.trim()||!branch.trim()} onClick={()=>void run({action:'list',...context()},r=>{
            const d=asRecord(r);if(!Array.isArray(d.files)||!d.files.every(p=>typeof p==='string')||typeof d.workspace!=='string')throw Error('Invalid file listing')
            setFiles(d.files);setWorkspace(d.workspace);setPlan(null)
          })}>{t("List repository files")}</button>
          {workspace&&<small>{t('Local project: {workspace}',{workspace})}</small>}
          {files.length>0&&<div style={{maxHeight:180,overflow:'auto'}}>{files.map(p=><div key={p}><button disabled={busy} className="secondary-button" onClick={()=>{setPlan(null);setPaths(old=>{const current=old.split('\n').map(s=>s.trim()).filter(Boolean);return current.includes(p)?old:[...current,p].join('\n')})}}>+</button> {p}</div>)}</div>}
          <label>{t("File paths (one per line, up to 20)")}<textarea rows={5} value={paths} disabled={busy} onChange={e=>{setPaths(e.target.value);setPlan(null)}}/></label>
          <label>{t("Commit message (for upload)")}<input value={message} maxLength={200} disabled={busy} onChange={e=>{setMessage(e.target.value);setPlan(null)}}/></label>
          {active&&<p role="status">{t("Finish active agent tasks before synchronizing files.")}</p>}
          <div className="action-buttons"><button disabled={busy||active||!paths.trim()||!owner.trim()||!repo.trim()} className="secondary-button" onClick={()=>prepare('pull')}>{t("Preview Pull")}</button>
            <button disabled={busy||active||!paths.trim()||!owner.trim()||!repo.trim()||!message.trim()} className="primary-button" onClick={()=>prepare('push')}>{t("Preview Upload")}</button></div>
        </section>
        {plan&&<section className="ssh-section" aria-label={t("Review GitHub transfer")}>
          <h2>{t(plan.direction==='push'?'Confirm commit and upload':'Confirm download')}</h2>
          <p>{plan.repository} · {plan.branch} · {plan.head.slice(0,12)}</p>
          {plan.message&&<p>{plan.message}</p>}
          <ul>{plan.files.map(f=><li key={f.path}>{f.path} — {t(f.change)}, {t('{count} bytes',{count:f.bytes})} · SHA-256 {f.sha256.slice(0,12)}</li>)}</ul>
          <p>{t(plan.direction==='push'?'Only listed files will be committed to the selected branch.':'Files marked overwrite will replace the local copy; no remote or local files are automatically deleted.')}</p>
          <div className="action-buttons"><button className="primary-button" disabled={busy||active} onClick={apply}>{t(plan.direction==='push'?'Confirm Commit & Push':'Confirm Pull')}</button><button className="secondary-button" disabled={busy} onClick={()=>{setPlan(null);void run({action:'discard'},()=>{})}}>{t("Cancel")}</button></div>
        </section>}
      </>}
      {notice&&<p role="status">{notice.startsWith('GitHub commit: ')?t('GitHub commit: {commit}',{commit:notice.slice(15)}):notice.startsWith('Files downloaded to ')?t('Files downloaded to {workspace}',{workspace:notice.slice(20)}):t(notice)}</p>}
      </div>
    </dialog>
  </>
}
