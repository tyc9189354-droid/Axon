import { useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { useStudio } from '../../stores/studioStore'

type Status = {enabled:boolean;version:string|null}

/** Only the trusted desktop main window mounts this. */
export default function UpdateControl(){
  const [update,setUpdate]=useState<Status|null>(null)
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const dialog=useRef<HTMLDialogElement>(null)
  useEffect(()=>{
    if(busy&&!dialog.current?.open)dialog.current?.showModal()
    else if(!busy&&dialog.current?.open)dialog.current.close()
  },[busy])
  const active=useStudio(s=>Object.values(s.threads).some(t=>['running','awaiting_approval'].includes(t.status)))
  useEffect(()=>{
    let live=true
    void invoke<Status>('check_update').then(value=>{if(live)setUpdate(value)}).catch(()=>{})
    return()=>{live=false}
  },[])
  async function install(){
    if(!update?.enabled||!update.version||busy||active)return
    if(!window.confirm(`Install verified Axon ${update.version}? Axon will restart. Your saved workspace and SSH setup will be kept.`))return
    setBusy(true);setNotice('')
    try{await invoke('install_update',{version:update.version})}
    catch{setNotice('Update failed. Restart Axon to retry; saved workspace is preserved.');setBusy(false)}
  }
  if(!update?.enabled||!update.version)return null
  return <div className="update-control">
    <button className="secondary-button" disabled={active||busy} onClick={()=>void install()}>{busy?'Updating…':`Update ${update.version}`}</button>
    {active&&<small>Finish active tasks first.</small>}
    {notice&&<small role="alert">{notice}</small>}
    <dialog ref={dialog} onCancel={e=>e.preventDefault()}><p>Downloading and verifying Axon update. Please wait.</p><p>Axon will restart after installation.</p></dialog>
  </div>
}
