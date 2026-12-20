// The JSON API of `awaykit ui` (see docs/web-ui.md).

export type Kind = 'model' | 'texture' | 'effect'
export type Format = 'glb' | 'gltf' | 'obj'
/** What an ATF texture can be written as. */
export type PictureFormat = 'png' | 'webp' | 'jpeg' | 'tga' | 'dds'
/** How the textures of a model can be stored. */
export type TextureFormat = 'png' | 'webp' | 'jpeg'
export type Origin = 'keep' | 'center' | 'base'

export interface FileEntry {
  path: string
  kind: Kind
  size: number
}

export interface Counts {
  model: number
  texture: number
  effect: number
  atf: number
}

export interface Listing {
  /** One part of the files the search matches, from `offset` on. */
  files: FileEntry[]
  /** How many files of the asked kind the search matches. */
  total: number
  /** The files the search matches, by kind. */
  counts: Counts
  /** Every listed file of the folder, by kind, whatever the search. */
  all: Counts
}

export interface ServerState {
  version: string
  /** The shown folder, or null when none is open yet (the desktop application starts so). */
  root: string | null
  output: string | null
  /** The person's home folder: paths under it are shown with "~". */
  home?: string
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
  materials: { name: string; type: string; blend: string; methods: string[]; linked_textures: Record<string, string> }[]
  animations: { name: string; type: 'vertex' | 'skeleton' | 'uv'; frames: number; duration_ms: number; looping: boolean }[]
  lights: { name: string; type: 'point' | 'directional'; color: string; strength: number; casts_shadows: boolean }[]
  cameras: { name: string; projection: 'perspective' | 'orthographic'; active: boolean; near: number; far: number }[]
  sky_boxes: { name: string; faces: string[] }[]
  projectors: string[]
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

/** A particle effect: an .awp file, or a .zip archive that holds one or more. */
export interface EffectInfo {
  type: 'effect'
  file: string
  bytes: number
  name: string
  /** Seconds one run of the effect takes. */
  duration: number
  layers: { name: string; particles: number; texture: string; blend: string; found: boolean; unknown_nodes: string[] }[]
  /** The effects of an archive, and the one these facts are of. */
  effects?: string[]
  effect?: string | null
}

export type Info = ModelInfo | TextureInfo | EffectInfo

/** What the frames of an effect preview are: one picture, a grid filled row after row. */
export interface EffectFrames {
  frames: number
  /** Width and height of one frame in pixels. */
  size: number
  columns: number
  duration: number
  warnings: string[]
}

export interface EffectRenderRequest {
  path: string
  effect?: string
  frames: number
  resolution: number
  margin: number
  elevation: number
  /** Seconds from the start of the effect that are drawn; left out, all of it. */
  duration?: number
  crop: boolean
  padding: number
  sheet_columns?: number
  animated?: string
  /** Frames a second of the animated picture; left out, it plays as fast as the effect runs. */
  fps?: number
  loop?: boolean
  matte?: string
}

export interface ConvertRequest {
  path: string
  format: Format | PictureFormat
  /** Quality of a WebP or JPEG picture made from an ATF texture, 1 to 100. */
  quality?: number
  texture_format?: TextureFormat
  texture_quality?: number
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

/** The options of a sprite render, as `awaykit render` names them. */
export interface RenderRequestOptions {
  frames: number
  resolution: number
  engine: string
  samples: number
  camera_elevation: number
  camera_azimuth: number
  fov: number
  orthographic: boolean
  crop: boolean
  blend: boolean
  sheet_columns?: number
  animated?: string
  fps?: number
  loop?: boolean
  matte?: string
  animation?: string
}

export interface BlenderState {
  found: boolean
  path: string | null
  version: string | null
  error: string | null
  /** Whether the AWD import add-on is installed in this Blender. */
  addon: boolean
  /** Whether Blender runs on the machine the page is used from. */
  local: boolean
  shadings: string[]
  engines: string[]
  presets: Record<string, RenderRequestOptions & { shading: string }>
}

export interface RenderResult {
  folder: string
  /** The folder as the server names it, for a download. */
  ref: string
  name: string
  frames: string[]
  size: [number, number]
  points: string | null
  sheet: string | null
  /** The frames as one GIF, APNG or WebP that plays. */
  animated: string | null
  /** The frames a second the frames are meant to play at. */
  fps: number
  blend: string | null
}

export interface Job {
  id: string
  kind: string
  path: string
  state: 'running' | 'done' | 'failed' | 'cancelled'
  done: number
  total: number
  message: string
  warnings: string[]
  result: RenderResult | null
  error: string | null
  seconds: number
}

export type RenderRequest = Omit<ConvertRequest, 'format'> & { preset: string; render: RenderRequestOptions }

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
  /**
   * Files of one kind, or of every kind when `kind` is empty. One answer holds at most
   * 5000 of them: `offset` asks for the ones after that. `refresh` reads the folder again.
   */
  files: (kind: Kind | '', q: string, { limit = 2000, offset = 0, refresh = false } = {}) =>
    fetch(`api/files?${query({ kind, q, limit, ...(offset ? { offset } : {}), ...(refresh ? { refresh: 1 } : {}) })}`).then(read<Listing>),
  info: (path: string, signal?: AbortSignal, effect?: string | null) =>
    fetch(`api/info?${query(effect ? { path, effect } : { path })}`, { signal }).then(read<Info>),
  /** The frames of an effect as one picture, with what the grid holds. */
  effectFrames: async (path: string, options: { frames: number; resolution: number; margin: number; elevation: number; duration?: number; effect?: string | null }, signal?: AbortSignal) => {
    const { effect, ...rest } = options
    const response = await fetch(`api/effect?${query(effect ? { path, effect, ...rest } : { path, ...rest })}`, { signal })
    if (!response.ok) return read<never>(response)
    const facts = JSON.parse(response.headers.get('X-Effect') ?? '{}') as EffectFrames
    return { ...facts, sheet: await response.blob() }
  },
  renderEffect: (body: EffectRenderRequest) => post<Job>('api/effect/render', body),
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
  /** A texture no larger than `size` pixels. `stamp` changes with the file, so a kept answer is not an old one. */
  thumbnailUrl: (path: string, size: number, stamp: number) => `api/thumbnail?${query({ path, size, v: stamp })}`,
  /** A converted or rendered file; `version` keeps a newer file from being taken from the cache. */
  fileUrl: (path: string, version = '') => `api/file?${query(version ? { path, v: version } : { path })}`,
  /** Every file of a results folder as one zip. */
  folderUrl: (folder: string) => `api/archive?${query({ folder })}`,
  blender: (refresh = false) => fetch(refresh ? 'api/blender?refresh=1' : 'api/blender').then(read<BlenderState>),
  render: (body: RenderRequest) => post<Job>('api/render', body),
  job: (id: string) => fetch(`api/job?${query({ id })}`).then(read<Job>),
  jobs: () => fetch('api/jobs').then(read<{ jobs: Job[] }>),
  cancelJob: (id: string) => post<Job>('api/job/cancel', { id }),
  openInBlender: (body: Omit<ConvertRequest, 'format'>) => post<{ blender: string }>('api/blender/open', body),
  /** Show a file or folder of the served folders in the system's file manager. */
  reveal: (path: string) => post<{ path: string }>('api/reveal', { path }),
  installAddon: () => post<{ blender: string; version: string | null; addon: boolean }>('api/blender/addon', {}),
  downloadUrl: (result: ConvertResult) =>
    result.files.length === 1
      ? `api/file?${query({ path: result.files[0].path, download: 1 })}`
      : `api/archive?${result.files.map((f) => `path=${encodeURIComponent(f.path)}`).join('&')}`,
}
