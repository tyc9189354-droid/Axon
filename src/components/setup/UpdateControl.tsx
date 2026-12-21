import { useCallback, useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { client, useStudio } from '../../stores/studioStore'
import { useI18n } from '../../i18n/LanguageProvider'
import type { ReleaseStatus } from '../../api/nativeRequests'

type NativeStatus = {enabled:boolean;version:string|null}
type Status = {kind:'signed';version:string|null} | {kind:'preview';release:ReleaseStatus} | {kind:'error'|'disconnected'}
const AUTO_KEY='axon.autoCheckUpdates.v1'
const INTERVAL=6*60*60*1000

/** Only the trusted desktop main window mounts this. Never installs an unsigned preview. */
export default function UpdateControl({connected}:{connected:boolean}){
  const {t}=useI18n()
  const [status,setStatus]=useState<Status|null>(null)
  const [checking,setChecking]=useState(false)
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [show,setShow]=useState(false)
  const [auto,setAuto]=useState(()=>{try{return localStorage.getItem(AUTO_KEY)!=='false'}catch{return true}})
  const dialog=useRef<HTMLDialogElement>(null)
  const inFlight=useRef(false)
  const active=useStudio(s=>Object.values(s.threads).some(t=>['running','awaiting_approval'].includes(t.status)))
  useEffect(()=>{try{localStorage.setItem(AUTO_KEY,String(auto))}catch{/* optional storage */}},[auto])
  useEffect(()=>{
    if(show&&!dialog.current?.open)dialog.current?.showModal()
    else if(!show&&dialog.current?.open)dialog.current.close()
  },[show])
  const check=useCallback(async()=>{
    if(inFlight.current||busy)return
    inFlight.current=true;setChecking(true);setNotice('')
    try{
      const value=await invoke<NativeStatus>('check_update')
      if(typeof value?.enabled!=='boolean'||(value.version!==null&&typeof value.version!=='string'))throw Error('Invalid updater status')
      if(value.enabled)setStatus({kind:'signed',version:value.version})
      else if(!connected)setStatus({kind:'disconnected'})
      else {
        const release=await client.releaseStatus()
        if(!release)throw Error('Missing release status')
        setStatus({kind:'preview',release})
      }
    }catch{setStatus({kind:'error'})}
    finally{inFlight.current=false;setChecking(false)}
  },[connected,busy])
  useEffect(()=>{
    if(!auto)return
    const first=setTimeout(()=>void check(),1500)
    const repeat=setInterval(()=>void check(),INTERVAL)
    return()=>{clearTimeout(first);clearInterval(repeat)}
  },[auto,check])
  async function install(){
    if(status?.kind!=='signed'||!status.version||busy||active||checking)return
    const version=status.version
    if(!window.confirm(t('Install verified Axon {version}? Axon will restart. Your saved workspace and SSH setup will be kept.',{version})))return
    setBusy(true);setNotice('')
    try{await invoke('install_update',{version})}
    catch{setNotice('Update failed. Restart Axon to retry; saved workspace is preserved.');setBusy(false)}
  }
  async function openRelease(){
    if(!connected||busy||checking)return
    try{await client.openRelease()}catch{setNotice('Could not open the release page.')}
  }
  const signed=status?.kind==='signed'?status.version:null
  const preview=status?.kind==='preview'&&status.release.state==='available'?status.release.tag:null
  const summary=signed?t('Signed Axon {version} is available.',{version:signed}):preview?t('Preview {version} is available.',{version:preview}):status?.kind==='error'||(status?.kind==='preview'&&status.release.state==='unavailable')?t('Update check unavailable. Try again later.'):status?.kind==='disconnected'?t('Connect the local backend to check preview releases.'):status?.kind==='preview'&&status.release.state==='disabled'?t('Release checks are unavailable in this build.'):status?t('You are up to date.'):''
  return <div className="update-control">
    <button type="button" className={signed||preview?'primary-button':'secondary-button'} onClick={()=>setShow(true)} aria-label={t('Updates')}>{t(signed||preview?'New release':'Updates')}</button>
    <dialog ref={dialog} className="ssh-dialog update-dialog" aria-label={t('Updates')} onCancel={e=>{e.preventDefault();if(!busy)setShow(false)}}>
      <header className="ssh-header"><h1>{t('Updates')}</h1><button className="secondary-button" disabled={busy} onClick={()=>setShow(false)}>{t('Close')}</button></header>
      <div className="ssh-body">
        <label className="update-preference"><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)} disabled={busy}/>{t('Automatically check for updates')}</label>
        <p role="status">{checking?t('Checking…'):summary}</p>
        {preview&&<p>{t('This preview does not support verified automatic installation. Download the installer from the official release page.')}</p>}
        {!busy&&<div className="action-buttons">
          <button className="secondary-button" disabled={checking} onClick={()=>void check()}>{t('Check for updates')}</button>
          {preview&&<button className="primary-button" disabled={!connected||checking||active} onClick={()=>void openRelease()}>{t('Open official GitHub release')}</button>}
          {signed&&<button className="primary-button" disabled={checking||active} onClick={()=>void install()}>{t('Install update')}</button>}
        </div>}
        {active&&(signed||preview)&&<p>{t('Finish active tasks first.')}</p>}
        {busy&&<><p role="status">{t('Downloading and verifying Axon update. Please wait.')}</p><p>{t('Axon will restart after installation.')}</p></>}
        {notice&&<p role="alert">{t(notice)}</p>}
      </div>
    </dialog>
  </div>
}
