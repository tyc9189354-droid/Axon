import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { hasActiveTasks, readAutoCheck, UPDATE_CHECK_KEY, writeAutoCheck } from '../components/setup/updatePreference.ts'

function inMemory(){
  const entries=new Map<string,string>()
  return {
    getItem: (key:string)=>entries.get(key)??null,
    setItem: (key:string,value:string)=>{entries.set(key,value)},
  }
}
test('startup check default is enabled; an explicit opt-out survives future reads',()=>{
  const storage=inMemory()
  assert.equal(readAutoCheck(storage),true)
  assert.equal(writeAutoCheck(storage,false),true)
  assert.equal(storage.getItem(UPDATE_CHECK_KEY),'off')
  assert.equal(readAutoCheck(storage),false)
  assert.equal(writeAutoCheck(storage,true),true)
  assert.equal(readAutoCheck(storage),true)
})
test('malformed/unavailable preference storage fails closed without blocking manual checks',()=>{
  const storage=inMemory()
  storage.setItem(UPDATE_CHECK_KEY,'unexpected')
  assert.equal(readAutoCheck(storage),false)
  assert.equal(readAutoCheck(undefined),false)
  const denied={getItem:()=>{throw Error('blocked')},setItem:()=>{throw Error('blocked')}}
  assert.equal(readAutoCheck(denied),false)
  assert.equal(writeAutoCheck(denied,true),false)
  assert.equal(writeAutoCheck(undefined,false),false)
})
test('any observed active or approval-pending task blocks updates',()=>{
  assert.equal(hasActiveTasks({a:{status:'completed'},b:{status:'idle'}}),false)
  assert.equal(hasActiveTasks({a:{status:'running'},b:{status:'completed'}}),true)
  assert.equal(hasActiveTasks({a:{status:'awaiting_approval'}}),true)
})
