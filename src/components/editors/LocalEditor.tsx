import { useI18n } from '../../i18n/LanguageProvider.tsx'
// Local-only Monaco assets; no CDN loader or external workers.
import { useEffect, useRef } from 'react'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker?worker'

self.MonacoEnvironment={getWorker:()=>new EditorWorker()}

export default function LocalEditor({text,original}:{text:string;original?:string}) {
  const {t:tr}=useI18n()
  const host=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    if(!host.current)return
    // Text-only model: no language-server network requests or code execution.
    const model=monaco.editor.createModel(text,'plaintext')
    const before=original!==undefined?monaco.editor.createModel(original,'plaintext'):null
    const options={theme:'vs-dark',readOnly:true,automaticLayout:true,minimap:{enabled:false},
      scrollBeyondLastLine:false,wordWrap:'on' as const, fontSize:12}
    if(before){
      const instance=monaco.editor.createDiffEditor(host.current,{...options,originalEditable:false,renderSideBySide:false})
      instance.setModel({original:before,modified:model})
      return ()=>{instance.dispose();before.dispose();model.dispose()}
    }
    const instance=monaco.editor.create(host.current,{...options,model})
    return ()=>{instance.dispose();model.dispose()}
  },[text,original])
  return <div ref={host} className="monaco-host" aria-label={original!==undefined?tr("Read-only proposed diff"):tr("Read-only file editor")}/>
}
