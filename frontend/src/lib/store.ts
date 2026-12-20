import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { toast } from 'sonner'
import {
  api,
  type ConvertRequest,
  type ConvertResult,
  type Format,
  type Info,
  type Kind,
  type Listing,
  type Origin,
  type ServerState,
} from './api'
import { baseName, bytes, extension } from './format'

// --- settings: everything the page remembers between visits ----------------

export type Shading = 'textured' | 'solid' | 'wireframe' | 'normals'
export type Backdrop = 'slate' | 'dark' | 'light' | 'checker'
export type Channel = 'rgba' | 'rgb' | 'r' | 'g' | 'b' | 'a'
export type ViewDirection = 'front' | 'back' | 'left' | 'right' | 'top' | 'bottom'

export interface ExportOptions {
  scale: number
  origin: Origin
  recomputeNormals: boolean
  doubleSided: boolean
  unlit: boolean
  maxTextureSize: number
  findTextures: boolean
  animations: boolean
  skipHidden: boolean
}

export interface ViewOptions {
  shading: Shading
  grid: boolean
  axes: boolean
  gizmo: boolean
  stats: boolean
  bounds: boolean
  backfaces: boolean
  backdrop: Backdrop
  light: number
  lightAngle: number
  fov: number
  ortho: boolean
  turntable: boolean
  turntableSpeed: number
}

export interface TextureOptions {
  backdrop: Backdrop
  channel: Channel
  tile: boolean
  smooth: boolean
}

export interface Panels {
  files: boolean
  side: boolean
  timeline: boolean
}

const defaults = {
  theme: 'dark' as 'dark' | 'light' | 'system',
  format: 'glb' as Format,
  sort: 'name' as 'name' | 'size',
  confirmBatch: true,
  export: {
    scale: 1,
    origin: 'keep',
    recomputeNormals: false,
    doubleSided: false,
    unlit: false,
    maxTextureSize: 0,
    findTextures: true,
    animations: true,
    skipHidden: true,
  } as ExportOptions,
  view: {
    shading: 'textured',
    grid: true,
    axes: true,
    gizmo: true,
    stats: true,
    bounds: false,
    backfaces: false,
    backdrop: 'slate',
    light: 1,
    lightAngle: 35,
    fov: 40,
    ortho: false,
    turntable: false,
    turntableSpeed: 1,
  } as ViewOptions,
  texture: { backdrop: 'checker', channel: 'rgba', tile: false, smooth: false } as TextureOptions,
  panels: { files: true, side: true, timeline: true } as Panels,
}

type SettingsData = typeof defaults

interface SettingsStore extends SettingsData {
  set: (patch: Partial<SettingsData>) => void
  setExport: (patch: Partial<ExportOptions>) => void
  setView: (patch: Partial<ViewOptions>) => void
  setTexture: (patch: Partial<TextureOptions>) => void
  togglePanel: (panel: keyof Panels) => void
  reset: (part?: 'export' | 'view') => void
}

export const useSettings = create<SettingsStore>()(
  persist(
    (set) => ({
      ...defaults,
      set: (patch) => set(patch),
      setExport: (patch) => set((s) => ({ export: { ...s.export, ...patch } })),
      setView: (patch) => set((s) => ({ view: { ...s.view, ...patch } })),
      setTexture: (patch) => set((s) => ({ texture: { ...s.texture, ...patch } })),
      togglePanel: (panel) => set((s) => ({ panels: { ...s.panels, [panel]: !s.panels[panel] } })),
      reset: (part) =>
        set(part ? { [part]: defaults[part] } : { ...defaults }),
    }),
    {
      name: 'awd2gltf.settings',
      version: 1,
      // Settings saved by an older page lack newer keys: fill them from the defaults.
      merge: (saved, current) => {
        const old = (saved ?? {}) as Partial<SettingsData>
        return {
          ...current,
          ...old,
          export: { ...current.export, ...old.export },
          view: { ...current.view, ...old.view },
          texture: { ...current.texture, ...old.texture },
          panels: { ...current.panels, ...old.panels },
        }
      },
    },
  ),
)

export const exportDefaults = defaults.export

/** How many export options differ from their defaults. */
export function changedExportOptions(options: ExportOptions): number {
  return (Object.keys(defaults.export) as (keyof ExportOptions)[]).filter(
    (key) => options[key] !== defaults.export[key],
  ).length
}

// --- the scene the viewport is showing --------------------------------------

export interface SceneNode {
  id: string
  name: string
  kind: 'mesh' | 'group'
  depth: number
  parent: string | null
  vertices: number
  triangles: number
  materials: string[]
  position: [number, number, number]
  rotation: [number, number, number]
  scale: [number, number, number]
}

export interface ClipInfo {
  name: string
  duration: number
}

export interface ViewerApi {
  frame: () => void
  look: (direction: ViewDirection) => void
  seek: (time: number) => void
  screenshot: () => void
}

export interface BatchState {
  kind: Kind
  format: Format | 'png'
  total: number
  done: number
  converted: number
  failed: { path: string; error: string }[]
  running: boolean
  current: string
}

interface AppStore {
  server: ServerState | null
  offline: boolean
  kind: Kind
  query: string
  listing: Listing | null
  selected: string | null
  info: Info | null
  infoError: string | null

  model: 'idle' | 'loading' | 'ready' | 'error'
  modelError: string | null
  nodes: SceneNode[]
  size: [number, number, number] | null
  selectedNode: string | null
  hidden: Record<string, true>
  clips: ClipInfo[]
  clip: string | null
  skippedClips: Record<string, true>
  playing: boolean
  time: number
  speed: number
  loop: boolean
  viewer: ViewerApi | null

  converting: boolean
  result: ConvertResult | null
  convertError: string | null
  batch: BatchState | null

  dialog: 'settings' | 'shortcuts' | 'palette' | 'batch' | 'about' | null

  boot: () => Promise<void>
  loadFiles: () => Promise<void>
  setKind: (kind: Kind) => void
  setQuery: (query: string) => void
  select: (path: string | null) => void
  step: (delta: number) => void
  patch: (patch: Partial<AppStore>) => void
  toggleHidden: (id: string) => void
  toggleClip: (name: string) => void
  convert: () => Promise<void>
  runBatch: () => Promise<void>
  stopBatch: () => void
  open: (dialog: AppStore['dialog']) => void
}

let infoRequest: AbortController | null = null
let batchStopped = false

const sceneReset = {
  model: 'idle' as const,
  modelError: null,
  nodes: [],
  size: null,
  selectedNode: null,
  hidden: {},
  clips: [],
  clip: null,
  skippedClips: {},
  playing: false,
  time: 0,
}

/** The export options that change how the model looks, as the server names them. */
export function previewOptions(options: ExportOptions): Partial<ConvertRequest> {
  const { animations: _animations, ...rest } = optionsOf(options)
  return rest
}

function optionsOf(options: ExportOptions): Partial<ConvertRequest> {
  return {
    animations: options.animations,
    textures: options.findTextures,
    scale: options.scale,
    origin: options.origin,
    recompute_normals: options.recomputeNormals,
    double_sided: options.doubleSided,
    unlit: options.unlit,
    max_texture_size: options.maxTextureSize,
  }
}

/** Names of the hidden nodes, which an export leaves out when asked to. */
export function hiddenNames(nodes: SceneNode[], hidden: Record<string, true>): string[] {
  return nodes.filter((n) => hidden[n.id]).map((n) => n.name)
}

export const useApp = create<AppStore>()((set, get) => ({
  server: null,
  offline: false,
  kind: 'model',
  query: '',
  listing: null,
  selected: null,
  info: null,
  infoError: null,
  ...sceneReset,
  speed: 1,
  loop: true,
  viewer: null,
  converting: false,
  result: null,
  convertError: null,
  batch: null,
  dialog: null,

  boot: async () => {
    try {
      set({ server: await api.state(), offline: false })
    } catch {
      set({ offline: true })
      return
    }
    const wanted = decodeURIComponent(location.hash.slice(1))
    if (wanted) set({ kind: extension(wanted) === 'awd' ? 'model' : 'texture' })
    await get().loadFiles()
    if (wanted) get().select(wanted)
  },

  loadFiles: async () => {
    const { kind, query } = get()
    try {
      const listing = await api.files(kind, query)
      // An answer to an older question must not replace a newer one.
      if (get().kind === kind && get().query === query) set({ listing, offline: false })
    } catch {
      set({ offline: true })
    }
  },

  setKind: (kind) => {
    if (kind === get().kind) return
    set({ kind, listing: null })
    void get().loadFiles()
  },

  setQuery: (query) => {
    set({ query })
    void get().loadFiles()
  },

  select: (path) => {
    if (path === get().selected) return
    infoRequest?.abort()
    infoRequest = null
    set({ selected: path, info: null, infoError: null, result: null, convertError: null, ...sceneReset })
    history.replaceState(null, '', path ? `#${encodeURIComponent(path)}` : location.pathname)
    if (!path) return
    // A file opened from elsewhere brings the list to its own tab.
    get().setKind(extension(path) === 'awd' ? 'model' : 'texture')
    const request = (infoRequest = new AbortController())
    api
      .info(path, request.signal)
      .then((info) => get().selected === path && set({ info }))
      .catch((error: Error) => {
        if (error.name !== 'AbortError' && get().selected === path) set({ infoError: error.message })
      })
  },

  step: (delta) => {
    const { listing, selected } = get()
    const files = sortedFiles(listing, useSettings.getState().sort)
    if (!files.length) return
    const at = files.findIndex((f) => f.path === selected)
    const next = at < 0 ? (delta > 0 ? 0 : files.length - 1) : at + delta
    if (next >= 0 && next < files.length) get().select(files[next].path)
  },

  patch: (patch) => set(patch),

  toggleHidden: (id) =>
    set((s) => {
      const hidden = { ...s.hidden }
      if (hidden[id]) delete hidden[id]
      else hidden[id] = true
      return { hidden }
    }),

  toggleClip: (name) =>
    set((s) => {
      const skippedClips = { ...s.skippedClips }
      if (skippedClips[name]) delete skippedClips[name]
      else skippedClips[name] = true
      return { skippedClips }
    }),

  convert: async () => {
    const { selected, info, converting, nodes, hidden, skippedClips } = get()
    if (!selected || converting || !info) return
    const settings = useSettings.getState()
    let request: ConvertRequest
    if (info.type === 'awd') {
      const kept = info.animations.map((a) => a.name).filter((name) => !skippedClips[name])
      request = { path: selected, format: settings.format, ...optionsOf(settings.export) }
      if (settings.export.animations && kept.length < info.animations.length) {
        if (kept.length) request.clips = [...new Set(kept)]
        else request.animations = false
      }
      if (settings.export.skipHidden) request.skip_nodes = hiddenNames(nodes, hidden)
    } else if (info.type === 'atf') {
      request = { path: selected, format: 'png' }
    } else {
      return
    }
    set({ converting: true, convertError: null })
    try {
      const result = await api.convert(request)
      if (get().selected !== selected) return
      set({ result })
      // The properties panel shows the result; a toast stands in when it is closed.
      if (useSettings.getState().panels.side) return
      const size = result.files.reduce((sum, f) => sum + f.size, 0)
      toast.success(`Saved ${result.files[0].name}`, {
        description:
          result.files.length > 1
            ? `and ${result.files.length - 1} more files, ${bytes(size)} in all`
            : bytes(size),
      })
      result.warnings.forEach((warning) => toast.warning(warning))
    } catch (error) {
      if (get().selected !== selected) return
      const message = (error as Error).message
      set({ convertError: message, result: null })
      if (!useSettings.getState().panels.side) toast.error(`${baseName(selected)} was not converted`, { description: message })
    } finally {
      set({ converting: false })
    }
  },

  runBatch: async () => {
    const { kind, query } = get()
    if (get().batch?.running) return
    const settings = useSettings.getState()
    const format = kind === 'model' ? settings.format : 'png'
    batchStopped = false
    const blank: BatchState = {
      kind, format, total: 0, done: 0, converted: 0, failed: [], running: true, current: '',
    }
    set({ batch: blank })
    let files: string[]
    try {
      const listing = await api.files(kind, query, 5000)
      files = listing.files
        .filter((f) => (kind === 'model' ? true : extension(f.path) === 'atf'))
        .map((f) => f.path)
    } catch (error) {
      set({ batch: { ...blank, running: false, failed: [{ path: '', error: (error as Error).message }] } })
      return
    }
    set({ batch: { ...blank, total: files.length } })
    const options = kind === 'model' ? optionsOf(settings.export) : {}
    for (const path of files) {
      if (batchStopped) break
      set((s) => ({ batch: s.batch && { ...s.batch, current: path } }))
      let failure: { path: string; error: string } | null = null
      try {
        await api.convert({ path, format, ...options })
      } catch (error) {
        failure = { path, error: (error as Error).message }
      }
      set((s) => ({
        batch: s.batch && {
          ...s.batch,
          done: s.batch.done + 1,
          converted: s.batch.converted + (failure ? 0 : 1),
          failed: failure ? [...s.batch.failed, failure] : s.batch.failed,
        },
      }))
    }
    set((s) => ({ batch: s.batch && { ...s.batch, running: false, current: '' } }))
  },

  stopBatch: () => {
    batchStopped = true
  },

  open: (dialog) => set({ dialog }),
}))

export function sortedFiles(listing: Listing | null, sort: 'name' | 'size') {
  if (!listing) return []
  if (sort === 'name') return listing.files
  return [...listing.files].sort((a, b) => b.size - a.size || a.path.localeCompare(b.path))
}
