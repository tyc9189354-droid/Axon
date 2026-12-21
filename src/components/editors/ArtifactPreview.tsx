import { useI18n } from '../../i18n/LanguageProvider.tsx'
import { lazy, Suspense, useState } from 'react'
import { client } from '../../stores/studioStore.ts'
import { record, safePath, type PendingAction, type Artifact } from '../../api/protocol.ts'
const Editor=lazy(()=>import('./LocalEditor.tsx'))

const textExtensions=/\.(?:txt|md|py|js|ts|tsx|jsx|json|css|html|htm|xml|yml|yaml|toml|rs|c|cpp|h|csv|log|sh|java|go|sql)$/i
const previewLimit=256*1024
const downloadLimit=32*1024*1024
function readText(blob:Blob):Promise<string> {
  // Never interpret artifact content as a web document or executable markup.
  return blob.arrayBuffer().then(bytes=>new TextDecoder('utf-8',{fatal:true}).decode(bytes))
}
function filename(path:string){return path.split('/').at(-1) || 'artifact'}
type Preview={path:string;text:string;original?:string}

export function ArtifactList({artifacts,connected}:{artifacts:Artifact[];connected:boolean}) {
  const {t:tr}=useI18n()
  const [preview,setPreview]=useState<Preview|null>(null)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function open(a:Artifact,download:boolean) {
    setBusy(true);setError('')
    try {
      const blob=await client.file(a.rel_path,download?downloadLimit:previewLimit)
      if(download){
        // The credential-bearing file URL is never placed in the DOM.
        const local=URL.createObjectURL(blob)
        try{const anchor=document.createElement('a');anchor.href=local;anchor.download=filename(a.rel_path);anchor.rel='noopener noreferrer';anchor.click()}
        finally{setTimeout(()=>URL.revokeObjectURL(local),1000)}
      }else setPreview({path:a.rel_path,text:await readText(blob)})
    }catch{setError('The artifact could not be loaded (unavailable, unsupported or over the size limit).')}
    finally{setBusy(false)}
  }
  return <>
    {artifacts.length===0?<div className="artifact-empty">{tr("No files created")}</div>:artifacts.map(a=><div className="artifact-row" key={a.rel_path}><strong>{filename(a.rel_path)}</strong>
      <small>{a.rel_path}</small><small>{a.description}</small><div className="action-buttons">
      <button type="button" className="secondary-button" disabled={!connected||busy||!textExtensions.test(a.rel_path)} onClick={()=>void open(a,false)}>{tr("Preview")}</button>
      <button type="button" className="secondary-button" disabled={!connected||busy} onClick={()=>void open(a,true)}>{tr("Download")}</button>
      </div></div>)}
    {error && <p role="alert" className="notice">{tr(error)}</p>}
    {preview && connected && <PreviewWindow preview={preview} close={()=>setPreview(null)}/>}
  </>
}
function PreviewWindow({preview,close}:{preview:Preview;close:()=>void}) {
  const {t:tr}=useI18n()
  return <div className="editor-overlay" role="dialog" aria-modal="true" aria-label={tr("File preview")}>
    <div className="editor-panel"><header><h2>{preview.original!==undefined?tr("Proposed changes"):tr("File preview")} · {filename(preview.path)}</h2><button type="button" className="secondary-button" onClick={close}>{tr("Close preview")}</button></header>
      <p>{preview.path} · Read only</p>
      <Suspense fallback={<p>{tr("Loading local editor…")}</p>}><Editor text={preview.text} original={preview.original}/></Suspense>
    </div>
  </div>
}
export function PendingDiff({action,connected}:{action:PendingAction;connected:boolean}) {
  const {t:tr}=useI18n()
  const op=record(action.operation)
  const pre=record(action.precondition)
  const [preview,setPreview]=useState<Preview|null>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const repair=record(action.repair)
  const fixing=action.kind==='github_operation'&&op?.op==='repair'&&typeof repair?.content==='string'
  const pathCandidate=fixing?`projects/git/${String(op?.owner).toLowerCase()}/${String(op?.repository).toLowerCase()}/${String(op?.path)}`:op?.path
  const proposedCandidate=fixing?repair?.content:op?.content
  if((!fixing&&op?.op!=='write')||typeof proposedCandidate!=='string'||!safePath(pathCandidate,['projects'])||!pre) return null
  const path:string=pathCandidate, proposed:string=proposedCandidate
  const exactDigest=fixing?repair?.before:pre.sha256
  async function show(){
    setBusy(true);setError('')
    try{
      let original=''
      if(fixing||pre?.kind!=='missing'){
        const blob=await client.file(path,previewLimit)
        const bytes=await blob.arrayBuffer()
        // Only call this a diff against the approved snapshot when bytes match.
        const digest=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))).map(x=>x.toString(16).padStart(2,'0')).join('')
        if(typeof exactDigest!=='string'||digest!==exactDigest) throw Error('Snapshot changed')
        original=new TextDecoder('utf-8',{fatal:true}).decode(bytes)
      }
      setPreview({path,text:proposed,original})
    }catch{setError('Cannot show an exact diff: current file is unavailable or differs from the approved snapshot.')}
    finally{setBusy(false)}
  }
  return <div><button type="button" className="secondary-button" disabled={!connected||busy} onClick={()=>void show()}>{tr("Review proposed diff")}</button>
    {error&&<p role="alert" className="notice">{tr(error)}</p>}
    {preview&&connected&&<PreviewWindow preview={preview} close={()=>setPreview(null)}/>}
  </div>
}
