import { useEffect, useRef, useState, type FormEvent } from 'react'
import { client, useStudio } from '../../stores/studioStore'
import { useTranslation } from '../../i18n'
import type { ModelSettings as Status, ModelSettingsChange, LocalService } from '../../api/modelSettings'

/** Native-only configuration; no token or key is persisted by the renderer. */
export default function ModelSettings({ connected }: { connected: boolean }) {
  const {t}=useTranslation()
  const [open,setOpen]=useState(false), [busy,setBusy]=useState(false)
  const [state,setState]=useState<Status|null>(null), [notice,setNotice]=useState('')
  const [base,setBase]=useState(''), [model,setModel]=useState('')
  const [gemini,setGemini]=useState(''), [escalation,setEscalation]=useState('')
  const [localKey,setLocalKey]=useState(''), [cloudKey,setCloudKey]=useState('')
  const [clearLocal,setClearLocal]=useState(false), [clearCloud,setClearCloud]=useState(false)
  const [services,setServices]=useState<LocalService[]>([])
  const dialog=useRef<HTMLDialogElement>(null), pending=useRef<AbortController|null>(null)
  const active=useStudio(s=>Object.values(s.threads).some(x=>['running','awaiting_approval'].includes(x.status)))
  function clearKeys(){setLocalKey('');setCloudKey('');setClearLocal(false);setClearCloud(false)}
  function populate(status:Status){
    setState(status);setBase(status.settings.local_base_url??'');setModel(status.settings.local_model??'')
    setGemini(status.settings.gemini_model);setEscalation(status.settings.gemini_escalation_model);clearKeys()
  }
  function close(){pending.current?.abort();pending.current=null;clearKeys();setOpen(false);setState(null);setNotice('');setServices([]);setBusy(false)}
  useEffect(()=>{
    if(open&&!dialog.current?.open)dialog.current?.showModal()
    else if(!open&&dialog.current?.open)dialog.current.close()
  },[open])
  useEffect(()=>{if(!connected)close()},[connected])
  useEffect(()=>()=>pending.current?.abort(),[])
  async function run<T>(work:(signal:AbortSignal)=>Promise<T>,done:(result:T)=>void){
    if(pending.current||!connected)return
    const controller=new AbortController();pending.current=controller;setBusy(true);setNotice('')
    try {const result=await work(controller.signal);if(!controller.signal.aborted)done(result)}
    catch {if(!controller.signal.aborted){setNotice(t('Model settings request failed. No credentials were returned.',undefined,'模型設定請求失敗，未回傳任何憑證。'));clearKeys()}}
    finally {if(pending.current===controller){pending.current=null;setBusy(false)}}
  }
  function show(){setOpen(true);void run(s=>client.modelSettings(s),populate)}
  function save(e:FormEvent){
    e.preventDefault()
    if(!state?.storage_available||active||busy)return
    if(Boolean(base.trim())!==Boolean(model.trim())){setNotice(t('Enter both a local endpoint and model, or clear both.',undefined,'請同時設定本地端點與模型，或同時清除兩者。'));return}
    const change:ModelSettingsChange={local_base_url:base.trim()||null,local_model:model.trim()||null,gemini_model:gemini.trim(),gemini_escalation_model:escalation.trim()}
    if(clearLocal)change.local_api_key=null;else if(localKey)change.local_api_key=localKey
    if(clearCloud)change.gemini_api_key=null;else if(cloudKey)change.gemini_api_key=cloudKey
    if(!window.confirm(t('Save these model settings? Changes apply after restarting Axon.',undefined,'儲存模型設定？變更將於重新啟動 Axon 後生效。')))return
    clearKeys()
    void run(s=>client.saveModelSettings(change,s),r=>{populate(r);setNotice(t('Settings saved. Restart Axon to apply changes.',undefined,'設定已儲存，重新啟動 Axon 後生效。'))})
  }
  const disabled=busy||active||!state?.storage_available
  return <>
    <button className="secondary-button" disabled={!connected} onClick={show}>{t('Models',undefined,'模型')}</button>
    <dialog ref={dialog} className="ssh-dialog" aria-label={t('Model settings',undefined,'模型設定')} onCancel={e=>{e.preventDefault();if(!busy)close()}}>
      <div className="ssh-header"><h1>{t('Model settings',undefined,'模型設定')}</h1><button className="secondary-button" disabled={busy} onClick={close}>{t('Close',undefined,'關閉')}</button></div>
      <div className="ssh-body">
        <p>{t('Configure Gemini or a trusted local OpenAI-compatible model. No model is downloaded or called by this panel.',undefined,'設定 Gemini 或可信任的本地 OpenAI 相容模型。此面板不會下載或呼叫模型。')}</p>
        {!state&&<button className="secondary-button" disabled={busy} onClick={()=>void run(s=>client.modelSettings(s),populate)}>{t('Load settings',undefined,'讀取設定')}</button>}
        {state&&<form onSubmit={save}>
          {!state.storage_available&&<p role="alert">{t('OS credential storage is unavailable. Existing environment settings remain usable; saving is disabled.',undefined,'作業系統憑證儲存不可用。仍可使用現有環境設定，但無法儲存變更。')}</p>}
          {state.restart_required&&<p role="status">{t('Restart Axon to apply saved settings.',undefined,'重新啟動 Axon 以套用已儲存的設定。')}</p>}
          <section className="ssh-section">
            <h2>{t('Local model',undefined,'本地模型')}</h2>
            <button type="button" className="secondary-button" disabled={busy||active} onClick={()=>void run(s=>client.detectLocalServices(s),setServices)}>{t('Detect local services',undefined,'偵測本地服務')}</button>
            {services.length>0&&<ul>{services.map(s=><li key={s.id}>{s.id} — {s.reachable?t('Port reachable',undefined,'連接埠可達'):t('Not detected',undefined,'未偵測到')} <code>{s.base_url}</code> {s.reachable&&<button type="button" className="secondary-button" disabled={disabled} onClick={()=>setBase(s.base_url)}>{t('Use endpoint',undefined,'使用端點')}</button>}</li>)}</ul>}
            <small>{t('Detection checks fixed loopback TCP ports, not model readiness.',undefined,'偵測僅檢查固定本機 TCP 連接埠，不代表模型已就緒。')}</small>
            <label>{t('Local endpoint',undefined,'本地端點')}<input value={base} onChange={e=>setBase(e.target.value)} placeholder="http://127.0.0.1:11434/v1" maxLength={256} disabled={disabled}/></label>
            <label>{t('Local model name',undefined,'本地模型名稱')}<input value={model} onChange={e=>setModel(e.target.value)} maxLength={128} disabled={disabled}/></label>
            <label>{t('Local API key (optional)',undefined,'本地 API 金鑰（選填）')}<input type="password" autoComplete="off" value={localKey} onChange={e=>setLocalKey(e.target.value)} disabled={disabled||clearLocal} maxLength={384}/></label>
            <small>{state.settings.local_api_key_configured?t('Key configured; blank keeps it unless the endpoint changes.',undefined,'已設定金鑰；留白將保留，變更端點時除外。'):t('No key configured',undefined,'尚未設定金鑰')}</small>
            <label><input type="checkbox" checked={clearLocal} disabled={disabled} onChange={e=>{setClearLocal(e.target.checked);setLocalKey('')}}/>{t('Remove saved local API key',undefined,'移除已儲存的本地 API 金鑰')}</label>
          </section>
          <section className="ssh-section">
            <h2>Gemini</h2>
            <label>{t('Routing model',undefined,'路由模型')}<input required value={gemini} onChange={e=>setGemini(e.target.value)} maxLength={128} disabled={disabled}/></label>
            <label>{t('Escalation model',undefined,'升級處理模型')}<input required value={escalation} onChange={e=>setEscalation(e.target.value)} maxLength={128} disabled={disabled}/></label>
            <label>{t('Gemini API key',undefined,'Gemini API 金鑰')}<input type="password" autoComplete="off" value={cloudKey} onChange={e=>setCloudKey(e.target.value)} maxLength={384} disabled={disabled||clearCloud}/></label>
            <small>{state.settings.gemini_api_key_configured?t('Key configured; blank keeps it.',undefined,'已設定金鑰；留白將保留。'):t('No key configured',undefined,'尚未設定金鑰')}</small>
            <label><input type="checkbox" checked={clearCloud} disabled={disabled} onChange={e=>{setClearCloud(e.target.checked);setCloudKey('')}}/>{t('Remove saved Gemini API key',undefined,'移除已儲存的 Gemini API 金鑰')}</label>
            <p>{t('Hybrid and Gemini-only modes may send your prompt to Gemini. Local-only mode does not.',undefined,'混合與 Gemini 模式可能將提示傳給 Gemini；本地模式不會。')}</p>
          </section>
          {active&&<p>{t('Finish active tasks before changing settings.',undefined,'請先完成進行中的任務，再變更設定。')}</p>}
          <button className="primary-button" disabled={disabled||!gemini.trim()||!escalation.trim()}>{t('Save settings',undefined,'儲存設定')}</button>
        </form>}
        {notice&&<p role="status">{notice}</p>}
      </div>
    </dialog>
  </>
}
