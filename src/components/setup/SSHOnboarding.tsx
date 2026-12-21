import { useI18n, LanguageSelect } from '../../i18n/LanguageProvider.tsx'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { client } from '../../stores/studioStore.ts'
import { cleanSSHAction, type SSHAction, type SSHAPI, type SSHStatus } from '../../api/ssh.ts'

const serverInstructions = {
  windows: 'Open Settings → System → Optional features and install OpenSSH Client / Server if missing. In Windows Services, an administrator can start OpenSSH SSH Server (sshd). Review inbound firewall scope with your administrator and limit access to trusted networks. Configure key-based authentication and allowed accounts before exposing the service.',
  macos: 'Open System Settings → General → Sharing → Remote Login. Turn it on only if you want inbound SSH, choose “Only these users” and select the accounts that need access. Leave full disk access disabled unless required. Authorize client public keys for the selected account.',
  linux: 'Use your system administrator’s OpenSSH Server settings to restrict inbound SSH to approved accounts and trusted networks.',
}

function PublicKey({value, label}:{value:string;label:string}) {
  const {t:tr}=useI18n()
  const [copied,setCopied]=useState('')
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied('Public key copied.') }
    catch { setCopied('Clipboard unavailable. Select and copy the public key manually.') }
  }
  return <div className="ssh-public">
    <label>{tr(label)}<textarea rows={2} readOnly value={value} onFocus={e=>e.target.select()} spellCheck={false}/></label>
    <button type="button" className="secondary-button" onClick={()=>void copy()}>{tr(label.startsWith("GitHub")?"Copy GitHub public key":"Copy remote public key")}</button>
    {copied&&<small role="status">{tr(copied)}</small>}
  </div>
}
function SSHConfig({status}:{status:SSHStatus}) {
  const {t:tr}=useI18n()
  const [notice,setNotice]=useState('')
  const path=status.config_path
  if(!path)return null
  async function copyPath() {
    if(!path)return
    try{await navigator.clipboard.writeText(path);setNotice('Config path copied.')}
    catch{setNotice('Clipboard unavailable. Select and copy the path manually.')}
  }
  return <section className="ssh-section">
    <h2>{tr("Reuse this SSH configuration")}</h2>
    <p>{tr("Axon created an isolated OpenSSH configuration. It does not alter global SSH or Git settings.")}</p>
    <div className="ssh-public"><label>{tr("Axon SSH config path")}<input readOnly value={path} onFocus={e=>e.target.select()}/></label>
      <button type="button" className="secondary-button" onClick={()=>void copyPath()}>{tr("Copy config path")}</button>
      {notice&&<small role="status">{tr(notice)}</small>}
    </div>
    <p>{tr("Replace CONFIG_PATH in the examples with the copied path, correctly quoted as a single argument for your shell. On PowerShell use single quotes and double any embedded single quote. On macOS use shell-safe path quoting.")}</p>
    <div className="ssh-saved">
      {status.remote_profile&&<code>ssh -F CONFIG_PATH axon-remote</code>}
      {status.github_public_key&&<>
        <code>ssh -F CONFIG_PATH -T axon-github</code>
        <p>{tr("For Git, set GIT_SSH_COMMAND or repository-scoped core.sshCommand manually to ssh -F CONFIG_PATH (quote the path correctly). Use the remote alias git@axon-github:OWNER/REPO.git. Authentication requires registering the public key first.")}</p>
      </>}
    </div>
  </section>
}
function ServerState({status}:{status:SSHStatus['server_status']}) {
  const {t:tr}=useI18n()
  if(status==='ssh_listening')return <p className="ssh-indicator"><span className="state-dot online"/>{tr("SSH detected locally on port 22. External reachability and authentication are not verified.")}</p>
  return <p className="ssh-indicator"><span className="state-dot"/>{status==='not_detected'?tr("No SSH banner detected locally on port 22."):tr("Local SSH server status is unknown.")} {tr("A different port or access policy may be in use.")}</p>
}
const actionText:Record<SSHAction['action'],string>={
  initialize:'Local remote identity initialized.', enable_github:'Separate GitHub identity generated.',
  save_remote:'Remote profile saved.', finish:'Setup preferences saved.', test_github:'GitHub SSH authentication verified.',
  test_remote:'Saved remote SSH connection verified.', open_github:'Requested GitHub key settings.',
  open_server_settings:'Requested operating system settings.',
}

// The desktop app mounts this only when isTauri() is true. API injection is
// useful for component tests; the browser entry point never enables the wizard.
export default function SSHOnboarding({connected,api=client}:{connected:boolean;api?:SSHAPI}) {
  const {t:tr}=useI18n()
  const [status,setStatus]=useState<SSHStatus|null>(null)
  const [show,setShow]=useState(false)
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const [error,setError]=useState('')
  const [host,setHost]=useState('')
  const [user,setUser]=useState('')
  const [port,setPort]=useState('22')
  const [hostKey,setHostKey]=useState('')
  const [fingerprint,setFingerprint]=useState('')
  const dismissed=useRef(false)
  const autoAttempted=useRef(false)
  const operation=useRef<AbortController|null>(null)
  const dialog=useRef<HTMLDialogElement|null>(null)
  const trigger=useRef<HTMLButtonElement|null>(null)
  function apply(s:SSHStatus) { setStatus(s) }
  function populate(s:SSHStatus) {
    setHost(s.remote_profile?.host??'');setUser(s.remote_profile?.user??'')
    setPort(String(s.remote_profile?.port??22));setFingerprint(s.remote_profile?.fingerprint??'');setHostKey('')
  }
  function close() {
    dismissed.current=true
    setShow(false)
    trigger.current?.focus()
  }
  useEffect(()=>{
    if(!connected){setShow(false);setStatus(null);setHostKey('');setFingerprint('');setBusy(false);return}
    const abort=new AbortController()
    let active=true
    setBusy(true);setError('')
    void (async()=>{
      try {
        let s=await api.sshStatus(abort.signal)
        if(!active)return
        apply(s);populate(s)
        if(!dismissed.current&&!s.completed)setShow(true)
        // Only local key creation is automatic. Never network-test, enable
        // GitHub or launch system settings without an explicit user action.
        if(!s.completed&&!s.initialized&&s.client_available&&!autoAttempted.current){
          autoAttempted.current=true
          const next=await api.sshAction({action:'initialize'},abort.signal)
          if(!active)return
          if('initialized' in next){s=next;apply(s);if(!s.initialized)setError('Local SSH identity was not initialized. Check OpenSSH and try again.')}
        }
      }catch{
        if(active){setError('SSH setup is unavailable. Check the local backend / OpenSSH client and retry.');if(!dismissed.current)setShow(true)}
      }finally{if(active)setBusy(false)}
    })()
    return()=>{active=false;abort.abort();operation.current?.abort();operation.current=null}
  },[connected,api])
  useEffect(()=>{
    if(show&&dialog.current&&!dialog.current.open)dialog.current.showModal()
  },[show])
  async function run(action:SSHAction) {
    if(!connected||busy||operation.current)return
    const abort=new AbortController();operation.current=abort
    setBusy(true);setNotice('');setError('')
    try {
      const response=await api.sshAction(cleanSSHAction(action),abort.signal)
      if(abort.signal.aborted)return
      if('ok' in response) {
        if(!response.ok){setError('Action could not be verified. Check the configuration and try again.');return}
        setNotice(actionText[action.action])
      } else {
        apply(response)
        if((action.action==='initialize'&&!response.initialized)||(action.action==='enable_github'&&!response.github_public_key)||(action.action==='finish'&&!response.completed)){setError('The action has not been confirmed. Refresh status and try again.');return}
        setNotice(actionText[action.action])
        if(action.action==='save_remote')populate(response)
        if(action.action==='finish'&&response.completed)close()
      }
    }catch{if(!abort.signal.aborted)setError('SSH action failed or could not be verified. No automatic retry will occur.')}
    finally{if(operation.current===abort){operation.current=null;setBusy(false)}}
  }
  async function refresh(open=false) {
    if(!connected||busy||operation.current)return
    if(open){setShow(true);setNotice('')}
    const abort=new AbortController();operation.current=abort
    setBusy(true);setError('')
    try {
      const s=await api.sshStatus(abort.signal)
      if(!abort.signal.aborted){apply(s);if(open)populate(s)}
    }catch{if(!abort.signal.aborted)setError('Could not read SSH setup status.')}
    finally{if(operation.current===abort){operation.current=null;setBusy(false)}}
  }
  function saveRemote(e:FormEvent) {
    e.preventDefault()
    try {
      const action=cleanSSHAction({action:'save_remote',host:host.trim(),user:user.trim(),port:Number(port),host_key:hostKey.trim(),fingerprint:fingerprint.trim()})
      void run(action)
    }catch{setError('Enter a valid host, username, port, Ed25519 server public key and independently verified SHA256 fingerprint.')}
  }
  const available=connected&&!!status?.client_available&&!busy
  return <>
    <button type="button" ref={trigger} className="secondary-button ssh-trigger" onClick={()=>void refresh(true)} disabled={!connected||busy}>{tr("SSH setup")}</button>
    {show&&connected&&<dialog ref={dialog} className="ssh-dialog" aria-label={tr("SSH setup")} onCancel={e=>{e.preventDefault();if(!busy)close()}}>
      <header className="ssh-header"><div><h1>{tr("SSH setup")}</h1><p>{tr("Manage Axon’s connections and optional incoming access.")}</p></div>
        <div className="action-buttons"><LanguageSelect/><button type="button" className="secondary-button" onClick={close} disabled={busy}>{tr("Set up later")}</button></div>
      </header>
      <div className="ssh-body" aria-busy={busy}>
        {busy&&<p role="status" className="ssh-indicator"><span className="state-dot"/>{tr("Working on SSH setup…")}</p>}
        {!status&&<button type="button" className="secondary-button" disabled={busy} onClick={()=>void refresh()}>{tr("Retry status")}</button>}
        {status&&<>
          <section className="ssh-section">
            <h2>{tr("Local identity")}</h2>
            <p>{tr("Axon creates an app-specific Ed25519 identity for remote connections. The private key is stored locally without a passphrase in the OS-protected app directory for noninteractive use. Existing SSH files are unchanged.")}</p>
            {!status.client_available&&<p className="notice" role="alert">{tr("OpenSSH Client / ssh-keygen is not available. Install the system client, then refresh.")}</p>}
            {status.remote_public_key?<PublicKey value={status.remote_public_key} label={tr("Remote public key")}/>:<button className="secondary-button" disabled={!available} type="button" onClick={()=>void run({action:'initialize'})}>{tr("Initialize local identity")}</button>}
            {!status.client_available&&<button type="button" className="secondary-button" disabled={busy} onClick={()=>void refresh()}>{tr("Refresh SSH status")}</button>}
          </section>
          <section className="ssh-section">
            <h2>GitHub <small>{tr("Optional")}</small></h2>
            <p>{tr("Generate a separate identity only if you want to use GitHub. Add the public key to your own GitHub account, then explicitly test authentication. Axon will never upload the key or modify your existing Git configuration automatically.")}</p>
            {!status.github_public_key?<button type="button" className="secondary-button" disabled={!available} onClick={()=>void run({action:'enable_github'})}>{tr("Generate GitHub key")}</button>:<>
              <PublicKey value={status.github_public_key} label={tr("GitHub public key")}/>
              <div className="action-buttons">
                <button type="button" className="secondary-button" disabled={busy} onClick={()=>void run({action:'open_github'})}>{tr("Open GitHub key settings")}</button>
                <button type="button" className="secondary-button" disabled={!available} onClick={()=>void run({action:'test_github'})}>{tr("Test GitHub connection")}</button>
              </div>
            </>}
          </section>
          <section className="ssh-section">
            <h2>{tr("Remote host")}</h2>
            <p>{tr("Give your remote administrator the Remote public key above. Obtain the remote server’s Ed25519 host key and SHA256 fingerprint from a trusted, independent source. Axon will not blindly trust an unknown server.")}</p>
            <form onSubmit={saveRemote} className="ssh-form">
              <div className="ssh-host-fields">
                <label>{tr("Remote host")}<input type="text" maxLength={253} required value={host} onChange={e=>setHost(e.target.value)} placeholder="server.example.com"/></label>
                <label>{tr("Remote username")}<input type="text" maxLength={64} required value={user} onChange={e=>setUser(e.target.value)} placeholder="user"/></label>
                <label>{tr("SSH port")}<input type="number" min={1} max={65535} required value={port} onChange={e=>setPort(e.target.value)}/></label>
              </div>
              <label>{tr("Server Ed25519 public key")}<textarea rows={2} maxLength={240} required value={hostKey} spellCheck={false} placeholder="ssh-ed25519 AAAA…" onChange={e=>setHostKey(e.target.value)}/></label>
              <label>{tr("Verified SHA256 fingerprint")}<input type="text" required maxLength={51} spellCheck={false} placeholder="SHA256:…" value={fingerprint} onChange={e=>setFingerprint(e.target.value)}/></label>
              <button className="secondary-button" type="submit" disabled={!available||!status.remote_public_key}>{tr("Save remote profile")}</button>
            </form>
            {status.remote_profile&&<div className="ssh-saved"><strong>{tr("Saved connection")}</strong><code>{status.remote_profile.user}@{status.remote_profile.host}:{status.remote_profile.port}</code><code>{status.remote_profile.fingerprint}</code>
              <button type="button" className="secondary-button" disabled={!available} onClick={()=>void run({action:'test_remote'})}>{tr("Test saved remote connection")}</button></div>}
          </section>
          <SSHConfig status={status}/>
          <section className="ssh-section">
            <h2>{tr("Incoming SSH server")} <small>{tr("Optional")}</small></h2>
            <ServerState status={status.server_status}/>
            <p>{tr(serverInstructions[status.platform])}</p>
            <p>{tr("This requires your operating system's approval. Axon does not automatically grant remote login, elevate permissions, or open firewall ports.")}</p>
            <div className="action-buttons">
              <button type="button" className="secondary-button" disabled={busy||status.platform==='linux'} onClick={()=>void run({action:'open_server_settings'})}>{tr("Open system settings")}</button>
              <button type="button" className="secondary-button" disabled={busy} onClick={()=>void refresh()}>{tr("Refresh server status")}</button>
            </div>
          </section>
        </>}
        {notice&&<p className="ssh-notice" role="status">{tr(notice)}</p>}
        {error&&<p className="notice" role="alert">{tr(error)}</p>}
      </div>
      <footer className="ssh-footer"><p>{tr("Finishing records your choices; it does not certify a connection. Optional steps can be configured later.")}</p><button type="button" className="primary-button" disabled={!status||busy} onClick={()=>void run({action:'finish'})}>{tr("Finish setup")}</button></footer>
    </dialog>}
  </>
}
