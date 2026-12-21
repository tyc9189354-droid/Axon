import test from 'node:test'
import assert from 'node:assert/strict'
import { LOCALE_KEY, normalizePreference, readPreference, resolveLocale, writePreference } from '../i18n/locale.ts'
import { translate } from '../i18n/translations.ts'

test('system preference chooses first supported language, manual preference overrides it',()=>{
  assert.equal(resolveLocale('system',['zh-Hant-TW','en-US']),'zh-TW')
  assert.equal(resolveLocale('system',['ja-JP','zh-CN']),'zh-TW')
  assert.equal(resolveLocale('system',['en-GB','zh-TW']),'en')
  assert.equal(resolveLocale('system',['fr']),'en')
  assert.equal(resolveLocale('system',[]),'en')
  assert.equal(resolveLocale('en',['zh-TW']),'en')
  assert.equal(resolveLocale('zh-TW',['en-GB']),'zh-TW')
})

test('preference survives restoration, invalid value and denied storage fall back safely',()=>{
  const entries = new Map<string,string>([['other-setting','keep']])
  const storage = {getItem:(key:string)=>entries.get(key)??null,setItem:(key:string,value:string)=>entries.set(key,value)}
  assert.equal(readPreference(storage),'system')
  writePreference(storage,'zh-TW')
  assert.equal(readPreference(storage),'zh-TW')
  writePreference(storage,'system')
  assert.equal(readPreference(storage),'system')
  assert.equal(entries.get('other-setting'),'keep')
  assert.equal(entries.size,2)
  entries.set(LOCALE_KEY,'unexpected')
  assert.equal(readPreference(storage),'system')
  assert.equal(normalizePreference(null),'system')
  const denied={getItem:()=>{throw Error('denied')},setItem:()=>{throw Error('denied')}}
  assert.equal(readPreference(denied),'system')
  assert.doesNotThrow(()=>writePreference(denied,'en'))
})

test('translations preserve English, keep unknown content intact, and interpolate only provided display values',()=>{
  assert.equal(translate('en','Approve action'),'Approve action')
  assert.equal(translate('zh-TW','Approve action'),'核准操作')
  assert.equal(translate('zh-TW','Reject action'),'拒絕操作')
  assert.equal(translate('zh-TW','SSH setup'),'SSH 設定')
  assert.equal(translate('zh-TW','Enable {skill} skill',{skill:'GitHub'}),'啟用 GitHub 技能')
  assert.equal(translate('en','GitHub commit: {commit}',{commit:'abc123'}),'GitHub commit: abc123')
  assert.equal(translate('zh-TW','GitHub commit: {commit}',{commit:'abc123'}),'GitHub 提交：abc123')
  assert.equal(translate('zh-TW','Use {thing}'),'Use {thing}')
  assert.equal(translate('zh-TW','Current version {v}',{v:'1.2.3'},'目前版本 {v}'),'目前版本 1.2.3')
  assert.equal(translate('zh-TW','constructor'),'constructor')
  assert.equal(translate('zh-TW','Unknown user or provider text'),'Unknown user or provider text')
})
