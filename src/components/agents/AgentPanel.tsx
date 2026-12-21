import { useTranslation } from "../../i18n/index.ts"
import { ReactFlow, Background, type Node, type Edge } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import {lazy, Suspense} from 'react'
import {mediaInfo} from '../skills/media/mediaModel.ts'
import type { Skill } from '../../api/protocol.ts'
import type { LiveThread } from '../../stores/liveModel.ts'
import { ArtifactList } from '../editors/ArtifactPreview'

const MediaGallery=lazy(()=>import('../skills/media/MediaGallery.tsx'))

export function AgentPanel({thread,skills,connected,onToggle}:{thread:LiveThread;skills:Skill[];connected:boolean;onToggle:(skill:string,enabled:boolean)=>void}){
  const {t}=useTranslation()
  const githubActive=thread.active_skills.includes('github')
  const mediaActive=thread.active_skills.includes('media')
  const media=thread.artifacts.filter(a=>mediaInfo(a)!==null)
  const ordinary=thread.artifacts.filter(a=>mediaInfo(a)===null)
  const nodes:Node[]=[
    {id:'supervisor',position:{x:mediaActive||githubActive?120:60,y:0},data:{label:t('Supervisor')}},
    {id:'reader',position:{x:0,y:85},data:{label:t('Reader')}},
    {id:'coder',position:{x:120,y:85},data:{label:t('Coder')}},
    ...(githubActive?[{id:'skill:github',position:{x:240,y:85},data:{label:'GitHub'}}]:[]),
    ...(mediaActive?[{id:'skill:media',position:{x:240,y:85},data:{label:t('Media')}}]:[]),
  ].map(n=>({...n, className:thread.agent===n.id?'flow-active':'flow-node',style:{width:110}}))
  const edges:Edge[]=[{id:'sr',source:'supervisor',target:'reader'},{id:'sc',source:'supervisor',target:'coder'},...(githubActive?[{id:'sg',source:'supervisor',target:'skill:github'}]:[]),...(mediaActive?[{id:'sm',source:'supervisor',target:'skill:media'}]:[])]
    .map(e=>({...e,animated:connected&&thread.status==='running'&&thread.agent===e.target}))
  const busy=['running','awaiting_approval'].includes(thread.status)
  return <aside className="agent-panel" aria-label={t("Agent inspector")}>
    <div className="panel-heading"><h2>{t("Agent workflow")}</h2><span className="mini-tag">{t(connected?'Live':'Disconnected')}</span></div>
    <p className="panel-description">{thread.agent?t('Current agent: {agent}',{agent:thread.agent}):t('Waiting for agent events')}</p>
    <div className="workflow flow-container" aria-label={t(mediaActive?'Supervisor routing to reader, coder and media':'Supervisor routing to reader and coder')}>
      <ReactFlow nodes={nodes} edges={edges} colorMode="dark" nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} zoomOnScroll={false} panOnDrag={false} fitView fitViewOptions={{padding:.12}} proOptions={{hideAttribution:false}}><Background gap={16}/></ReactFlow>
    </div>
    <section className="inspector-section">
      <h3>{t("On-demand skills")}</h3>
      {skills.length===0?<p className="panel-description">{t("Connect to read available skills.")}</p>:skills.map(skill=><label className="skill-switch" key={skill.id}>
        <div><strong>{t(skill.name)}</strong><small>{t(skill.dependencies_ready?skill.description:'Unavailable · dependencies not ready')}</small></div>
        <input type="checkbox" checked={thread.active_skills.includes(skill.id)} disabled={!connected||!skill.dependencies_ready||busy} onChange={e=>onToggle(skill.id,e.target.checked)} aria-label={t('Enable {skill} skill',{skill:t(skill.name)})}/>
      </label>)}
    </section>
    <section className="inspector-section"><h3>{t("Artifacts")}</h3>
      {(ordinary.length>0||media.length===0)&&<ArtifactList key={thread.thread_id} artifacts={ordinary} connected={connected}/>}
      {media.length>0&&<Suspense fallback={<p role="status">{t("Loading media gallery…")}</p>}><MediaGallery key={thread.thread_id} artifacts={media} connected={connected}/></Suspense>}
    </section>
    <div className="panel-foot"><span className={`state-dot ${connected?'online':''}`}/>{thread.provider||t('Provider status not reported')}{thread.usage&&` · ${/^\d+ tokens$/.test(thread.usage)?t('{count} tokens',{count:thread.usage.split(' ')[0]!}):thread.usage}`}</div>
  </aside>
}
