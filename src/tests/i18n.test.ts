import assert from 'node:assert/strict'
import {test} from 'node:test'
import {resolveLocale, translate, validPreference} from '../i18n/catalog.ts'

test('language preference follows the OS or respects manual choice',()=>{
  assert.equal(resolveLocale('system','zh-TW'),'zh-TW')
  assert.equal(resolveLocale('system','zh-CN'),'zh-TW')
  assert.equal(resolveLocale('system','en-US'),'en')
  assert.equal(resolveLocale('system','ja-JP'),'en')
  assert.equal(resolveLocale('en','zh-TW'),'en')
  assert.equal(resolveLocale('zh-TW','en-US'),'zh-TW')
  assert.equal(validPreference(null),'system')
  assert.equal(validPreference('invalid'),'system')
})
test('catalog translates UI, interpolates data and preserves unknown text',()=>{
  assert.equal(translate('zh-TW','Send'),'傳送')
  assert.equal(translate('en','Send'),'Send')
  assert.equal(translate('zh-TW','Signed Axon {version} is available.',{version:'0.2.1'}),'已簽章的 Axon 0.2.1 可供更新。')
  assert.equal(translate('zh-TW','Unlisted user message'),'Unlisted user message')
  assert.equal(translate('zh-TW','{constructor}'),'{constructor}')
})
