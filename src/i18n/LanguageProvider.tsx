import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { LANGUAGE_KEY, resolveLocale, translate, validPreference, type LanguagePreference, type Locale } from './catalog.ts'

type I18n = {preference: LanguagePreference; locale: Locale; setPreference: (value:LanguagePreference)=>void; t:(source:string, values?:Record<string,string>)=>string}
const Context = createContext<I18n | null>(null)
export function LanguageProvider({children}:{children:ReactNode}) {
  const [preference,setPreference] = useState<LanguagePreference>(()=> {
    try{return validPreference(localStorage.getItem(LANGUAGE_KEY))}catch{return 'system'}
  })
  const [system,setSystem] = useState(navigator.language)
  useEffect(()=>{
    const update=()=>setSystem(navigator.language)
    window.addEventListener('languagechange',update)
    return()=>window.removeEventListener('languagechange',update)
  },[])
  const locale=resolveLocale(preference,system)
  useEffect(()=>{document.documentElement.lang=locale;try{localStorage.setItem(LANGUAGE_KEY,preference)}catch{/* private storage */}},[locale,preference])
  return <Context.Provider value={{preference,locale,setPreference,t:(source,values)=>translate(locale,source,values)}}>{children}</Context.Provider>
}
export function useI18n() {
  const value=useContext(Context)
  if(!value)throw Error('LanguageProvider missing')
  return value
}
export function LanguageSelect(){
  const {preference,setPreference,t}=useI18n()
  return <select className="language-select" aria-label={t('Language')} value={preference} onChange={e=>setPreference(validPreference(e.target.value))}>
    <option value="system">{t('Follow system')}</option><option value="en">English</option><option value="zh-TW">繁體中文</option>
  </select>
}
