import { useI18n } from '../../../i18n/LanguageProvider.tsx'
import {useEffect, useRef, useState} from 'react'
import {client} from '../../../stores/studioStore.ts'
import type {Artifact} from '../../../api/protocol.ts'
import { makeMediaBlob, mediaInfo } from './mediaModel.ts'

type Preview = {artifact: Artifact; kind:'image'|'video'|'audio'; url:string}
const filename=(path:string)=>path.split('/').at(-1) || 'Media artifact'

export default function MediaGallery({artifacts,connected}:{artifacts:Artifact[];connected:boolean}) {
  const {t:tr}=useI18n()
  const [preview,setPreview]=useState<Preview|null>(null)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const request=useRef<AbortController|null>(null)
  const previewUrl=useRef<string|null>(null)
  const downloadUrls=useRef(new Map<string,ReturnType<typeof setTimeout>>())
  useEffect(()=>()=>{
    request.current?.abort()
    if(previewUrl.current) URL.revokeObjectURL(previewUrl.current)
    for(const [url,timer] of downloadUrls.current){clearTimeout(timer);URL.revokeObjectURL(url)}
    downloadUrls.current.clear()
  },[])
  function close(){
    request.current?.abort()
    request.current=null
    if(previewUrl.current) URL.revokeObjectURL(previewUrl.current)
    previewUrl.current=null
    setPreview(null);setBusy(false)
  }
  useEffect(()=>{
    if(!connected || (preview && !artifacts.some(a=>a.rel_path===preview.artifact.rel_path && a.type===preview.artifact.type))) close()
  },[connected,artifacts,preview])
  async function open(a:Artifact,download:boolean) {
    const info=mediaInfo(a)
    if(!connected||!info||request.current) return
    close();setError('');setBusy(true)
    const abort=new AbortController()
    request.current=abort
    try {
      const raw=await client.file(a.rel_path,download?32*1024*1024:info.limit,abort.signal)
      const blob=download?raw:await makeMediaBlob(raw,a)
      if(abort.signal.aborted) return
      const url=URL.createObjectURL(blob)
      if(download){
        try{
          const anchor=document.createElement('a')
          anchor.href=url;anchor.download=filename(a.rel_path);anchor.rel='noopener noreferrer';anchor.click()
        } finally {
          downloadUrls.current.set(url,setTimeout(()=>{URL.revokeObjectURL(url);downloadUrls.current.delete(url)},1000))
        }
      } else {
        previewUrl.current=url
        setPreview({artifact:a,kind:info.kind,url})
      }
    } catch {
      if(!abort.signal.aborted) setError('The media could not be loaded. It may be unavailable, unsupported or over the size limit.')
    } finally {
      if(request.current===abort){request.current=null;setBusy(false)}
    }
  }
  function playbackError(){close();setError('This media is not supported by the local player. You can still download it.')}
  return <section className="media-gallery" aria-label={tr("Media gallery")}>
    <h4>{tr("Media gallery")}</h4>
    {artifacts.map(a=><div className="artifact-row media-card" key={a.rel_path}>
      <strong>{filename(a.rel_path)}</strong><small>{a.description}</small><small>{a.rel_path}</small>
      <div className="action-buttons">
        <button className="secondary-button" type="button" disabled={!connected||busy} onClick={()=>void open(a,false)}>{tr("Preview media")}</button>
        <button className="secondary-button" type="button" disabled={!connected||busy} onClick={()=>void open(a,true)}>{tr("Download")}</button>
      </div>
    </div>)}
    {error&&<p role="alert" className="notice">{tr(error)}</p>}
    {preview&&connected&&<div className="media-preview" aria-label={tr("Media preview")} role="region">
      <header><strong>{filename(preview.artifact.rel_path)}</strong><button type="button" className="secondary-button" onClick={close}>{tr("Close media")}</button></header>
      {preview.kind==='image'?<img src={preview.url} alt={preview.artifact.description||filename(preview.artifact.rel_path)} onError={playbackError}/>:preview.kind==='video'?
        <video src={preview.url} controls preload="metadata" aria-label={filename(preview.artifact.rel_path)} onError={playbackError}/>:
        <audio src={preview.url} controls preload="metadata" aria-label={filename(preview.artifact.rel_path)} onError={playbackError}/>}
    </div>}
    <p className="panel-description">{tr("Preview is loaded locally on request. No session credentials are placed in media URLs.")}</p>
  </section>
}
