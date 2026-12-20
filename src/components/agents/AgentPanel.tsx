import type { Thread } from '../../stores/threadModel.ts'

const NODES = [
  { name: 'Supervisor', subtitle: 'Plan & route', icon: 'S' },
  { name: 'Reader', subtitle: 'Documents & RAG', icon: 'R' },
  { name: 'Coder', subtitle: 'Code & tests', icon: 'C' },
]

export function AgentPanel({ thread, onToggleMedia }: {
  thread: Thread
  onToggleMedia: (enabled: boolean) => void
}) {
  const mediaEnabled = thread.active_skills.includes('media')
  return (
    <aside className="agent-panel" aria-label="Agent inspector">
      <div className="panel-heading">
        <h2>Agent workflow</h2>
        <span className="mini-tag">Preview</span>
      </div>
      <p className="panel-description">No runtime connected. The diagram shows the planned routing topology.</p>
      <div className="workflow" aria-label="Planned supervisor routing to reader and coder">
        <div className="node node-main">
          <span className="node-icon">{NODES[0]?.icon}</span>
          <div><strong>{NODES[0]?.name}</strong><small>{NODES[0]?.subtitle}</small></div>
          <span className="state-dot" title="Not connected"/>
        </div>
        <div className="workflow-line" aria-hidden="true"/>
        <div className="worker-nodes">
          {NODES.slice(1).map(node => (
            <div className="node" key={node.name}>
              <span className="node-icon">{node.icon}</span>
              <div><strong>{node.name}</strong><small>{node.subtitle}</small></div>
            </div>
          ))}
        </div>
      </div>
      <section className="inspector-section">
        <h3>On-demand skills</h3>
        <label className="skill-switch">
          <div><strong>Media</strong><small>{mediaEnabled ? 'Selected for preview' : 'Not selected'}</small></div>
          <input type="checkbox" checked={mediaEnabled} onChange={e => onToggleMedia(e.target.checked)}
            aria-label="Select media skill for this preview session"/>
        </label>
        <p className="panel-description">Selection is session-specific. No skill module is loaded in this preview.</p>
      </section>
      <section className="inspector-section">
        <h3>Artifacts</h3>
        <div className="artifact-empty">No files created</div>
      </section>
      <div className="panel-foot"><span className="state-dot"/> All agents disconnected</div>
    </aside>
  )
}
