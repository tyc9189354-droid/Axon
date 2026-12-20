import { create } from 'zustand'
import { LocalClient, sameAction, type LinkStatus } from '../api/client.ts'
import { isThreadId, type PendingAction, type Skill } from '../api/protocol.ts'
import { newThread, onEvent, restore, runStarted, type LiveThread } from './liveModel.ts'
import type { RunMode } from './threadModel.ts'
import { prepareMediaRun } from './mediaMode.ts'

type Studio = {
  threads: Record<string, LiveThread>; activeThreadId: string; link: LinkStatus; linkNote: string;
  skills: Skill[];
  newSession(): void; selectSession(id: string): void; restoreSession(id: string): boolean;
  setSessionMode(id: string, mode: RunMode): void; toggleSkill(id: string, skill: string, enabled: boolean): void;
  connect(base: string,token: string): Promise<void>; disconnect(): void; reconnect(): void;
  submit(id: string,prompt: string,attachments: string[]): boolean;
  decide(id: string,action: PendingAction,decision:'approve'|'reject'): boolean;
  cancel(id: string): boolean;
}
function fresh(): Pick<Studio,'threads'|'activeThreadId'> {
  const id = crypto.randomUUID()
  return { threads: {[id]: newThread(id)}, activeThreadId:id }
}
function change(state: Studio,id: string,fn: (t:LiveThread) => LiveThread) {
  const previous = state.threads[id]
  return previous ? {threads: {...state.threads, [id]:fn(previous)}} : {}
}
export const useStudio = create<Studio>()((set,get) => ({
  ...fresh(), link:'disconnected', linkNote:'', skills:[],
  newSession: () => {
    const id = crypto.randomUUID()
    set(s => ({threads:{...s.threads,[id]:newThread(id)},activeThreadId:id}))
  },
  selectSession: id => set(s => s.threads[id] ? {activeThreadId:id} : {}),
  restoreSession: id => {
    if (!isThreadId(id) || get().link !== 'connected') return false
    set(s=>({threads:{...s.threads,[id]:s.threads[id] ?? newThread(id)},activeThreadId:id}))
    client.reconnect()
    return true
  },
  setSessionMode: (id,mode) => set(s => change(s,id,t => t.modeLocked ? t : {...t,mode})),
  toggleSkill: (id,skill,enabled) => {
    if (!get().skills.find(s => s.id === skill)?.dependencies_ready) return
    set(s=>change(s,id,t=>['running','awaiting_approval'].includes(t.status) ? t : {...t,
      active_skills: enabled ? [...new Set([...t.active_skills,skill])] : t.active_skills.filter(i => i!==skill)}))
  },
  connect: async (base,token) => {
    if (!client.matches(base,token)) { client.disconnect(); set(fresh()) }
    await client.connect(base,token)
  },
  disconnect: () => {client.disconnect();set(fresh())},
  reconnect: () => client.reconnect(),
  submit: (id,prompt,attachments) => {
    const t = get().threads[id]; if (!t) return false
    const run=prepareMediaRun(t.active_skills,prompt,attachments,get().skills)
    if(!run.ok || !client.run({...t,active_skills:run.active_skills},run.prompt,attachments)) return false
    set(s => change(s,id,current => runStarted({...current,active_skills:run.active_skills},run.prompt)))
    return true
  },
  decide: (id,action,decision) => {
    if (!client.decide(id,action,decision)) return false
    set(s => change(s,id,t=>({...t,approvalReady:false,status:'running',pending:null})))
    return true
  },
  cancel: id => {
    if (!client.cancel(id)) return false
    set(s => change(s,id,t=>({...t,approvalReady:false})))
    return true
  },
}))

export const client = new LocalClient({
  threads: () => useStudio.getState().threads,
  link: (link,linkNote='') => useStudio.setState({link,linkNote}),
  skills: skills => useStudio.setState({skills}),
  snapshot: snapshot => useStudio.setState(s=>change(s,snapshot.thread_id,t=>restore(t,snapshot))),
  event: event => useStudio.setState(s=>change(s,event.thread_id,t=>onEvent(t,event))),
  clearApprovals: () => useStudio.setState(s=>({threads:Object.fromEntries(Object.entries(s.threads).map(([id,t])=>[id,{...t,approvalReady:false}]))})),
  offer: (id,action) => useStudio.setState(s=>change(s,id,t=>sameAction(action,t.pending)? {...t,approvalReady:true}:t)),
})
