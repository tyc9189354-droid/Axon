import { useCallback, useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { useStudio } from '../../stores/studioStore'
import { useTranslation } from '../../i18n'
import { hasActiveTasks, readAutoCheck, writeAutoCheck } from './updatePreference.ts'

function storage(): Storage | undefined {
  try { return window.localStorage } catch { return undefined }
}

type Status = {enabled:boolean;current_version:string;version:string|null}
type Progress = {phase:'idle'|'downloading'|'verifying'|'installing'|'download_failed'|'install_failed';received:number;total:number|null}
type Notice = ''|'check_failed'|'download_failed'|'install_failed'

/** Only the trusted desktop main window mounts this. Update network and
 * cryptographic decisions remain in Rust; the renderer displays status and
 * requests consent for the exact checked version. */
export default function UpdateControl(){
  const {t}=useTranslation()
  const [status,setStatus]=useState<Status|null>(null)
  const [autoCheck,setAutoCheck]=useState(()=>readAutoCheck(storage()))
  const [preferenceSaved,setPreferenceSaved]=useState(true)
  const [checked,setChecked]=useState(false)
  const [checking,setChecking]=useState(false)
  const [installing,setInstalling]=useState(false)
  const [open,setOpen]=useState(false)
  const [notice,setNotice]=useState<Notice>('')
  const [progress,setProgress]=useState<Progress|null>(null)
  const operation=useRef(false)
  const preference=useRef(autoCheck)
  const startup=useRef(false)
  const dialog=useRef<HTMLDialogElement>(null)
  const active=useStudio(s=>hasActiveTasks(s.threads))
  const restartRequired=notice==='install_failed'
  const check=useCallback(async ()=>{
    if(operation.current)return
    operation.current=true
    setChecking(true)
    setNotice('')
    setChecked(false)
    setStatus(previous=>previous?{...previous,version:null}:null)
    try{
      const result=await invoke<Status>('check_update')
      setStatus(result)
      setChecked(result.enabled)
    }
    catch{setNotice('check_failed')}
    finally{operation.current=false;setChecking(false)}
  },[])
  useEffect(()=>{
    // StrictMode may replay mount effects. Discover the native build once and
    // never contact the release endpoint for unsigned/opted-out installations.
    if(startup.current)return
    startup.current=true
    operation.current=true
    setChecking(true)
    async function start(){
      let shouldCheck=false
      try{
        const result=await invoke<Status>('update_status')
        setStatus(result)
        shouldCheck=result.enabled&&preference.current
      }catch{setNotice('check_failed')}
      finally{operation.current=false;setChecking(false)}
      if(shouldCheck)void check()
    }
    void start()
  },[check])
  function setStartupPreference(value:boolean) {
    preference.current=value
    setAutoCheck(value)
    setPreferenceSaved(writeAutoCheck(storage(),value))
  }
  useEffect(()=>{
    if(open&&!dialog.current?.open)dialog.current?.showModal()
    else if(!open&&dialog.current?.open)dialog.current.close()
  },[open])
  useEffect(()=>{
    if(!installing)return
    let live=true
    let timer:ReturnType<typeof setTimeout>|undefined
    async function poll(){
      try{
        const value=await invoke<Progress>('update_progress')
        if(live)setProgress(value)
      }catch{/* A failed status read does not interrupt the native install. */}
      if(live)timer=setTimeout(()=>void poll(),400)
    }
    void poll()
    return()=>{live=false;clearTimeout(timer)}
  },[installing])
  async function install(){
    if(!status?.enabled||!status.version||operation.current||hasActiveTasks(useStudio.getState().threads)||restartRequired)return
    if(!window.confirm(t(
      'Download and verify Axon {version}? Axon will restart after verification and installation. Your saved workspace and SSH setup will be kept.',
      {version:status.version},'下載並驗證 Axon {version}？驗證及安裝完成後將重新啟動，保留已儲存的工作區及 SSH 設定。'
    )))return
    // Re-read task state after the blocking consent dialog.
    if(hasActiveTasks(useStudio.getState().threads))return
    operation.current=true
    setInstalling(true);setNotice('');setProgress(null)
    try{await invoke('install_update',{version:status.version})}
    catch(error){
      const requiresRestart=error==='Installation failed. Reopen Axon and try again.'||
        error==='Restart Axon before trying another update.'
      setNotice(requiresRestart?'install_failed':'download_failed')
      // Pending native candidates are one-use; a retry needs a new check.
      setStatus(previous=>previous?{...previous,version:null}:null)
      setChecked(false)
      operation.current=false
      setInstalling(false)
    }
  }
  const close=()=>{if(!installing)setOpen(false)}
  const percent=progress?.total&&progress.received<=progress.total
    ?Math.min(100,Math.floor(progress.received/progress.total*100)):undefined
  return <>
    <button type="button" className="secondary-button" aria-live="polite" onClick={()=>setOpen(true)}>
      {status?.version?t('Update available: {version}',{version:status.version},'可更新：{version}'):t('Updates',undefined,'更新')}
    </button>
    <dialog className="ssh-dialog" ref={dialog} aria-label={t('Axon updates',undefined,'Axon 更新')}
      onCancel={event=>{event.preventDefault();close()}}>
      <header className="ssh-header">
        <div><h1>{t('Axon updates',undefined,'Axon 更新')}</h1>
          {status&&<p>{t('Installed version: {version}',{version:status.current_version},'已安裝版本：{version}')}</p>}
        </div>
        <button className="secondary-button" type="button" disabled={installing} onClick={close}>{t('Close',undefined,'關閉')}</button>
      </header>
      <div className="ssh-body" aria-live="polite">
        <section className="ssh-section">
          {checking&&<p>{t('Checking for updates…',undefined,'正在檢查更新…')}</p>}
          {!checking&&status&&!status.enabled&&<p>{t('This is an unsigned preview. Download a signed Axon release manually when available.',undefined,'這是未簽署更新簽章的預覽版。正式簽章版本發布後，請手動下載安裝。')}</p>}
          {!checking&&status?.enabled&&!notice&&!installing&&<p>{status.version
            ?t('A new version is available: {version}',{version:status.version},'已有新版本：{version}')
            :checked?t('Axon is up to date.',undefined,'Axon 已是最新版本。')
            :t('Updates have not been checked yet.',undefined,'尚未檢查更新。')}</p>}
          {status?.enabled&&<>
            <label>
              <input type="checkbox" checked={autoCheck} onChange={e=>setStartupPreference(e.target.checked)}/>{' '}
              {t('Automatically check for updates when Axon starts',undefined,'Axon 啟動時自動檢查更新')}
            </label>
            <p>{t('Available updates are shown here. Installation always requires your confirmation.',undefined,'此處會顯示可用更新，安裝前一律需要您確認。')}</p>
            {!preferenceSaved&&<p role="alert">{t('Update preference could not be saved. The current choice applies to this session.',undefined,'無法儲存更新偏好，目前的選擇僅適用於本次使用。')}</p>}
          </>}
          {active&&<p>{t('Finish active tasks first.',undefined,'請先完成進行中的任務。')}</p>}
          {notice&&<p role="alert">{notice==='check_failed'
            ?t('Cannot check for updates right now. Please retry.',undefined,'目前無法檢查更新，請重試。')
            :notice==='install_failed'
            ?t('Installation failed; the backend has been stopped. Reopen Axon before trying another update. Your data is stored separately.',undefined,'安裝失敗，後端已停止。請重新開啟 Axon 後再更新；使用者資料另行儲存。')
            :t('Update download or verification failed. Check again to retry. Existing user data was not modified.',undefined,'更新下載或驗證失敗，請重新檢查後重試。既有使用者資料未被修改。')}</p>}
          {installing&&<>
            <p>{progress?.phase==='installing'
              ?t('Installing the verified update. Axon will restart.',undefined,'正在安裝已驗證的更新，Axon 將重新啟動。')
              :progress?.phase==='verifying'
              ?t('Verifying the update signature…',undefined,'正在驗證更新簽章…')
              :t('Downloading and verifying Axon update. Please wait.',undefined,'正在下載及驗證 Axon 更新，請稍候。')}</p>
            <progress aria-label={t('Download progress',undefined,'下載進度')} max={100}
              value={progress?.phase==='downloading'?percent:undefined}/>
            {progress?.phase==='downloading'&&percent!==undefined&&<small> {percent}%</small>}
          </>}
        </section>
      </div>
      <footer className="ssh-footer">
        <button className="secondary-button" type="button"
          disabled={checking||installing||restartRequired||status?.enabled===false} onClick={()=>void check()}>
          {t('Check for updates',undefined,'檢查更新')}
        </button>
        <button className="primary-button" type="button"
          disabled={checking||installing||active||restartRequired||!status?.enabled||!status.version}
          onClick={()=>void install()}>
          {installing?t('Updating…',undefined,'更新中…'):t('Install update',undefined,'安裝更新')}
        </button>
      </footer>
    </dialog>
  </>
}
