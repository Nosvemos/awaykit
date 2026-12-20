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

export const api = {
  state: () => fetch('api/state').then(read<ServerState>),
  /** Files of one kind, or of every kind when `kind` is empty. */
  files: (kind: Kind | '', q: string, limit = 2000) =>
    fetch(`api/files?${query({ kind, q, limit })}`).then(read<Listing>),
  info: (path: string, signal?: AbortSignal) =>
    fetch(`api/info?${query({ path })}`, { signal }).then(read<Info>),
  convert: (body: ConvertRequest) =>
    fetch('api/convert', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }).then(read<ConvertResult>),
  /** The model as a GLB, built with the given conversion options. */
  previewUrl: (path: string, options: Partial<ConvertRequest> = {}) =>
    `api/preview?${query({
      path,
      ...Object.fromEntries(
        Object.entries(options).map(([key, value]) => [key, typeof value === 'boolean' ? Number(value) : String(value)]),
      ),
    })}`,
  imageUrl: (path: string) => `api/image?${query({ path })}`,
  downloadUrl: (result: ConvertResult) =>
    result.files.length === 1
      ? `api/file?${query({ path: result.files[0].path, download: 1 })}`
      : `api/archive?${result.files.map((f) => `path=${encodeURIComponent(f.path)}`).join('&')}`,
}
