import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { toast } from 'sonner'
import {
  api,
  type BlenderState,
  type ConvertRequest,
  type ConvertResult,
  type Format,
  type Info,
  type Job,
  type Kind,
  type Listing,
  type Origin,
  type PictureFormat,
  type ServerState,
  type TextureFormat,
} from './api'
import { listenToDesktop } from './desktop'
import { baseName, bytes, contents, count, extension, kindOf, stem } from './format'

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
  /** Name prefixes of the objects written as empty marker nodes, separated by commas. */
  markers: string
  /** Name patterns of the objects left out, separated by commas. */
  exclude: string
  /** How the textures of the model are stored. */
  textureFormat: TextureFormat
  textureQuality: number
}

/** What an ATF texture is written as. */
export interface PictureSettings {
  format: PictureFormat
  quality: number
}

/** The frames as one picture that plays, and what is behind them in it. */
export type AnimatedFormat = 'none' | 'gif' | 'apng' | 'webp'
export type Matte = 'clear' | 'black' | 'white'
export interface AnimatedSettings {
  animated: AnimatedFormat
  /** Frames a second. */
  fps: number
  loop: boolean
  matte: Matte
}

const MATTES: Record<Matte, string | null> = { clear: null, black: '#000000', white: '#ffffff' }

/** The part of a render request that asks for the animated picture. */
function animatedRequest(options: AnimatedSettings, ownSpeed = false) {
  if (options.animated === 'none') return {}
  const matte = MATTES[options.matte]
  return {
    animated: options.animated,
    loop: options.loop,
    ...(ownSpeed ? {} : { fps: options.fps }),
    ...(matte ? { matte } : {}),
  }
}

/** How the frames of a particle effect are drawn. */
export interface EffectSettings extends AnimatedSettings {
  frames: number
  resolution: number
  margin: number
  /** Degrees the camera stands above the front view of the effect. */
  elevation: number
  /** Draw the effect to its end; off, only its first `length` seconds. */
  whole: boolean
  length: number
  crop: boolean
  padding: number
  sheet: boolean
  columns: number
  /** Play the animated picture as fast as the effect runs, whatever `fps` says. */
  ownSpeed: boolean
  backdrop: Backdrop
}

/** How Blender renders the sprites of a model. */
export interface RenderSettings extends AnimatedSettings {
  preset: string
  frames: number
  resolution: number
  engine: string
  samples: number
  elevation: number
  azimuth: number
  fov: number
  orthographic: boolean
  crop: boolean
  sheet: boolean
  columns: number
  blend: boolean
}

export interface ViewOptions {
  shading: Shading
  grid: boolean
  axes: boolean
  gizmo: boolean
  stats: boolean
  bounds: boolean
  bones: boolean
  backfaces: boolean
  /** Line drawings where the scene's lights and cameras stand. */
  marks: boolean
  /** Light the model with the scene's own lights, when it has any. */
  sceneLights: boolean
  sky: boolean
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
  /** How the texture list is drawn: a line for each file, or a grid of pictures. */
  textureList: 'list' as 'list' | 'grid',
  confirmBatch: true,
  /** Folders opened lately, newest first. */
  recent: [] as string[],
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
    markers: '',
    exclude: '',
    textureFormat: 'png',
    textureQuality: 90,
  } as ExportOptions,
  picture: { format: 'png', quality: 90 } as PictureSettings,
  effect: {
    frames: 30,
    resolution: 256,
    margin: 1.2,
    elevation: 45,
    whole: true,
    length: 1,
    crop: false,
    padding: 4,
    sheet: false,
    columns: 6,
    animated: 'none',
    ownSpeed: true,
    fps: 30,
    loop: true,
    matte: 'clear',
    backdrop: 'dark',
  } as EffectSettings,
  render: {
    preset: 'studio',
    frames: 36,
    resolution: 512,
    engine: 'eevee',
    samples: 64,
    elevation: 30,
    azimuth: -90,
    fov: 35,
    orthographic: false,
    crop: true,
    sheet: false,
    columns: 6,
    animated: 'none',
    fps: 12,
    loop: true,
    matte: 'clear',
    blend: false,
  } as RenderSettings,
  view: {
    shading: 'textured',
    grid: true,
    axes: true,
    gizmo: true,
    stats: true,
    bounds: false,
    bones: false,
    backfaces: false,
    marks: true,
    sceneLights: true,
    sky: true,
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
  setRender: (patch: Partial<RenderSettings>) => void
  setView: (patch: Partial<ViewOptions>) => void
  setTexture: (patch: Partial<TextureOptions>) => void
  setPicture: (patch: Partial<PictureSettings>) => void
  setEffect: (patch: Partial<EffectSettings>) => void
  togglePanel: (panel: keyof Panels) => void
  reset: (part?: 'export' | 'view' | 'render' | 'effect') => void
}

const SETTINGS = 'awaykit.settings'
const FORMER_SETTINGS = 'awd2gltf.settings'

// What was saved while the project was called awd2gltf moves to the new name, once.
try {
  const former = localStorage.getItem(FORMER_SETTINGS)
  if (former !== null) {
    if (localStorage.getItem(SETTINGS) === null) localStorage.setItem(SETTINGS, former)
    localStorage.removeItem(FORMER_SETTINGS)
  }
} catch {
  // No storage to read: nothing to move.
}

export const useSettings = create<SettingsStore>()(
  persist(
    (set) => ({
      ...defaults,
      set: (patch) => set(patch),
      setExport: (patch) => set((s) => ({ export: { ...s.export, ...patch } })),
      setRender: (patch) => set((s) => ({ render: { ...s.render, ...patch } })),
      setView: (patch) => set((s) => ({ view: { ...s.view, ...patch } })),
      setTexture: (patch) => set((s) => ({ texture: { ...s.texture, ...patch } })),
      setPicture: (patch) => set((s) => ({ picture: { ...s.picture, ...patch } })),
      setEffect: (patch) => set((s) => ({ effect: { ...s.effect, ...patch } })),
      togglePanel: (panel) => set((s) => ({ panels: { ...s.panels, [panel]: !s.panels[panel] } })),
      // The recent folders are not a preference: a reset keeps them.
      reset: (part) =>
        set((s) =>
          part === 'effect'
            ? { effect: { ...defaults.effect, backdrop: s.effect.backdrop } } // the backdrop is how it is shown, not drawn
            : part
              ? { [part]: defaults[part] }
              : { ...defaults, recent: s.recent },
        ),
    }),
    {
      name: SETTINGS,
      version: 1,
      // Settings saved by an older page lack newer keys: fill them from the defaults.
      merge: (saved, current) => {
        const old = (saved ?? {}) as Partial<SettingsData>
        return {
          ...current,
          ...old,
          export: { ...current.export, ...old.export },
          render: { ...current.render, ...old.render },
          view: { ...current.view, ...old.view },
          texture: { ...current.texture, ...old.texture },
          picture: { ...current.picture, ...old.picture },
          effect: { ...current.effect, ...old.effect },
          panels: { ...current.panels, ...old.panels },
        }
      },
    },
  ),
)

export const exportDefaults = defaults.export
export const renderDefaults = defaults.render
export const effectDefaults = defaults.effect

/** How many options of an effect's frames differ from their defaults; the backdrop is not one. */
export function changedEffectOptions(options: EffectSettings): number {
  return (Object.keys(defaults.effect) as (keyof EffectSettings)[]).filter(
    (key) => key !== 'backdrop' && options[key] !== defaults.effect[key],
  ).length
}

/** How many render options differ from their defaults. */
export function changedRenderOptions(options: RenderSettings): number {
  return (Object.keys(defaults.render) as (keyof RenderSettings)[]).filter(
    (key) => options[key] !== defaults.render[key],
  ).length
}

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
  kind: 'mesh' | 'group' | 'bone' | 'marker' | 'light' | 'camera'
  /** What a light or a camera is set to, as label and value. */
  facts?: [string, string][]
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
  /** Stand where a camera of the scene stands, by its outliner id. */
  through: (id: string) => void
  screenshot: () => void
}

export interface BatchState {
  kind: Kind
  format: Format | PictureFormat
  total: number
  done: number
  converted: number
  failed: { path: string; error: string }[]
  running: boolean
  current: string
}

export type SideTab = 'export' | 'object' | 'render' | 'file'
/** What a narrow window shows one at a time: the list, the view or the details. */
export type Pane = 'files' | 'view' | 'details'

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
  /** Whether the model on screen brings a sky box. */
  sky: boolean
  selectedNode: string | null
  hidden: Record<string, true>
  /** Outliner rows whose open or closed state was flipped by hand. */
  flipped: Record<string, true>
  /** Texture files chosen by hand for this model, by channel; null leaves the channel empty. */
  textures: Record<string, string | null>
  clips: ClipInfo[]
  clip: string | null
  skippedClips: Record<string, true>
  playing: boolean
  time: number
  speed: number
  loop: boolean
  viewer: ViewerApi | null
  /** Fits what a view other than the 3D one shows, a texture, to its room. */
  fitView: (() => void) | null

  converting: boolean
  result: ConvertResult | null
  convertError: string | null
  batch: BatchState | null

  /** The tab the properties panel shows. */
  tab: SideTab
  /** What the server knows of Blender; null until it has answered. */
  blender: BlenderState | null
  /** The latest sprite render, running or finished. */
  job: Job | null
  renderError: string | null
  /** The clip the sprites play, or null for a still model. */
  renderClip: string | null
  /** The effect shown of an archive that holds several; null for the one the server starts with. */
  effectName: string | null
  /** What is being asked of Blender right now. */
  asking: 'open' | 'addon' | 'find' | null

  /** Whether the window is narrow and shows one pane at a time. */
  compact: boolean
  /** The pane a narrow window was put on by hand, and the file that was open then. */
  pane: { pane: Pane; selected: string | null }

  dialog: 'settings' | 'shortcuts' | 'palette' | 'batch' | 'about' | 'folder' | 'texture' | null
  /** The channel the texture picker is choosing a file for. */
  picking: string | null

  boot: () => Promise<void>
  loadFiles: () => Promise<void>
  /** Read the folder again, past the few seconds the server keeps its list for, and say what is in it. */
  refreshFiles: () => Promise<void>
  setKind: (kind: Kind) => void
  setQuery: (query: string) => void
  select: (path: string | null) => void
  /** Show another effect of the open archive. */
  setEffectName: (name: string) => void
  step: (delta: number) => void
  patch: (patch: Partial<AppStore>) => void
  toggleHidden: (id: string) => void
  toggleFlipped: (id: string) => void
  toggleClip: (name: string) => void
  /** Choose a file for a channel, null for none, or undefined to go back to the found one. */
  setTexture: (channel: string, file: string | null | undefined) => void
  pickTexture: (channel: string) => void
  /**
   * Show another folder. False when it was not opened, which a running batch also
   * causes. `quiet` leaves out the message that says why.
   */
  openFolder: (path: string, quiet?: boolean) => Promise<boolean>
  convert: () => Promise<void>
  runBatch: () => Promise<void>
  stopBatch: () => void
  loadBlender: (refresh?: boolean) => Promise<void>
  showRender: () => void
  render: () => Promise<void>
  /** Draw the frames of the open particle effect. */
  renderEffect: () => Promise<void>
  cancelRender: () => Promise<void>
  openInBlender: () => Promise<void>
  installAddon: () => Promise<void>
  open: (dialog: AppStore['dialog']) => void
}

let infoRequest: AbortController | null = null
let batchStopped = false
let watched: string | null = null

/** How many files one answer of the server's list holds at most. */
const LIST_PART = 5000
/** How many answers in a row a running job may fail to give before it is taken for lost. */
const MISSES = 8
const narrow = window.matchMedia('(max-width: 760px)')

const sceneReset = {
  model: 'idle' as const,
  modelError: null,
  nodes: [],
  size: null,
  sky: false,
  selectedNode: null,
  hidden: {},
  flipped: {},
  textures: {},
  clips: [],
  clip: null,
  skippedClips: {},
  playing: false,
  time: 0,
  renderClip: null,
  renderError: null,
  effectName: null,
}

/** The export options that change how the model looks, as the server names them. */
export function previewOptions(
  options: ExportOptions,
  textures: Record<string, string | null> = {},
): Partial<ConvertRequest> {
  // The view shows the model the same whatever its textures are stored as.
  const { animations: _animations, texture_format: _format, texture_quality: _quality, ...rest } = optionsOf(options)
  return Object.keys(textures).length ? { ...rest, texture_overrides: textures } : rest
}

/** The names in a comma-separated option. */
export const nameList = (text: string) =>
  text
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean)

/** `format` is the file the model goes into: an OBJ material cannot name WebP textures. */
function optionsOf(options: ExportOptions, format?: Format): Partial<ConvertRequest> {
  const markers = nameList(options.markers)
  const exclude = nameList(options.exclude)
  const stored = format === 'obj' && options.textureFormat === 'webp' ? 'png' : options.textureFormat
  return {
    ...(markers.length ? { markers } : {}),
    ...(exclude.length ? { exclude } : {}),
    ...(stored === 'png' ? {} : { texture_format: stored, texture_quality: options.textureQuality }),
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
  fitView: null,
  converting: false,
  result: null,
  convertError: null,
  batch: null,
  tab: 'export',
  blender: null,
  job: null,
  asking: null,
  compact: narrow.matches,
  pane: { pane: 'files', selected: null },
  dialog: null,
  picking: null,

  boot: async () => {
    try {
      const server = await api.state()
      set({ server, offline: false })
      if (server.root) remember(server.root)
    } catch {
      set({ offline: true })
      return
    }
    listenToDesktop((path) => void get().openFolder(path))
    // Started without a folder: go back to the one that was open last time, if it is still there.
    const last = useSettings.getState().recent[0]
    if (get().server?.root === null && get().server?.switchable && last) await get().openFolder(last, true)
    void get().loadBlender()
    // A render started before the page was reloaded is still running: follow it again.
    api
      .jobs()
      .then(({ jobs }) => {
        const job = jobs.filter((j) => j.kind === 'render').at(-1)
        if (!job || get().job) return
        set({ job })
        if (job.state === 'running') void watch(job.id)
      })
      .catch(() => {})
    const wanted = hashPath()
    if (wanted) set({ kind: kindOf(wanted) })
    await get().loadFiles()
    if (wanted) get().select(wanted)
    // A link to another file, or the back button, opens that file.
    window.addEventListener('hashchange', () => get().select(hashPath() || null))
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

  refreshFiles: async () => {
    const { kind, query, server } = get()
    if (server?.root === null) {
      toast.info('No folder is open yet', { description: 'Open a folder to list its files.' })
      return
    }
    const before = get().listing?.all
    try {
      const listing = await api.files(kind, query, { refresh: true })
      if (get().kind === kind && get().query === query) set({ listing, offline: false })
      const total = (counts: typeof listing.all) => counts.model + counts.texture + counts.effect
      const more = before ? total(listing.all) - total(before) : 0
      toast.success('The folder was read again', {
        description: `${contents(listing.all)} listed${
          more > 0 ? `, ${count(more)} more than before` : more < 0 ? `, ${count(-more)} fewer than before` : ''
        }.`,
      })
    } catch (error) {
      set({ offline: true })
      toast.error('The folder could not be read again', { description: (error as Error).message })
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
    get().setKind(kindOf(path))
    loadInfo(path, null)
  },

  setEffectName: (name) => {
    const { selected, effectName } = get()
    if (!selected || name === effectName) return
    set({ effectName: name, infoError: null })
    loadInfo(selected, name)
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

  toggleFlipped: (id) =>
    set((s) => {
      const flipped = { ...s.flipped }
      if (flipped[id]) delete flipped[id]
      else flipped[id] = true
      return { flipped }
    }),

  setTexture: (channel, file) =>
    set((s) => {
      const textures = { ...s.textures }
      if (file === undefined) delete textures[channel]
      else textures[channel] = file
      return { textures, result: null }
    }),

  pickTexture: (channel) => set({ picking: channel, dialog: 'texture' }),

  openFolder: async (path, quiet = false) => {
    if (folderHeld(quiet)) return false
    try {
      const { select, ...server } = await api.open(path)
      infoRequest?.abort()
      set({
        server, offline: false, listing: null, query: '', selected: null, info: null, infoError: null,
        result: null, convertError: null, batch: get().batch?.running ? get().batch : null, ...sceneReset,
      })
      history.replaceState(null, '', location.pathname)
      if (server.root) remember(server.root)
      if (select) set({ kind: kindOf(select) })
      await get().loadFiles()
      if (select) get().select(select)
      return true
    } catch (error) {
      if (!quiet) toast.error('The folder could not be opened', { description: (error as Error).message })
      return false
    }
  },

  toggleClip: (name) =>
    set((s) => {
      const skippedClips = { ...s.skippedClips }
      if (skippedClips[name]) delete skippedClips[name]
      else skippedClips[name] = true
      return { skippedClips }
    }),

  convert: async () => {
    const { selected, info, converting } = get()
    if (!selected || converting || !info) return
    const settings = useSettings.getState()
    let request: ConvertRequest
    if (info.type === 'awd') {
      request = { ...modelRequest(selected, settings.format), format: settings.format }
    } else if (info.type === 'atf') {
      request = { path: selected, ...pictureRequest(settings.picture) }
    } else {
      return
    }
    set({ converting: true, convertError: null })
    try {
      const result = await api.convert(request)
      if (get().selected !== selected) return
      set({ result })
      // The properties panel shows the result; a toast stands in when it is not on screen.
      if (resultShown()) return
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
      if (!resultShown()) toast.error(`${baseName(selected)} was not converted`, { description: message })
    } finally {
      set({ converting: false })
    }
  },

  runBatch: async () => {
    const { kind, query } = get()
    // Effects are drawn by render jobs, and the server runs one of those at a time.
    if (get().batch?.running || (kind === 'effect' && get().job?.state === 'running')) return
    const settings = useSettings.getState()
    const format = kind === 'model' ? settings.format : kind === 'effect' ? 'png' : settings.picture.format
    batchStopped = false
    const blank: BatchState = {
      kind, format, total: 0, done: 0, converted: 0, failed: [], running: true, current: '',
    }
    set({ batch: blank })
    const files: string[] = []
    try {
      // The server answers with a part of a long list: ask until every file is here.
      for (let listed = 0, total = 1; listed < total && !batchStopped; ) {
        const listing = await api.files(kind, query, { limit: LIST_PART, offset: listed })
        for (const file of listing.files) {
          if (kind !== 'texture' || extension(file.path) === 'atf') files.push(file.path)
        }
        if (!listing.files.length) break
        listed += listing.files.length
        total = listing.total
      }
    } catch (error) {
      set({ batch: { ...blank, running: false, failed: [{ path: '', error: (error as Error).message }] } })
      return
    }
    set({ batch: { ...blank, total: files.length } })
    const options = kind === 'model' ? optionsOf(settings.export, settings.format) : pictureRequest(settings.picture)
    const drawn = new Map<string, string>()
    for (const path of files) {
      if (batchStopped) break
      set((s) => ({ batch: s.batch && { ...s.batch, current: path } }))
      let failure: { path: string; error: string } | null = null
      try {
        if (kind !== 'effect') await api.convert({ path, format, ...options })
        else if (!(await drawEffects(path, settings.effect, drawn))) break // stopped part of the way through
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

  loadBlender: async (refresh = false) => {
    if (refresh) set({ asking: 'find' })
    try {
      set({ blender: await api.blender(refresh) })
    } catch {
      // the server is not answering: the status bar says so
    } finally {
      if (refresh) set({ asking: null })
    }
  },

  showRender: () => {
    const settings = useSettings.getState()
    if (!settings.panels.side) settings.togglePanel('side')
    // A narrow window goes to its details pane, where the tab is.
    set({ tab: 'render', pane: { pane: 'details', selected: get().selected } })
  },

  render: async () => {
    const { selected, info, job, renderClip } = get()
    if (!selected || info?.type !== 'awd' || job?.state === 'running') return
    const { render } = useSettings.getState()
    set({ renderError: null })
    try {
      const started = await api.render({
        ...modelRequest(selected),
        // The clip the sprites play has to be in the model, whatever the export leaves out.
        ...(renderClip ? { animations: true, clips: [renderClip] } : {}),
        preset: render.preset,
        render: {
          frames: render.frames,
          resolution: render.resolution,
          engine: render.engine,
          samples: render.samples,
          camera_elevation: render.elevation,
          camera_azimuth: render.azimuth,
          fov: render.fov,
          orthographic: render.orthographic,
          crop: render.crop,
          blend: render.blend,
          ...(render.sheet ? { sheet_columns: render.columns } : {}),
          ...animatedRequest(render),
          ...(renderClip ? { animation: renderClip } : {}),
        },
      })
      set({ job: started })
      void watch(started.id)
    } catch (error) {
      set({ renderError: (error as Error).message })
    }
  },

  renderEffect: async () => {
    const { selected, info, job, effectName, batch } = get()
    if (!selected || info?.type !== 'effect' || job?.state === 'running') return
    if (batch?.running && batch.kind === 'effect') return // every listed effect is being drawn: one render runs at a time
    const { effect } = useSettings.getState()
    set({ renderError: null })
    try {
      const started = await api.renderEffect({ path: selected, ...(effectName ? { effect: effectName } : {}), ...effectRequest(effect) })
      set({ job: started })
      void watch(started.id)
    } catch (error) {
      set({ renderError: (error as Error).message })
    }
  },

  cancelRender: async () => {
    const job = get().job
    if (job?.state !== 'running') return
    try {
      set({ job: await api.cancelJob(job.id) })
    } catch (error) {
      toast.error('The render could not be stopped', { description: (error as Error).message })
    }
  },

  openInBlender: async () => {
    const { selected, info, asking } = get()
    if (!selected || info?.type !== 'awd' || asking) return
    set({ asking: 'open' })
    try {
      await api.openInBlender(modelRequest(selected))
      toast.success(`${baseName(selected)} is opening in Blender`, {
        description: 'Blender takes a few seconds to start.',
      })
    } catch (error) {
      toast.error(`${baseName(selected)} did not open in Blender`, { description: (error as Error).message })
    } finally {
      set({ asking: null })
    }
  },

  installAddon: async () => {
    if (get().asking) return
    set({ asking: 'addon' })
    try {
      const used = await api.installAddon()
      toast.success(`The add-on is installed in Blender${used.version ? ` ${used.version}` : ''}`, {
        description: 'In Blender: File, Import, Away3D (.awd). Files can also be dropped into its window.',
      })
      await get().loadBlender()
    } catch (error) {
      toast.error('The add-on was not installed', { description: (error as Error).message })
    } finally {
      set({ asking: null })
    }
  },

  open: (dialog) => set({ dialog }),
}))

/** Read what is inside a file; `effect` names one effect of an archive. */
function loadInfo(path: string, effect: string | null) {
  infoRequest?.abort()
  const request = (infoRequest = new AbortController())
  const current = () => useApp.getState().selected === path && useApp.getState().effectName === effect
  api
    .info(path, request.signal, effect)
    .then((info) => current() && useApp.setState({ info }))
    .catch((error: Error) => {
      if (error.name !== 'AbortError' && current()) useApp.setState({ infoError: error.message })
    })
}

/** The format an ATF texture is written as, with a quality where the format has one. */
function pictureRequest(picture: PictureSettings): { format: PictureFormat; quality?: number } {
  const lossy = picture.format === 'webp' || picture.format === 'jpeg'
  return lossy ? { format: picture.format, quality: picture.quality } : { format: picture.format }
}

/**
 * Whether a running batch keeps the open folder open, which it says unless `quiet`.
 * A batch names its files from that folder: in another one the rest of them would
 * not be found, or files of the same name converted in their place.
 */
export function folderHeld(quiet = false): boolean {
  const { batch, open } = useApp.getState()
  if (!batch?.running) return false
  if (!quiet) {
    toast.error('Another folder cannot be opened yet', {
      description: `Every listed ${batch.kind === 'texture' ? 'ATF texture' : batch.kind} is still being ${
        batch.kind === 'effect' ? 'drawn' : 'converted'
      }. Stop that, or wait for it to end, then open the folder.`,
      action: { label: 'Show it', onClick: () => open('batch') },
    })
  }
  return true
}

/**
 * Whether Convert has something to do: an effect is not converted, its frames are
 * drawn, by one render at a time.
 */
export function canConvert(app: Pick<AppStore, 'info' | 'converting' | 'job' | 'batch'>): boolean {
  if (app.info?.type === 'effect') return app.job?.state !== 'running' && !(app.batch?.running && app.batch.kind === 'effect')
  return app.info !== null && app.info.type !== 'image' && !app.converting
}

/** The pane a narrow window shows: opening a file moves to the view; after that the choice is the user's. */
export function shownPane(app: Pick<AppStore, 'pane' | 'selected'>): Pane {
  return app.pane.selected === app.selected ? app.pane.pane : app.selected ? 'view' : 'files'
}

/** Whether the properties panel is on screen: it can be closed, and a narrow window shows one pane at a time. */
function sideShown(): boolean {
  const app = useApp.getState()
  return app.compact ? shownPane(app) === 'details' : useSettings.getState().panels.side
}

/** Whether the outcome of a conversion is on screen: it is under every tab but Render. */
function resultShown(): boolean {
  const app = useApp.getState()
  return sideShown() && shownTab(app.selected, app.tab) !== 'render'
}

/** The tab of the properties panel that is on screen: an effect has no Export or Object tab. */
export function shownTab(selected: string | null, tab: SideTab): SideTab {
  if (!selected) return tab
  const kind = kindOf(selected)
  if (kind === 'effect') return tab === 'file' ? 'file' : 'render'
  if (kind === 'texture') return tab === 'file' ? 'file' : 'export'
  return tab
}

/** The open model with the options and choices an export of it would use. */
function modelRequest(path: string, format?: Format): Omit<ConvertRequest, 'format'> {
  const { info, nodes, hidden, textures, skippedClips } = useApp.getState()
  const settings = useSettings.getState()
  const request: Omit<ConvertRequest, 'format'> = { path, ...optionsOf(settings.export, format) }
  const clips = info?.type === 'awd' ? info.animations.map((a) => a.name) : []
  const kept = clips.filter((name) => !skippedClips[name])
  if (settings.export.animations && kept.length < clips.length) {
    if (kept.length) request.clips = [...new Set(kept)]
    else request.animations = false
  }
  if (settings.export.skipHidden) request.skip_nodes = hiddenNames(nodes, hidden)
  if (Object.keys(textures).length) request.texture_overrides = textures
  return request
}

/** How the frames of an effect are asked for. */
function effectRequest(effect: EffectSettings) {
  return {
    frames: effect.frames,
    resolution: effect.resolution,
    margin: effect.margin,
    elevation: effect.elevation,
    ...(effect.whole ? {} : { duration: effect.length }),
    crop: effect.crop,
    padding: effect.padding,
    ...(effect.sheet ? { sheet_columns: effect.columns } : {}),
    ...animatedRequest(effect, effect.ownSpeed),
  }
}

/**
 * Draw every effect of one file for a batch, one render job after the other.
 * `drawn` holds the folders the batch has written, and the file each came from.
 * False when the batch was stopped before the file was done; throws what went wrong.
 */
async function drawEffects(path: string, options: EffectSettings, drawn: Map<string, string>): Promise<boolean> {
  let members: (string | undefined)[] = [undefined]
  if (extension(path) === 'zip') {
    const info = await api.info(path)
    if (info.type === 'effect' && (info.effects?.length ?? 0) > 1) members = info.effects!
  }
  for (const member of members) {
    if (batchStopped) return false
    if (member) useApp.setState((s) => ({ batch: s.batch && { ...s.batch, current: `${path}: ${stem(member)}` } }))
    let job = await api.renderEffect({ path, ...(member ? { effect: member } : {}), ...effectRequest(options) })
    const id = job.id
    let asked = false
    let missed = 0
    useApp.setState({ job })
    while (job.state === 'running') {
      await new Promise((resolve) => setTimeout(resolve, 300))
      // A request to stop that did not arrive is made again.
      if (batchStopped && !asked) asked = await api.cancelJob(id).then(() => true, () => false)
      try {
        job = await api.job(id)
        missed = 0
      } catch (error) {
        // One answer that did not come is not the end of the job, which goes on at the server.
        if (++missed < MISSES) continue
        // A server that was restarted has forgotten the job.
        useApp.setState((s) => (s.job?.id === id ? { job: null } : {}))
        throw new Error(`the server stopped answering while it was drawn: ${(error as Error).message}`, { cause: error })
      }
      useApp.setState({ job })
    }
    if (job.state === 'failed') throw new Error(member ? `${stem(member)}: ${job.error ?? 'not drawn'}` : (job.error ?? 'not drawn'))
    if (job.state !== 'done') {
      batchStopped = true // cancelled, here or from the render bar: the batch ends with it
      return false
    }
    // Two files can hold an effect of one name, and the frames of both go to the folder of that name.
    const folder = job.result?.ref.toLowerCase() ?? ''
    const before = drawn.get(folder)
    if (before) throw new Error(`its frames replaced those of ${before}: both effects are named ${job.result?.name}`)
    drawn.set(folder, path)
  }
  return true
}

/** Ask for a render job until it ends, and say how it went. */
async function watch(id: string) {
  if (watched === id) return
  watched = id
  let missed = 0
  while (watched === id) {
    await new Promise((resolve) => setTimeout(resolve, 400))
    let job: Job
    try {
      job = await api.job(id)
      missed = 0
    } catch {
      // A server that was restarted has forgotten the job.
      if (++missed < MISSES) continue
      useApp.setState((s) => (s.job?.id === id ? { job: null } : {}))
      break
    }
    if (useApp.getState().job?.id !== id) break
    useApp.setState({ job })
    if (job.state === 'running') continue
    const app = useApp.getState()
    const seen = sideShown() && shownTab(app.selected, app.tab) === 'render' && app.selected === job.path
    if (!seen) {
      const name = baseName(job.path)
      const look = { label: 'Show', onClick: () => (app.select(job.path), app.showRender()) }
      if (job.state === 'done') toast.success(`${name}: ${job.result?.frames.length ?? 0} frames rendered`, { action: look })
      else if (job.state === 'failed') toast.error(`${name} was not rendered`, { description: job.error ?? '', action: look })
    }
    break
  }
  if (watched === id) watched = null
}

narrow.addEventListener('change', () => useApp.setState({ compact: narrow.matches }))

/** Put a folder at the top of the ones opened lately. */
function remember(root: string) {
  const settings = useSettings.getState()
  settings.set({ recent: [root, ...settings.recent.filter((path) => path !== root)].slice(0, 8) })
}

function hashPath(): string {
  try {
    return decodeURIComponent(location.hash.slice(1))
  } catch {
    return ''
  }
}

export function sortedFiles(listing: Listing | null, sort: 'name' | 'size') {
  if (!listing) return []
  if (sort === 'name') return listing.files
  return [...listing.files].sort((a, b) => b.size - a.size || a.path.localeCompare(b.path))
}
