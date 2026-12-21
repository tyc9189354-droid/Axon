import { useCallback, useEffect } from 'react'
import { create } from 'zustand'
import { readPreference, writePreference, resolveLocale, normalizePreference, type LocalePreference } from './locale.ts'
import { translate, type TranslationParams } from './translations.ts'

function storage(): Storage | undefined {
  try { return typeof window === 'undefined' ? undefined : window.localStorage } catch { return undefined }
}
function systemLanguages(): readonly string[] {
  return typeof navigator === 'undefined' ? [] : navigator.languages?.length ? navigator.languages : [navigator.language]
}
const useLocale = create<{
  preference: LocalePreference;
  languages: readonly string[];
  setPreference: (value: LocalePreference) => void;
  refreshSystem: () => void;
}>()((set)=>({
  preference: readPreference(storage()),
  languages: systemLanguages(),
  setPreference: value => {
    const preference = normalizePreference(value)
    writePreference(storage(), preference)
    set({preference})
  },
  refreshSystem: () => set({languages:systemLanguages()}),
}))

/** Mount once in App to follow OS/browser language changes and set the document language. */
export function useDocumentLocale() {
  const {locale}=useTranslation()
  const refresh=useLocale(s=>s.refreshSystem)
  useEffect(()=>{
    window.addEventListener('languagechange',refresh)
    return ()=>window.removeEventListener('languagechange',refresh)
  },[refresh])
  useEffect(()=>{document.documentElement.lang=locale},[locale])
}

export function useTranslation() {
  const preference=useLocale(s=>s.preference)
  const languages=useLocale(s=>s.languages)
  const setPreference=useLocale(s=>s.setPreference)
  const locale=resolveLocale(preference,languages)
  const t=useCallback((source:string, params?:TranslationParams, fallbackZh?:string)=>translate(locale,source,params,fallbackZh),[locale])
  return {t, locale, preference, setPreference}
}
