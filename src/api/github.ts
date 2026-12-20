export type GitHubAction =
  | {action:'status'|'poll'|'open_device'|'disconnect'|'discard'}
  | {action:'start';client_id:string}
  | {action:'list';owner:string;repository:string;branch:string}
  | {action:'prepare';owner:string;repository:string;branch:string;direction:'pull'|'push';paths:string[];message:string}
  | {action:'apply';approval:string}
export type GitHubStatus = {connected:boolean;login:string|null}
export type GitHubPlan = {id:string;direction:'pull'|'push';repository:string;branch:string;head:string;message:string;files:{path:string;bytes:number;change:string;sha256:string}[]}
export function asRecord(value:unknown):Record<string,unknown> {
  if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Invalid GitHub response')
  return value as Record<string,unknown>
}
export function parseGitHubStatus(value:unknown):GitHubStatus {
  const r=asRecord(value)
  if(typeof r.connected!=='boolean'||!(r.login===null||typeof r.login==='string'&&/^[A-Za-z0-9-]{1,39}$/.test(r.login)))throw Error('Invalid GitHub status')
  return {connected:r.connected,login:r.login}
}
export function parseGitHubPlan(value:unknown):GitHubPlan {
  const r=asRecord(value)
  if(typeof r.id!=='string'||!/^[A-Za-z0-9_-]{20,64}$/.test(r.id)||!['pull','push'].includes(String(r.direction))
    ||typeof r.repository!=='string'||typeof r.branch!=='string'||typeof r.head!=='string'||!/^[a-f0-9]{40}$/.test(r.head)
    ||typeof r.message!=='string'||!Array.isArray(r.files)||!r.files.length||r.files.length>20)throw Error('Invalid GitHub approval')
  const files=r.files.map(v=>{
    const f=asRecord(v)
    if(typeof f.path!=='string'||typeof f.bytes!=='number'||!Number.isSafeInteger(f.bytes)||f.bytes<0||f.bytes>1048576
      ||typeof f.sha256!=='string'||!/^[a-f0-9]{64}$/.test(f.sha256)||typeof f.change!=='string'||!['new','replace','overwrite','unchanged'].includes(f.change))throw Error('Invalid GitHub file')
    return {path:f.path,bytes:f.bytes,change:f.change,sha256:f.sha256}
  })
  return {id:r.id,direction:r.direction as 'pull'|'push',repository:r.repository,branch:r.branch,head:r.head,message:r.message,files}
}
