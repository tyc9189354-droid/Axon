import {test} from 'node:test'
import assert from 'node:assert/strict'
import {parseGitHubStatus,parseGitHubPlan} from '../api/github.ts'
test('GitHub status exposes only connection and public login',()=>{
  assert.deepEqual(parseGitHubStatus({connected:true,login:'owner',access_token:'ignored'}),{connected:true,login:'owner'})
  assert.throws(()=>parseGitHubStatus({connected:true,login:'https://bad'}))
})
test('Approval binds direction destination branch exact paths and content digest',()=>{
  const p={id:'a'.repeat(24),direction:'push',repository:'owner/repo',branch:'main',head:'1'.repeat(40),message:'Update',files:[{path:'a.py',bytes:9,change:'replace',sha256:'b'.repeat(64)}]}
  assert.deepEqual(parseGitHubPlan(p),p)
  assert.throws(()=>parseGitHubPlan({...p,id:'bad'}))
  assert.throws(()=>parseGitHubPlan({...p,files:[{...p.files[0],sha256:'invalid'}]}))
})
