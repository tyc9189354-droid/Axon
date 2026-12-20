import type { Skill } from '../api/protocol.ts'

// The slash command is an explicit activation, not model inference. Never
// silently remove an attachment or fall back to an ordinary cloud prompt.
export function prepareMediaRun(active: string[], prompt: string, attachments: string[], skills: readonly Skill[]) {
  const value=prompt.trim()
  const githubSlash=/^\/github(?:\s|$)/.test(value)
  if(githubSlash || active.includes('github')) {
    if(!skills.some(s=>s.id==='github'&&s.dependencies_ready)) return {ok:false as const,error:'GitHub skill is unavailable.'}
    const request=githubSlash?value.slice('/github'.length).trim():value
    if(!request || attachments.length || active.includes('media')) return {ok:false as const,error:'GitHub requires a text prompt without attachments or Media.'}
    return {ok:true as const,prompt:request,active_skills:[...new Set([...active,'github'])]}
  }
  const slash=/^\/media(?:\s|$)/.test(value)
  if(!slash && !active.includes('media')) return {ok:true as const,prompt:value,active_skills:active}
  if(!skills.some(s=>s.id==='media'&&s.dependencies_ready)) return {ok:false as const,error:'Media skill is unavailable. Prepare its optional dependencies and reconnect.'}
  const request=slash?value.slice('/media'.length).trim():value
  if(!request||request.length>2000) return {ok:false as const,error:'Describe a media task using 1–2000 characters.'}
  if(attachments.length) return {ok:false as const,error:'Media tasks cannot include document attachments. Remove attachments or disable the Media skill.'}
  return {ok:true as const,prompt:request,active_skills:[...new Set([...active,'media'])]}
}
