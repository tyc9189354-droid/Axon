import { ReactFlow, Background, type Node, type Edge } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import type { Skill } from '../../api/protocol.ts'
import type { LiveThread } from '../../stores/liveModel.ts'
import { ArtifactList } from '../editors/ArtifactPreview'

export function AgentPanel({thread,skills,connected,onToggle}:{thread:LiveThread;skills:Skill[];connected:boolean;onToggle:(skill:string,enabled:boolean)=>void}){
  const nodes:Node[]=[
    {id:'supervisor',position:{x:60,y:0},data:{label:'Supervisor'}},
    {id:'reader',position:{x:0,y:85},data:{label:'Reader'}},
    {id:'coder',position:{x:120,y:85},data:{label:'Coder'}},
  ].map(n=>({...n, className:thread.agent===n.id?'flow-active':'flow-node',style:{width:110}}))
  const edges:Edge[]=[{id:'sr',source:'supervisor',target:'reader'},{id:'sc',source:'supervisor',target:'coder'}]
    .map(e=>({...e,animated:connected&&thread.status==='running'&&thread.agent===e.target}))
  const busy=['running','awaiting_approval'].includes(thread.status)
  return <aside className="agent-panel" aria-label="Agent inspector">
    <div className="panel-heading"><h2>Agent workflow</h2><span className="mini-tag">{connected?'Live':'Disconnected'}</span></div>
    <p className="panel-description">{thread.agent? `Current agent: ${thread.agent}`:'Waiting for agent events'}</p>
    <div className="workflow flow-container" aria-label="Supervisor routing to reader and coder">
      <ReactFlow nodes={nodes} edges={edges} colorMode="dark" nodesDraggable={false} nodesConnectable={false} elementsSelectable={false} zoomOnScroll={false} panOnDrag={false} fitView fitViewOptions={{padding:.12}} proOptions={{hideAttribution:false}}><Background gap={16}/></ReactFlow>
    </div>
    <section className="inspector-section">
      <h3>On-demand skills</h3>
      {skills.length===0?<p className="panel-description">Connect to read available skills.</p>:skills.map(skill=><label className="skill-switch" key={skill.id}>
        <div><strong>{skill.name}</strong><small>{skill.dependencies_ready?skill.description:'Unavailable · dependencies not ready'}</small></div>
        <input type="checkbox" checked={thread.active_skills.includes(skill.id)} disabled={!connected||!skill.dependencies_ready||busy} onChange={e=>onToggle(skill.id,e.target.checked)} aria-label={`Enable ${skill.name} skill`}/>
      </label>)}
    </section>
    <section className="inspector-section"><h3>Artifacts</h3><ArtifactList key={thread.thread_id} artifacts={thread.artifacts} connected={connected}/></section>
    <div className="panel-foot"><span className={`state-dot ${connected?'online':''}`}/>{thread.provider||'Provider status not reported'}{thread.usage&&` · ${thread.usage}`}</div>
  </aside>
}
