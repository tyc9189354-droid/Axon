/** Only this non-sensitive UI preference is persisted; never session/model credentials. */
export const LOCALE_KEY = 'axon.locale.preference'
export type LocalePreference = 'system' | 'en' | 'zh-TW'
export type Locale = Exclude<LocalePreference, 'system'>
type StorageAccess = Pick<Storage, 'getItem' | 'setItem'>

export function normalizePreference(value: unknown): LocalePreference {
  return value === 'en' || value === 'zh-TW' ? value : 'system'
}
export function readPreference(storage: StorageAccess | undefined): LocalePreference {
  try { return normalizePreference(storage?.getItem(LOCALE_KEY)) } catch { return 'system' }
}
export function writePreference(storage: StorageAccess | undefined, preference: LocalePreference): void {
  try { storage?.setItem(LOCALE_KEY, normalizePreference(preference)) } catch { /* Current session still uses the choice. */ }
}
export function resolveLocale(preference: LocalePreference, systemLanguages: readonly string[]): Locale {
  if (preference !== 'system') return preference
  for (const language of systemLanguages) {
    const primary = language.split(/[-_]/)[0]?.toLowerCase()
    if (primary === 'zh') return 'zh-TW'
    if (primary === 'en') return 'en'
  }
  return 'en'
}
