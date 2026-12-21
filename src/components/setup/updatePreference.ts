/** A convenience-only preference: no update trust or credentials are stored. */
export const UPDATE_CHECK_KEY = 'axon.updates.check-on-start'
type PreferenceStorage = Pick<Storage, 'getItem' | 'setItem'>

/** A new installation checks for updates at startup. If storage is inaccessible
 * or malformed, fail closed: keep manual update checks available. */
export function readAutoCheck(storage: PreferenceStorage | undefined): boolean {
  if (!storage) return false
  try {
    const value = storage.getItem(UPDATE_CHECK_KEY)
    return value === null || value === 'on'
  } catch {
    return false
  }
}

/** Whether the preference was durably saved. */
export function writeAutoCheck(storage: PreferenceStorage | undefined, enabled: boolean): boolean {
  if (!storage) return false
  try {
    storage.setItem(UPDATE_CHECK_KEY, enabled ? 'on' : 'off')
    return true
  } catch {
    return false
  }
}

export function hasActiveTasks(threads: Record<string, {status: string}>): boolean {
  return Object.values(threads).some(thread=>thread.status==='running'||thread.status==='awaiting_approval')
}
