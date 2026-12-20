import {test} from 'node:test'
import assert from 'node:assert/strict'
import {cleanSSHAction, isSSHResultAction, parseSSHResult, parseSSHStatus, type SSHAction} from '../api/ssh.ts'
const key='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl'
const fingerprint='SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU'
const initial={platform:'windows',initialized:false,completed:false,client_available:true,remote_public_key:null,github_public_key:null,remote_profile:null,server_status:'unknown'}
const profile={host:'server.example.com',user:'alice',port:2222,fingerprint}
const saved={...initial,platform:'macos',initialized:true,remote_public_key:key,remote_profile:profile,server_status:'ssh_listening'}
test('SSH status accepts the public-only native setup schema and strips unrecognized data',()=>{
  assert.deepEqual(parseSSHStatus({...initial,private_key:'not shown'}),initial)
  assert.deepEqual(parseSSHStatus(saved),saved)
  for(const raw of [
    {...initial,platform:'unknown'}, {...initial,server_status:'ready'}, {...initial,initialized:'false'},
    {...saved,remote_public_key:'-----BEGIN OPENSSH PRIVATE KEY-----'},
    {...saved,github_public_key:key+'\nsecret'},
    {...saved,remote_profile:{...profile,host:'-oProxyCommand=x'}},
    {...saved,remote_profile:{...profile,port:65536}},
    {...saved,remote_profile:{...profile,fingerprint:'SHA256:invalid'}}
  ]) assert.throws(()=>parseSSHStatus(raw))
})
test('optional config path is display-only and excludes non-absolute paths and key names',()=>{
  assert.equal(parseSSHStatus({...initial,config_path:'/Users/alice/Library/Application Support/Axon/axon_ssh_config'}).config_path,'/Users/alice/Library/Application Support/Axon/axon_ssh_config')
  const windows='C:\\Users\\alice\\Axon\\axon_ssh_config'
  assert.equal(parseSSHStatus({...initial,config_path:windows}).config_path,windows)
  for(const config_path of ['relative/axon_ssh_config','/tmp/private_key','/tmp/\naxon_ssh_config',null]) assert.equal(parseSSHStatus({...initial,config_path}).config_path,null)
})
test('setup permits only predefined operations, GitHub remains separately explicit, no injected commands',()=>{
  assert.deepEqual(cleanSSHAction({action:'initialize'}),{action:'initialize'})
  assert.deepEqual(cleanSSHAction({action:'enable_github'}),{action:'enable_github'})
  assert.equal(isSSHResultAction({action:'test_github'}),true)
  assert.equal(isSSHResultAction({action:'open_server_settings'}),true)
  assert.equal(isSSHResultAction({action:'initialize'}),false)
  for(const raw of [
    {action:'run_command',command:'ssh'},
    {action:'initialize',github:true},
    {action:'open_github',url:'https://attacker.example'},
    {action:'open_server_settings',enable:true}
  ]) assert.throws(()=>cleanSSHAction(raw as SSHAction))
})
test('save remote requires explicit server key and independent fingerprint; reject injection and invalid ports',()=>{
  const action={action:'save_remote',...profile,host_key:key} as const
  assert.deepEqual(cleanSSHAction(action),action)
  assert.deepEqual(cleanSSHAction({...action,host:'::1'}),{...action,host:'::1'})
  for(const bad of [
    {...action,host:'server;echo'}, {...action,host:'name@target'}, {...action,user:'alice@other'},
    {...action,user:'-F'}, {...action,port:22.5}, {...action,port:0}, {...action,fingerprint:''},
    {...action,host_key:key+'\nssh-ed25519 another'}, {...action,host_key:''}
  ]) assert.throws(()=>cleanSSHAction(bad))
  assert.deepEqual(parseSSHResult({ok:true,message:'remote shell banner / no raw output',extra:'not shown'}),{ok:true,message:'Action succeeded.'})
  assert.throws(()=>parseSSHResult({ok:'false',message:'bad'}))
})
