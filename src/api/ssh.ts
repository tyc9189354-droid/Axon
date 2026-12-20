import { record } from './protocol.ts'

export type RemoteProfile = { host: string; user: string; port: number; fingerprint: string }
export type SSHStatus = {
  platform: 'windows' | 'macos' | 'linux'
  initialized: boolean
  completed: boolean
  client_available: boolean
  remote_public_key: string | null
  github_public_key: string | null
  remote_profile: RemoteProfile | null
  server_status: 'ssh_listening' | 'not_detected' | 'unknown'
  config_path?: string | null
}
export type SSHAction = { action: 'initialize' | 'enable_github' | 'test_github' | 'test_remote' | 'finish' | 'open_github' | 'open_server_settings' }
  | ({ action: 'save_remote'; host_key: string } & RemoteProfile)
export type SSHResult = { ok: boolean; message: string }
export type SSHAPI = {
  sshStatus(signal?: AbortSignal): Promise<SSHStatus>
  sshAction(action: SSHAction, signal?: AbortSignal): Promise<SSHStatus | SSHResult>
}

const fingerprint = /^SHA256:[A-Za-z0-9+/]{43}$/
const publicKey = /^ssh-ed25519 [A-Za-z0-9+/]{68}(?:=[A-Za-z0-9+/=]*)?(?: [^\r\n]{1,128})?$/
const isHost = (s: unknown): s is string => typeof s === 'string' && s.length > 0 && s.length <= 253 && /^[a-zA-Z0-9:][a-zA-Z0-9.:-]*$/.test(s)
const isUser = (s: unknown): s is string => typeof s === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(s)
const portOk = (s: unknown): s is number => typeof s === 'number' && Number.isInteger(s) && s >= 1 && s <= 65535
const fingerprintOk = (s: unknown): s is string => typeof s === 'string' && fingerprint.test(s)
const keyOk = (s: unknown): s is string => typeof s === 'string' && s.length <= 240 && publicKey.test(s)
// A display-only, app-owned config path is optional for older responses.
const configPathOk = (v:unknown):v is string => typeof v==='string' && v.length<=1024 &&
  (/^(?:\/|[A-Za-z]:[\\/])/.test(v)) && !/[\u0000-\u001f\u007f]/.test(v) &&
  /[\\/]axon_ssh_config$/.test(v)
const parseProfile = (obj: unknown): RemoteProfile => {
  const p = record(obj)
  if (!p || !isHost(p.host) || !isUser(p.user) || !portOk(p.port) || !fingerprintOk(p.fingerprint)) throw Error('Invalid SSH profile')
  return {host:p.host,user:p.user,port:p.port,fingerprint:p.fingerprint}
}
export function parseSSHStatus(obj: unknown): SSHStatus {
  const s = record(obj)
  if (!s || typeof s.platform !== 'string' || !['windows','macos','linux'].includes(s.platform) ||
      typeof s.initialized !== 'boolean' || typeof s.completed !== 'boolean' || typeof s.client_available !== 'boolean' ||
      !(s.remote_public_key === null || keyOk(s.remote_public_key)) ||
      !(s.github_public_key === null || keyOk(s.github_public_key)) ||
      typeof s.server_status !== 'string' || !['ssh_listening','not_detected','unknown'].includes(s.server_status)) throw Error('Invalid SSH status')
  return {
    platform: s.platform as SSHStatus['platform'], initialized:s.initialized, completed:s.completed,
    client_available:s.client_available, remote_public_key:s.remote_public_key, github_public_key:s.github_public_key,
    remote_profile:s.remote_profile === null ? null : parseProfile(s.remote_profile),
    server_status:s.server_status as SSHStatus['server_status'],
    ...(s.config_path===undefined?{}:{config_path:s.config_path===null?null:configPathOk(s.config_path)?s.config_path:null}),
  }
}
export function parseSSHResult(obj: unknown): SSHResult {
  const r = record(obj)
  if (!r || typeof r.ok !== 'boolean' || typeof r.message !== 'string' || r.message.length > 500) throw Error('Invalid SSH action result')
  // Return a boolean, not arbitrary backend command output.
  return {ok: r.ok, message: r.ok ? 'Action succeeded.' : 'Action could not be verified.'}
}
export function isSSHResultAction(action: SSHAction): boolean {
  return ['test_github','test_remote','open_github','open_server_settings'].includes(action.action)
}
export function cleanSSHAction(raw: SSHAction): SSHAction {
  const a = record(raw)
  if (!a) throw Error('Invalid SSH action')
  if (a.action === 'save_remote') {
    if (Object.keys(a).sort().join(',') !== 'action,fingerprint,host,host_key,port,user' || !keyOk(a.host_key)) throw Error('Invalid SSH profile')
    return {action:'save_remote', ...parseProfile(a),host_key:a.host_key}
  }
  if (Object.keys(a).length !== 1 || typeof a.action !== 'string' || !['initialize','enable_github','test_github','test_remote','finish','open_github','open_server_settings'].includes(a.action)) throw Error('Invalid SSH action')
  return {action:a.action as Exclude<SSHAction['action'],'save_remote'>}
}
