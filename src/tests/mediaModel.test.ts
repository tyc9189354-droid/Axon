import {test} from 'node:test'
import assert from 'node:assert/strict'
import {makeMediaBlob,mediaInfo} from '../components/skills/media/mediaModel.ts'
import {prepareMediaRun} from '../stores/mediaMode.ts'
import type {Artifact,Skill} from '../api/protocol.ts'
const info=(type:string,rel_path:string):Artifact=>({type,rel_path,description:'Local media artifact'})
const ready: Skill = {id:'media',name:'Media',description:'Ready',dependencies_ready:true}

test('viewer requires matching allowlisted type, extension and workspace area',()=>{
  for(const [kind,path,mime] of [
    ['image','frame.PNG','image/png'],['image','frame.jpg','image/jpeg'],['image','frame.webp','image/webp'],
    ['video','clip.mp4','video/mp4'],['video','clip.webm','video/webm'],
    ['audio','sound.mp3','audio/mpeg'],['audio','sound.wav','audio/wav'],
  ]) assert.equal(mediaInfo(info(kind!,`media_outputs/run/${path}`))?.mime,mime)
  for (const artifact of [
    info('video','media_outputs/clip.html'),info('image','media_outputs/f.svg'),info('image','media_outputs/f.mp4'),
    info('file','media_outputs/f.png'),info('image','documents/f.png'),info('image','media_outputs/../f.png'),
    info('audio','https://example.com/file.wav'),info('image','media_outputs/a.png/secret'),info('subtitle','media_outputs/captions.srt')
  ]) assert.equal(mediaInfo(artifact),null)
})

test('media preview accepts only bounded binary signatures and retags without trusting transport MIME',async()=>{
  const png=info('image','media_outputs/shot.png')
  const bytes=new Uint8Array([137,80,78,71,13,10,26,10,1])
  const blob=await makeMediaBlob(new Blob([bytes],{type:'application/octet-stream'}),png)
  assert.equal(blob.type,'image/png')
  assert.deepEqual(new Uint8Array(await blob.arrayBuffer()),bytes)
  const fake=new Blob(['<svg onload="evil()"/>'],{type:'image/png'})
  await assert.rejects(makeMediaBlob(fake,png))
  await assert.rejects(makeMediaBlob(new Blob([]),png))
  await assert.rejects(makeMediaBlob(new Blob([bytes,new Uint8Array(8*1024*1024)]),png))
  await assert.rejects(makeMediaBlob(new Blob([bytes]),info('image','projects/f.png')))
  const mp4=await makeMediaBlob(new Blob([new Uint8Array([0,0,0,16]),'ftypisom','0000']),info('video','media_outputs/clip.mp4'))
  assert.equal(mp4.type,'video/mp4')
  const wav=await makeMediaBlob(new Blob(['RIFF0000WAVEfmt ']),info('audio','media_outputs/speech.wav'))
  assert.equal(wav.type,'audio/wav')
  await assert.rejects(makeMediaBlob(new Blob(['RIFF0000WAVEfmt ']),info('image','media_outputs/f.webp')))
})

test('slash activates only ready Media skill, preserves ordinary prompt and disallows private attachments',()=>{
  const ordinary=prepareMediaRun([],'Make a media presentation',['documents/notes.pdf'],[ready])
  assert.deepEqual(ordinary,{ok:true,prompt:'Make a media presentation',active_skills:[]})
  assert.deepEqual(prepareMediaRun([],'  /media  A short video  ',[],[ready]),{ok:true,prompt:'A short video',active_skills:['media']})
  assert.deepEqual(prepareMediaRun(['media'],'A short video',[],[ready]),{ok:true,prompt:'A short video',active_skills:['media']})
  assert.equal(prepareMediaRun([],'/media video',[],[]).ok,false)
  assert.equal(prepareMediaRun([],'/media video',[],[{...ready,dependencies_ready:false}]).ok,false)
  assert.equal(prepareMediaRun([],'/media',[],[ready]).ok,false)
  assert.equal(prepareMediaRun([],'/media '+'x'.repeat(2001),[],[ready]).ok,false)
  assert.equal(prepareMediaRun([],'/media video',['documents/sensitive.pdf'],[ready]).ok,false)
  assert.equal(prepareMediaRun(['media'],'local video',['documents/sensitive.pdf'],[ready]).ok,false)
  assert.deepEqual(prepareMediaRun([],'/mediax',[],[{...ready,dependencies_ready:false}]),{ok:true,prompt:'/mediax',active_skills:[]})
})

test('explicit GitHub slash enables only GitHub, rejects attachments and mixed skills',()=>{
  const github={id:'github',name:'GitHub',description:'GitHub',dependencies_ready:true}
  assert.deepEqual(prepareMediaRun([],'/github clone owner/repo',[],[github]),{ok:true,prompt:'clone owner/repo',active_skills:['github']})
  assert.equal(prepareMediaRun([],'/github clone owner/repo',['documents/secret.txt'],[github]).ok,false)
  assert.equal(prepareMediaRun(['media'],'/github clone owner/repo',[],[github]).ok,false)
  assert.equal(prepareMediaRun([],'/github clone owner/repo',[],[]).ok,false)
})
