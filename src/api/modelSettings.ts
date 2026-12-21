// Provider secrets travel only in explicit, authenticated localhost changes.
import type { RequestContext } from './nativeRequests.ts'

export type ProviderSettings = {
  local_base_url: string | null; local_model: string | null; gemini_model: string;
  gemini_escalation_model: string; local_api_key_configured: boolean; gemini_api_key_configured: boolean
}
export type ModelSettings = {
  storage_available: boolean; restart_required: boolean; settings: ProviderSettings
}
export type ModelSettingsChange = Pick<ProviderSettings, 'local_base_url' | 'local_model' | 'gemini_model' | 'gemini_escalation_model'> & {
  local_api_key?: string | null; gemini_api_key?: string | null
}
export type LocalService = {id: 'ollama' | 'lmstudio' | 'llama'; base_url: string; reachable: boolean}

const record = (x: unknown): Record<string, unknown> => {
  if (!x || typeof x !== 'object' || Array.isArray(x)) throw Error('Invalid model settings response')
  return x as Record<string, unknown>
}
const str = (x: unknown): string => {
  if (typeof x !== 'string' || x.length > 2048) throw Error('Invalid model settings response')
  return x
}
const nullable = (x: unknown): string | null => x === null ? null : str(x)
const bool = (x: unknown): boolean => {
  if (typeof x !== 'boolean') throw Error('Invalid model settings response')
  return x
}
export function parseModelSettings(x: unknown): ModelSettings {
  const r = record(x), s = record(r.settings)
  // Reconstruct allowlisted fields. Never retain any token from a response.
  return {storage_available: bool(r.storage_available), restart_required: bool(r.restart_required), settings: {
    local_base_url: nullable(s.local_base_url), local_model: nullable(s.local_model),
    gemini_model: str(s.gemini_model), gemini_escalation_model: str(s.gemini_escalation_model),
    local_api_key_configured: bool(s.local_api_key_configured), gemini_api_key_configured: bool(s.gemini_api_key_configured)
  }}
}
export function parseDetectedServices(x: unknown): LocalService[] {
  const r = record(x)
  if (!Array.isArray(r.services) || r.services.length > 3) throw Error('Invalid model settings response')
  return r.services.map(value => {
    const s = record(value), id = s.id
    if (id !== 'ollama' && id !== 'lmstudio' && id !== 'llama') throw Error('Invalid model settings response')
    return {id, base_url: str(s.base_url), reachable: bool(s.reachable)}
  })
}
async function modelRequest(context: RequestContext, path: '/api/models/settings' | '/api/models/detect',
                            data?: ModelSettingsChange | Record<string, never>, signal?: AbortSignal): Promise<unknown> {
  const c=context.config
  if(!c||!context.ready()||signal?.aborted)throw Error('Model settings unavailable')
  const timeout=AbortSignal.timeout(15000)
  const r=await context.fetcher(c.base_url+path,{
    method:data===undefined?'GET':'POST',
    headers:{Authorization:`Bearer ${c.session_token}`,...(data===undefined?{}:{'Content-Type':'application/json'})},
    body:data===undefined?undefined:JSON.stringify(data),
    cache:'no-store',redirect:'error',credentials:'omit',referrerPolicy:'no-referrer',
    signal:signal?AbortSignal.any([signal,timeout]):timeout
  })
  // Do not surface backend errors: validation messages could contain the submitted secret.
  if(!r.ok||!context.current()||!context.ready()||signal?.aborted)throw Error('Model settings unavailable')
  const body=await r.text()
  if(body.length>16384||!context.current()||!context.ready()||signal?.aborted)throw Error('Model settings unavailable')
  return JSON.parse(body) as unknown
}
export async function getModelSettings(c:RequestContext, signal?:AbortSignal) {
  return parseModelSettings(await modelRequest(c,'/api/models/settings',undefined,signal))
}
export async function saveModelSettings(c:RequestContext, data:ModelSettingsChange, signal?:AbortSignal) {
  return parseModelSettings(await modelRequest(c,'/api/models/settings',data,signal))
}
export async function detectLocalServices(c:RequestContext, signal?:AbortSignal) {
  return parseDetectedServices(await modelRequest(c,'/api/models/detect',{},signal))
}
