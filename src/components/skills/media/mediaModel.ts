// Lightweight artifact classification; no viewer code or network on ordinary runs.
import {safePath, type Artifact} from '../../../api/protocol.ts'

type Kind = 'image' | 'video' | 'audio'
type MediaInfo = {kind: Kind; mime: string; limit: number}
const imageLimit = 8 * 1024 * 1024
const streamLimit = 32 * 1024 * 1024
const extensions: Readonly<Record<string,MediaInfo>> = {
  png:{kind:'image',mime:'image/png',limit:imageLimit},
  jpg:{kind:'image',mime:'image/jpeg',limit:imageLimit},
  jpeg:{kind:'image',mime:'image/jpeg',limit:imageLimit},
  webp:{kind:'image',mime:'image/webp',limit:imageLimit},
  mp4:{kind:'video',mime:'video/mp4',limit:streamLimit},
  webm:{kind:'video',mime:'video/webm',limit:streamLimit},
  wav:{kind:'audio',mime:'audio/wav',limit:streamLimit},
  mp3:{kind:'audio',mime:'audio/mpeg',limit:streamLimit},
}
export function mediaInfo(artifact: Artifact): MediaInfo | null {
  if (!safePath(artifact.rel_path,['media_outputs'])) return null
  const ext = artifact.rel_path.match(/\.([a-z0-9]+)$/i)?.[1]?.toLowerCase()
  const info = ext ? extensions[ext] : undefined
  return info && info.kind === artifact.type ? info : null
}

// Do not trust the HTTP Content-Type or extension alone. Only permit the
// expected binary container signature; active markup (SVG, HTML) is excluded.
export async function makeMediaBlob(blob: Blob, artifact: Artifact): Promise<Blob> {
  const info = mediaInfo(artifact)
  if (!info || blob.size === 0 || blob.size > info.limit) throw Error('Unsupported media')
  const bytes = new Uint8Array(await blob.slice(0, 16).arrayBuffer())
  const match=(expected:number[],offset=0)=>expected.every((b,i)=>bytes[offset+i]===b)
  const ascii=(value:string,offset=0)=>match(Array.from(value,c=>c.charCodeAt(0)),offset)
  const valid = (() => {
    switch(info.mime){
      case 'image/png': return match([137,80,78,71,13,10,26,10])
      case 'image/jpeg': return match([255,216,255])
      case 'image/webp': return ascii('RIFF') && ascii('WEBP',8)
      case 'video/mp4': return ascii('ftyp',4)
      case 'video/webm': return match([0x1a,0x45,0xdf,0xa3])
      case 'audio/wav': return ascii('RIFF') && ascii('WAVE',8)
      case 'audio/mpeg': return ascii('ID3') || (bytes[0]===0xff && ((bytes[1]??0)&0xe0)===0xe0)
      default: return false
    }
  })()
  if (!valid) throw Error('Unsupported media')
  return blob.slice(0,blob.size,info.mime)
}
