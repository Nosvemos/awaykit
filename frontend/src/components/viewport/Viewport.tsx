import { Canvas } from '@react-three/fiber'
import { Camera, ChevronDown, Eye, Focus, Sun, Video } from 'lucide-react'
import { useEffect, useState } from 'react'
import * as THREE from 'three'
import { GLTFLoader, type GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { api, type ConvertRequest } from '@/lib/api'
import { count, num } from '@/lib/format'
import { BACKDROPS } from '@/lib/choices'
import { previewOptions, useApp, useSettings, type Shading, type ViewDirection } from '@/lib/store'
import { useLightBackdrop } from '@/lib/theme'
import { cn } from '@/lib/utils'
import { NumberField, PanelBar, Segmented, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuShortcut,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Switch } from '@/components/ui/switch'
import { Scene } from './Scene'
import { disposeExtras, prepareExtras } from './extras'

const SHADING: { value: Shading; label: string; title: string }[] = [
  { value: 'textured', label: 'Textured', title: 'Materials and textures as they will be exported' },
  { value: 'solid', label: 'Solid', title: 'One plain material, to read the shape' },
  { value: 'wireframe', label: 'Wire', title: 'Triangle edges only' },
  { value: 'normals', label: 'Normals', title: 'Colour by surface direction' },
]

const VIEWS: { direction: ViewDirection; label: string; keys: string }[] = [
  { direction: 'front', label: 'Front', keys: '1' },
  { direction: 'back', label: 'Back', keys: 'Shift 1' },
  { direction: 'right', label: 'Right', keys: '3' },
  { direction: 'left', label: 'Left', keys: 'Shift 3' },
  { direction: 'top', label: 'Top', keys: '7' },
  { direction: 'bottom', label: 'Bottom', keys: 'Shift 7' },
]

function disposeScene(scene: THREE.Object3D) {
  scene.traverse((object) => {
    const mesh = object as THREE.Mesh
    if (!mesh.isMesh) return
    mesh.geometry.dispose()
    for (const material of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
      for (const value of Object.values(material)) {
        if ((value as THREE.Texture | null)?.isTexture) (value as THREE.Texture).dispose()
      }
      material.dispose()
    }
  })
}

function disposeModel(gltf: GLTF) {
  disposeScene(gltf.scene)
  disposeExtras(gltf)
}

/** Fetch and parse the preview of a model; errors carry the server's own words. */
function useModel(path: string): { gltf: GLTF | null; busy: boolean } {
  const [loaded, setLoaded] = useState<{ path: string; url: string; gltf: GLTF } | null>(null)
  // The preview is built with the export options, so the view shows the result.
  const textures = useApp((s) => s.textures)
  const wanted = useSettings((s) => JSON.stringify(previewOptions(s.export, textures)))
  const [options, setOptions] = useState(wanted)
  useEffect(() => {
    // Wait for a dragged number to settle before asking for a new build.
    const timer = setTimeout(() => setOptions(wanted), 220)
    return () => clearTimeout(timer)
  }, [wanted])
  const url = api.previewUrl(path, JSON.parse(options) as Partial<ConvertRequest>)
  useEffect(() => {
    const abort = new AbortController()
    // A rebuild of the model on screen leaves it there until the new one is in.
    if (useApp.getState().model !== 'ready') useApp.getState().patch({ model: 'loading', modelError: null })
    ;(async () => {
      const response = await fetch(url, { signal: abort.signal })
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { error?: string }
        throw new Error(body.error ?? `${response.status} ${response.statusText}`)
      }
      const gltf = await new GLTFLoader().parseAsync(await response.arrayBuffer(), '')
      await prepareExtras(gltf)
      if (abort.signal.aborted) return disposeModel(gltf)
      setLoaded({ path, url, gltf })
    })().catch((error: Error) => {
      if (!abort.signal.aborted) useApp.getState().patch({ model: 'error', modelError: error.message })
    })
    return () => abort.abort()
  }, [path, url])
  useEffect(() => () => void (loaded && disposeModel(loaded.gltf)), [loaded])
  const gltf = loaded?.path === path ? loaded.gltf : null
  return { gltf, busy: loaded?.url !== url }
}

function ViewToggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex items-center justify-between gap-6 py-0.5">
      {label}
      <Switch size="sm" checked={checked} onCheckedChange={onChange} />
    </label>
  )
}

function ViewportBar() {
  const view = useSettings((s) => s.view)
  const setView = useSettings((s) => s.setView)
  const viewer = useApp((s) => s.viewer)
  const nodes = useApp((s) => s.nodes)
  const sky = useApp((s) => s.sky)
  const cameras = nodes.filter((n) => n.kind === 'camera')
  const lights = nodes.some((n) => n.kind === 'light')
  return (
    <PanelBar className="@container gap-1.5">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size="xs" className="@[460px]:hidden" aria-label="Shading">
            {SHADING.find((s) => s.value === view.shading)?.label} <ChevronDown className="text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-44">
          <DropdownMenuRadioGroup value={view.shading} onValueChange={(shading) => setView({ shading: shading as Shading })}>
            {SHADING.map((s) => (
              <DropdownMenuRadioItem key={s.value} value={s.value}>
                {s.label}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
      <Segmented
        label="Shading"
        fit
        className="hidden @[460px]:flex"
        value={view.shading}
        onChange={(shading) => setView({ shading })}
        options={SHADING}
      />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="xs">
            View <ChevronDown className="text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-52">
          {VIEWS.map((v) => (
            <DropdownMenuItem key={v.direction} onSelect={() => viewer?.look(v.direction)}>
              {v.label}
              <DropdownMenuShortcut>{v.keys}</DropdownMenuShortcut>
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => viewer?.frame()}>
            Frame the model <DropdownMenuShortcut>F</DropdownMenuShortcut>
          </DropdownMenuItem>
          <DropdownMenuCheckboxItem checked={view.ortho} onCheckedChange={(ortho) => setView({ ortho })}>
            Orthographic <DropdownMenuShortcut>5</DropdownMenuShortcut>
          </DropdownMenuCheckboxItem>
          <DropdownMenuCheckboxItem checked={view.turntable} onCheckedChange={(turntable) => setView({ turntable })}>
            Turntable <DropdownMenuShortcut>T</DropdownMenuShortcut>
          </DropdownMenuCheckboxItem>
          {cameras.length > 0 && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>Cameras of the scene</DropdownMenuLabel>
              {cameras.map((camera) => (
                <DropdownMenuItem key={camera.id} onSelect={() => viewer?.through(camera.id)}>
                  <Video /> <span className="truncate">{camera.name || 'unnamed'}</span>
                </DropdownMenuItem>
              ))}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <div className="ml-auto flex items-center gap-0.5">
        <Popover>
          <Tip label="Overlays">
            <PopoverTrigger asChild>
              <Button variant="ghost" size="xs" aria-label="Overlays">
                <Eye /> <ChevronDown className="text-muted-foreground" />
              </Button>
            </PopoverTrigger>
          </Tip>
          <PopoverContent align="end" className="w-56 gap-0.5 p-3">
            <ViewToggle label="Floor grid" checked={view.grid} onChange={(grid) => setView({ grid })} />
            <ViewToggle label="Axis lines" checked={view.axes} onChange={(axes) => setView({ axes })} />
            <ViewToggle label="Axis gizmo" checked={view.gizmo} onChange={(gizmo) => setView({ gizmo })} />
            <ViewToggle label="Statistics" checked={view.stats} onChange={(stats) => setView({ stats })} />
            <ViewToggle label="Bounding box" checked={view.bounds} onChange={(bounds) => setView({ bounds })} />
            <ViewToggle label="Skeleton" checked={view.bones} onChange={(bones) => setView({ bones })} />
            <ViewToggle label="Back faces" checked={view.backfaces} onChange={(backfaces) => setView({ backfaces })} />
            <ViewToggle label="Lights and cameras" checked={view.marks} onChange={(marks) => setView({ marks })} />
          </PopoverContent>
        </Popover>
        <Popover>
          <Tip label="Light and camera">
            <PopoverTrigger asChild>
              <Button variant="ghost" size="xs" aria-label="Light and camera">
                <Sun /> <ChevronDown className="text-muted-foreground" />
              </Button>
            </PopoverTrigger>
          </Tip>
          <PopoverContent align="end" className="w-64 gap-1.5 p-3">
            {lights && (
              <ViewToggle label="Lights of the scene" checked={view.sceneLights} onChange={(sceneLights) => setView({ sceneLights })} />
            )}
            {sky && <ViewToggle label="Sky box" checked={view.sky} onChange={(sky) => setView({ sky })} />}
            <NumberField label="Light" value={view.light} min={0} max={3} step={0.05} digits={2} onChange={(light) => setView({ light })} />
            <NumberField label="Light angle" value={view.lightAngle} min={0} max={360} step={5} digits={0} unit="°" onChange={(lightAngle) => setView({ lightAngle })} />
            <NumberField label="Field of view" value={view.fov} min={10} max={90} step={1} digits={0} unit="°" onChange={(fov) => setView({ fov })} />
            <NumberField label="Turntable speed" value={view.turntableSpeed} min={0.1} max={5} step={0.1} digits={1} unit="×" onChange={(turntableSpeed) => setView({ turntableSpeed })} />
            <div className="mt-1 text-muted-foreground">Backdrop</div>
            <Segmented
              label="Backdrop"
              value={view.backdrop}
              onChange={(backdrop) => setView({ backdrop })}
              options={[
                { value: 'slate', label: 'Slate' },
                { value: 'dark', label: 'Dark' },
                { value: 'light', label: 'Light' },
                { value: 'checker', label: 'Checker' },
              ]}
            />
          </PopoverContent>
        </Popover>
        <Tip label="Frame the model" keys="F">
          <Button variant="ghost" size="icon-xs" aria-label="Frame the model" onClick={() => viewer?.frame()}>
            <Focus />
          </Button>
        </Tip>
        <Tip label="Save a picture of this view">
          <Button variant="ghost" size="icon-xs" aria-label="Save a picture of this view" onClick={() => viewer?.screenshot()}>
            <Camera />
          </Button>
        </Tip>
      </div>
    </PanelBar>
  )
}

function Statistics() {
  const nodes = useApp((s) => s.nodes)
  const size = useApp((s) => s.size)
  const selectedNode = useApp((s) => s.selectedNode)
  const picked = nodes.find((n) => n.id === selectedNode)
  const shown = picked ? [picked] : nodes
  const vertices = shown.reduce((sum, n) => sum + n.vertices, 0)
  const triangles = shown.reduce((sum, n) => sum + n.triangles, 0)
  const light = useLightBackdrop()
  return (
    <dl
      className={cn(
        'pointer-events-none absolute top-2.5 left-3 grid grid-cols-[auto_auto] gap-x-3 text-[0.82rem] leading-[1.45] animate-rise',
        light ? 'text-[#1d232b]/80' : 'text-white/75 [text-shadow:0_1px_2px_rgb(0_0_0/0.6)]',
      )}
    >
      {picked && (
        <>
          <dt className="opacity-70">Selected</dt>
          <dd className="font-medium text-mark">{picked.name || 'unnamed'}</dd>
        </>
      )}
      {!picked && (
        <>
          <dt className="opacity-70">Objects</dt>
          <dd>{count(nodes.filter((n) => n.kind === 'mesh').length)}</dd>
        </>
      )}
      <dt className="opacity-70">Vertices</dt>
      <dd>{count(vertices)}</dd>
      <dt className="opacity-70">Triangles</dt>
      <dd>{count(triangles)}</dd>
      {!picked && size && (
        <>
          <dt className="opacity-70">Size</dt>
          <dd>{size.map((v) => num(v, 2)).join(' × ')}</dd>
        </>
      )}
    </dl>
  )
}

export function Message({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="absolute inset-0 grid place-items-center p-8">
      <div className="max-w-sm animate-rise rounded-lg bg-black/45 px-5 py-4 text-center text-white/90 backdrop-blur-sm">
        <p className="font-heading text-base font-semibold">{title}</p>
        {children && <p className="mt-1 text-[0.9rem] break-words text-white/70">{children}</p>}
      </div>
    </div>
  )
}

export function Viewport({ path }: { path: string }) {
  const { gltf, busy } = useModel(path)
  const view = useSettings((s) => s.view)
  const playing = useApp((s) => s.playing)
  const model = useApp((s) => s.model)
  const modelError = useApp((s) => s.modelError)
  const empty = useApp((s) => s.model === 'ready' && s.nodes.every((n) => n.vertices === 0))
  return (
    <div className="flex size-full flex-col">
      <ViewportBar />
      <div className={cn('relative min-h-0 flex-1 overflow-hidden', BACKDROPS[view.backdrop])}>
        <Canvas
          frameloop={playing || view.turntable ? 'always' : 'demand'}
          dpr={[1, 2]}
          gl={{ antialias: true, alpha: true, preserveDrawingBuffer: true, toneMapping: THREE.NeutralToneMapping }}
          onPointerMissed={() => useApp.getState().patch({ selectedNode: null })}
          className={cn('transition-opacity duration-300', gltf ? 'opacity-100' : 'opacity-0')}
        >
          <Scene gltf={gltf} path={path} />
        </Canvas>
        {busy && model !== 'error' && (
          <div className="absolute inset-x-0 top-0 h-0.5 overflow-hidden" role="progressbar" aria-label="Loading the model">
            <div className="h-full w-1/3 animate-sweep bg-primary" />
          </div>
        )}
        {model === 'ready' && view.stats && !empty && <Statistics />}
        {model === 'error' && <Message title="This file cannot be read">{modelError}</Message>}
        {empty && <Message title="No geometry">This file holds no meshes, so there is nothing to show or convert.</Message>}
      </div>
    </div>
  )
}
