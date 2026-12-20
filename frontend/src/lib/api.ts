// The JSON API of `awd2gltf ui` (see docs/web-ui.md).

export type Kind = 'model' | 'texture'
export type Format = 'glb' | 'gltf' | 'obj'
export type Origin = 'keep' | 'center' | 'base'

export interface FileEntry {
  path: string
  kind: Kind
  size: number
}

export interface Listing {
  files: FileEntry[]
  total: number
  counts: { model: number; texture: number; atf: number }
}

export interface ServerState {
  version: string
  root: string
  output: string
  formats: Format[]
  /** The texture channels a model can carry, in the converter's order. */
  channels: string[]
  /** Whether the page may browse the machine's folders and open another one. */
  switchable: boolean
}

export interface Place {
  name: string
  path: string
}

export interface Folder {
  path: string
  name: string
  parent: string | null
  folders: Place[]
  /** How many .awd files sit directly in this folder. */
  models: number
  places: Place[]
}

export interface TextureRef {
  channel: string
  name: string
  path: string | null
}

export interface ModelInfo {
  type: 'awd'
  file: string
  bytes: number
  version: string
  compression: string
  metadata: Record<string, string>
  vertices: number
  triangles: number
  bounds: [number[], number[]] | null
  nodes: { name: string; depth: number; mesh: boolean; vertices: number; materials: string[]; skinned: boolean }[]
  skeletons: { name: string; joints: number }[]
  materials: { name: string; type: string; linked_textures: Record<string, string> }[]
  animations: { name: string; type: 'vertex' | 'skeleton'; frames: number; duration_ms: number; looping: boolean }[]
  textures: TextureRef[]
  skipped_blocks: Record<string, number>
}

export interface TextureInfo {
  type: 'atf' | 'image'
  file: string
  bytes: number
  format: string
  width: number
  height: number
  mipmaps?: number
  cubemap?: boolean
  mode?: string
}

export type Info = ModelInfo | TextureInfo

export interface ConvertRequest {
  path: string
  format: Format | 'png'
  animations?: boolean
  clips?: string[]
  skip_nodes?: string[]
  textures?: boolean
  scale?: number
  origin?: Origin
  recompute_normals?: boolean
  double_sided?: boolean
  unlit?: boolean
  max_texture_size?: number
  /** A file for a texture channel, or null to leave the channel empty. */
  texture_overrides?: Record<string, string | null>
  markers?: string[]
  exclude?: string[]
}

export interface ConvertResult {
  files: { path: string; name: string; size: number }[]
  folder: string
  summary: Record<string, unknown>
  warnings: string[]
}

async function read<T>(response: Response): Promise<T> {
  if (response.ok) return response.json() as Promise<T>
  let message = `${response.status} ${response.statusText}`
  try {
    message = ((await response.json()) as { error?: string }).error ?? message
  } catch {
    // not JSON: keep the status line
  }
  throw new Error(message)
}

const query = (params: Record<string, string | number>) =>
  new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString()

const post = <T>(route: string, body: unknown) =>
  fetch(route, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }).then(read<T>)

/** How a preview URL spells the options that are not one plain value. */
const REPEATED: Record<string, string> = { markers: 'marker', exclude: 'exclude' }

export const api = {
  state: () => fetch('api/state').then(read<ServerState>),
  /** The folders inside a folder of this machine; the open folder when `path` is empty. */
  browse: (path: string) => fetch(`api/browse?${query({ path })}`).then(read<Folder>),
  /** Show another folder. A file path opens its folder and comes back in `select`. */
  open: (path: string) => post<ServerState & { select: string | null }>('api/open', { path }),
  /** Files of one kind, or of every kind when `kind` is empty. */
  files: (kind: Kind | '', q: string, limit = 2000) =>
    fetch(`api/files?${query({ kind, q, limit })}`).then(read<Listing>),
  info: (path: string, signal?: AbortSignal) =>
    fetch(`api/info?${query({ path })}`, { signal }).then(read<Info>),
  convert: (body: ConvertRequest) => post<ConvertResult>('api/convert', body),
  /** The model as a GLB, built with the given conversion options. */
  previewUrl: (path: string, options: Partial<ConvertRequest> = {}) => {
    const params = new URLSearchParams({ path })
    for (const [key, value] of Object.entries(options)) {
      if (key === 'texture_overrides') {
        for (const [channel, file] of Object.entries(value as Record<string, string | null>)) {
          params.append(`tex.${channel}`, file ?? '')
        }
      } else if (key in REPEATED) {
        for (const item of value as string[]) params.append(REPEATED[key], item)
      } else {
        params.append(key, typeof value === 'boolean' ? String(Number(value)) : String(value))
      }
    }
    return `api/preview?${params}`
  },
  imageUrl: (path: string) => `api/image?${query({ path })}`,
  downloadUrl: (result: ConvertResult) =>
    result.files.length === 1
      ? `api/file?${query({ path: result.files[0].path, download: 1 })}`
      : `api/archive?${result.files.map((f) => `path=${encodeURIComponent(f.path)}`).join('&')}`,
}
