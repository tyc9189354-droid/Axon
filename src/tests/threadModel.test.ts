import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  addThread, appendMockExchange, initialStudio, selectThread, setMediaEnabled, setMode,
} from '../stores/threadModel.ts'

test('new sessions are isolated and conservative by default', () => {
  const state = initialStudio('thread-a')
  const next = addThread(state, 'thread-b')
  assert.equal(next.activeThreadId, 'thread-b')
  assert.equal(next.threads['thread-b']?.mode, 'local_only')
  assert.deepEqual(next.threads['thread-b']?.active_skills, [])
  assert.equal(state.threads['thread-b'], undefined)
  assert.equal(selectThread(next, 'thread-a').activeThreadId, 'thread-a')
  assert.equal(selectThread(next, 'unknown'), next)
})

test('mode and skill activation are scoped to thread', () => {
  let state = addThread(initialStudio('thread-a'), 'thread-b')
  state = setMode(state, 'thread-a', 'gemini_only')
  state = setMediaEnabled(state, 'thread-a', true)
  assert.equal(state.threads['thread-a']?.mode, 'gemini_only')
  assert.deepEqual(state.threads['thread-a']?.active_skills, ['media'])
  assert.deepEqual(state.threads['thread-b']?.active_skills, [])
  assert.equal(state.threads['thread-b']?.mode, 'local_only')
  state = setMediaEnabled(state, 'thread-a', false)
  assert.deepEqual(state.threads['thread-a']?.active_skills, [])
})

test('preview messages do not leak between threads and explicitly say no model calls', () => {
  const baseline = addThread(initialStudio('thread-a'), 'thread-b')
  const state = appendMockExchange(baseline, 'thread-a', '  Read a document  ', 'user-1', 'preview-1')
  assert.equal(state.threads['thread-a']?.title, 'Read a document')
  assert.equal(state.threads['thread-a']?.messages[0]?.text, 'Read a document')
  assert.match(state.threads['thread-a']?.messages[1]?.text ?? '', /No request was sent/)
  assert.deepEqual(state.threads['thread-b']?.messages, [])
  assert.deepEqual(baseline.threads['thread-a']?.messages, [])
})

test('blank or unknown-session submissions are no-ops', () => {
  const state = initialStudio('thread-a')
  assert.equal(appendMockExchange(state, 'thread-a', '  ', 'x', 'y'), state)
  assert.equal(appendMockExchange(state, 'missing', 'test', 'x', 'y'), state)
  assert.equal(addThread(state, 'thread-a'), state)
})
