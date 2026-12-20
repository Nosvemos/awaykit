// The Render tab of the properties panel: sprites of the open model, drawn by Blender.
import { Check, CircleAlert, Download, Film, FolderOutput, LoaderCircle, Pause, Play, RotateCcw, SearchX, TriangleAlert, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, type BlenderState, type ModelInfo, type RenderResult } from '@/lib/api'
import { baseName } from '@/lib/format'
import { changedRenderOptions, useApp, useSettings, type AnimatedFormat, type AnimatedSettings, type Matte } from '@/lib/store'
import { FolderButton } from '@/components/FolderButton'
import { NumberField, Row, Section, Segmented, SwitchRow, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Progress } from '@/components/ui/progress'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const PRESETS: Record<string, { label: string; title: string }> = {
  studio: { label: 'Studio', title: 'Lit by a studio environment and one lamp, with the materials of the model' },
  unlit: { label: 'Unlit', title: 'The textures at full brightness, with no light or shadow' },
  away3d: { label: 'Away3D', title: 'The look of an Away3D game: its material maths under one tinted light, seen from high up' },
}
const ENGINES: Record<string, string> = { eevee: 'Eevee, fast', cycles: 'Cycles, path traced', workbench: 'Workbench, plain' }
const STILL = '-'
const ANIMATED: Record<Exclude<AnimatedFormat, 'none'>, { label: string; note: string }> = {
  gif: { label: 'GIF', note: 'Plays everywhere, in 256 colours. A pixel is either clear or solid, so soft edges and glows look best over black or white.' },
  apng: { label: 'APNG', note: 'A PNG that plays, with every colour and soft edge kept. Browsers play it; some viewers show only its first frame.' },
  webp: { label: 'WebP', note: 'The smallest of the three, with soft edges kept. Browsers and most new viewers play it.' },
}
const MATTES: { value: Matte; label: string; title: string }[] = [
  { value: 'clear', label: 'Clear', title: 'Nothing behind the frames' },
  { value: 'black', label: 'Black', title: 'The frames over black' },
  { value: 'white', label: 'White', title: 'The frames over white' },
]
const field = 'w-full bg-field px-2 text-[0.86rem] data-[size=sm]:h-6 dark:bg-field'

const title = (name: string) => name.charAt(0).toUpperCase() + name.slice(1)
/** "a", "a and b", "a, b and c". */
const list = (items: string[]) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`)

/** The frames of a finished render, played in a loop. */
function FramePlayer({ result, version }: { result: RenderResult; version: string }) {
  const frames = result.frames
  const [at, setAt] = useState(0)
  const [playing, setPlaying] = useState(true)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    // Fetch every frame first, so the loop does not flicker while they arrive.
    let current = true
    const images = frames.map((frame) => {
      const image = new Image()
      image.src = api.fileUrl(frame, version)
      return image
    })
    void Promise.all(images.map((image) => image.decode().catch(() => {}))).then(() => current && setReady(true))
    return () => {
      current = false
    }
  }, [frames, version])
  useEffect(() => {
    if (!playing || !ready || frames.length < 2) return
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (still) return
    const timer = setInterval(() => setAt((frame) => (frame + 1) % frames.length), 1000 / Math.min(60, result.fps || 12))
    return () => clearInterval(timer)
  }, [playing, ready, frames.length, result.fps])
  const shown = Math.min(at, frames.length - 1)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="checker grid h-36 place-items-center overflow-hidden rounded-sm ring-1 ring-seam">
        <img
          src={api.fileUrl(frames[shown], version)}
          alt={`Frame ${shown + 1} of ${frames.length}`}
          className="max-h-36 max-w-full object-contain"
        />
      </div>
      {frames.length > 1 && (
        <div className="flex items-center gap-1.5">
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={playing ? 'Pause the frames' : 'Play the frames'}
            onClick={() => setPlaying(!playing)}
          >
            {playing ? <Pause /> : <Play />}
          </Button>
          <input
            type="range"
            aria-label="Frame"
            min={0}
            max={frames.length - 1}
            value={shown}
            onChange={(e) => {
              setPlaying(false)
              setAt(Number(e.target.value))
            }}
            className="h-1 min-w-0 flex-1 accent-(--color-primary)"
          />
          <span className="w-12 shrink-0 text-right text-[0.8rem] text-muted-foreground tabular-nums">
            {shown + 1} / {frames.length}
          </span>
        </div>
      )}
    </div>
  )
}

function Missing({ blender }: { blender: BlenderState }) {
  const finding = useApp((s) => s.asking === 'find')
  const loadBlender = useApp((s) => s.loadBlender)
  return (
    <div className="flex flex-col items-center gap-2 px-5 py-7 text-center">
      <SearchX className="size-6 text-muted-foreground" />
      <p className="font-heading text-[0.95rem] font-semibold">Blender was not found</p>
      <p className="text-muted-foreground">
        Sprites are rendered by Blender, and models open in it. Install Blender 4.2 or newer, or start awd2gltf with{' '}
        <code className="rounded-sm bg-field px-1">--blender</code> and the path of its program.
      </p>
      {blender.error && <p className="text-[0.8rem] break-words text-muted-foreground/80">{blender.error.split('\n')[0]}</p>}
      <Button variant="outline" size="xs" disabled={finding} onClick={() => void loadBlender(true)}>
        {finding ? <LoaderCircle className="animate-spin" /> : <RotateCcw />} Look again
      </Button>
    </div>
  )
}

function Program({ blender }: { blender: BlenderState }) {
  const asking = useApp((s) => s.asking)
  const openInBlender = useApp((s) => s.openInBlender)
  const installAddon = useApp((s) => s.installAddon)
  return (
    <Section
      title="Blender"
      aside={
        <span className="text-[0.8rem] text-muted-foreground" title={blender.path ?? undefined}>
          {blender.version ?? 'found'}
        </span>
      }
    >
      {blender.local ? (
        <>
          <Button variant="outline" size="xs" disabled={asking !== null} onClick={() => void openInBlender()}>
            {asking === 'open' ? <LoaderCircle className="animate-spin" /> : null} Open this model in Blender
          </Button>
          {blender.addon ? (
            <p className="flex items-start gap-1.5 text-[0.86rem] text-muted-foreground">
              <Check className="mt-0.5 size-3.5 shrink-0 text-ok" />
              <span>The import add-on is installed: Blender opens .awd files from File, Import, or dropped into its window.</span>
            </p>
          ) : (
            <>
              <Button variant="outline" size="xs" disabled={asking !== null} onClick={() => void installAddon()}>
                {asking === 'addon' ? <LoaderCircle className="animate-spin" /> : <Download />} Install the import add-on
              </Button>
              <p className="text-[0.86rem] text-muted-foreground">
                The add-on lets Blender open .awd files itself, from File, Import, or dropped into its window.
              </p>
            </>
          )}
        </>
      ) : (
        <p className="text-muted-foreground">
          Blender runs on the machine that serves this page, so it renders from here but cannot open a window for you.
        </p>
      )}
    </Section>
  )
}

/**
 * The frames as one picture that plays: its format, speed and background.
 * `ownSpeed` is the speed an effect runs at, for an effect that can keep it.
 */
export function AnimatedOptions<T extends AnimatedSettings & { ownSpeed?: boolean }>({
  options,
  set,
  ownSpeed,
}: {
  options: T
  set: (patch: Partial<AnimatedSettings & { ownSpeed: boolean }>) => void
  ownSpeed?: number
}) {
  const kept = ownSpeed !== undefined && options.ownSpeed === true
  return (
    <>
      <Row label="Animated picture" hint="Also write every frame into one picture that plays">
        <Select value={options.animated} onValueChange={(animated) => set({ animated: animated as AnimatedFormat })}>
          <SelectTrigger size="sm" aria-label="Animated picture" className={field}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="none">None</SelectItem>
            {Object.entries(ANIMATED).map(([value, { label }]) => (
              <SelectItem key={value} value={value}>
                {label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </Row>
      {options.animated !== 'none' && (
        <>
          {ownSpeed !== undefined && (
            <SwitchRow
              label="Speed of the effect"
              hint="Play the picture as fast as the effect runs"
              checked={kept}
              onChange={(on) => set({ ownSpeed: on })}
            />
          )}
          {kept ? (
            <NumberField label="Speed" value={ownSpeed} digits={ownSpeed < 10 ? 1 : 0} unit=" fps" readOnly />
          ) : (
            <NumberField label="Speed" value={options.fps} min={0.1} max={100} step={1} digits={1} unit=" fps" onChange={(fps) => set({ fps })} />
          )}
          <SwitchRow label="Loop" hint="Start again at the end, without stopping" checked={options.loop} onChange={(loop) => set({ loop })} />
          <Row label="Background" hint="What is behind the frames in the animated picture">
            <Segmented label="Background" value={options.matte} onChange={(matte) => set({ matte })} options={MATTES} />
          </Row>
          <p className="text-[0.86rem] text-muted-foreground">{ANIMATED[options.animated].note}</p>
        </>
      )}
    </>
  )
}

/** The frames of the last render of the open model or effect. */
export function Sprites() {
  const job = useApp((s) => (s.job?.state === 'done' && s.job.path === s.selected ? s.job : null))
  const result = job?.result
  if (!job || !result) return null
  const movie = result.animated ? (result.animated.endsWith('.gif') ? 'GIF' : result.animated.endsWith('.webp') ? 'WebP' : 'APNG') : null
  const extras = [
    result.sheet && 'a sprite sheet',
    movie && `an animated ${movie}`,
    result.points && 'marker positions',
    result.blend && 'the Blender scene',
  ].filter(Boolean)
  return (
    <Section title="Sprites" aside={<span className="text-[0.8rem] text-muted-foreground">{result.frames.length}</span>}>
      <FramePlayer key={job.id} result={result} version={job.id} />
      <p className="flex items-start gap-1.5">
        <Check className="mt-0.5 size-3.5 shrink-0 text-ok" />
        <span>
          {result.frames.length === 1 ? '1 frame' : `${result.frames.length} frames`} of {result.size[0]} × {result.size[1]} px,
          rendered in {Math.round(job.seconds)} s{extras.length ? `, with ${list(extras as string[])}` : ''}.
        </span>
      </p>
      {job.warnings.map((warning) => (
        <p key={warning} className="flex gap-1.5 text-[0.86rem] text-muted-foreground">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-mark" />
          <span className="min-w-0 break-words">{warning}</span>
        </p>
      ))}
      <div className="flex gap-1.5">
        <Button asChild variant="outline" size="xs" className="flex-1">
          <a href={api.folderUrl(result.ref)} download>
            <Download /> Download .zip
          </a>
        </Button>
        <FolderButton folder={result.folder} target={result.animated ?? result.sheet ?? result.frames[0] ?? result.ref} />
      </div>
      {result.animated && (
        <Button asChild variant="outline" size="xs">
          <a href={`${api.fileUrl(result.animated, job.id)}&download=1`} download>
            <Film /> Download the {movie}
          </a>
        </Button>
      )}
    </Section>
  )
}

export function RenderTab({ info }: { info: ModelInfo | null }) {
  const blender = useApp((s) => s.blender)
  const clip = useApp((s) => s.renderClip)
  const patch = useApp((s) => s.patch)
  const options = useSettings((s) => s.render)
  const setRender = useSettings((s) => s.setRender)
  const reset = useSettings((s) => s.reset)
  if (!blender || !info) return <p className="px-4 py-6 text-center text-muted-foreground">Looking for Blender…</p>
  if (!blender.found) return <Missing blender={blender} />
  const changed = changedRenderOptions(options)
  const clips = [...new Set(info.animations.map((a) => a.name))]
  const presets = Object.keys(blender.presets)
  const choose = (preset: string) => {
    // A look comes with its own camera; it can still be moved afterwards.
    const from = blender.presets[preset]
    setRender({ preset, elevation: from.camera_elevation, azimuth: from.camera_azimuth, fov: from.fov })
  }
  return (
    <>
      <Sprites />
      <Section
        title="Look"
        aside={
          changed > 0 && (
            <Tip label={`Put ${changed} changed option${changed === 1 ? '' : 's'} back to default`} side="left">
              <Button variant="ghost" size="icon-xs" aria-label="Reset the render options" className="animate-rise text-mark" onClick={() => reset('render')}>
                <RotateCcw />
              </Button>
            </Tip>
          )
        }
      >
        <Segmented
          label="Look"
          value={options.preset}
          onChange={choose}
          options={presets.map((name) => ({ value: name, label: PRESETS[name]?.label ?? title(name), title: PRESETS[name]?.title }))}
        />
        <p className="text-[0.86rem] text-muted-foreground">{PRESETS[options.preset]?.title}</p>
        <Row label="Renderer" hint="The Blender render engine that draws the frames">
          <Select value={options.engine} onValueChange={(engine) => setRender({ engine })}>
            <SelectTrigger size="sm" aria-label="Renderer" className={field}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {blender.engines.map((engine) => (
                <SelectItem key={engine} value={engine}>
                  {ENGINES[engine] ?? title(engine)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Row>
        {options.engine !== 'workbench' && (
          <NumberField label="Samples" value={options.samples} min={1} max={1024} step={1} digits={0} onChange={(samples) => setRender({ samples })} />
        )}
      </Section>
      <Section title="Frames">
        <NumberField label="Frames" value={options.frames} min={1} max={360} step={1} digits={0} onChange={(frames) => setRender({ frames })} />
        <NumberField label="Size" value={options.resolution} min={64} max={4096} step={16} digits={0} unit=" px" onChange={(resolution) => setRender({ resolution })} />
        <p className="text-[0.86rem] text-muted-foreground">
          {options.frames === 1
            ? 'One picture of the model.'
            : `The model turns once over ${options.frames} frames, ${Number((360 / options.frames).toFixed(2))}° apart.`}
        </p>
        {clips.length > 0 && (
          <Row label="Animation" hint="The clip the model plays while it turns">
            <Select value={clip ?? STILL} onValueChange={(name) => patch({ renderClip: name === STILL ? null : name })}>
              <SelectTrigger size="sm" aria-label="Animation" className={field}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={STILL}>None, a still model</SelectItem>
                {clips.map((name) => (
                  <SelectItem key={name} value={name}>
                    {name || 'unnamed'}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Row>
        )}
      </Section>
      <Section title="Camera">
        <NumberField label="Height" value={options.elevation} min={-89} max={89} step={1} digits={1} unit="°" onChange={(elevation) => setRender({ elevation })} />
        <NumberField label="Around" value={options.azimuth} min={-180} max={180} step={1} digits={1} unit="°" onChange={(azimuth) => setRender({ azimuth })} />
        <SwitchRow
          label="Orthographic"
          hint="No perspective: lines that are parallel on the model stay parallel in the picture"
          checked={options.orthographic}
          onChange={(orthographic) => setRender({ orthographic })}
        />
        {!options.orthographic && (
          <NumberField label="Field of view" value={options.fov} min={5} max={120} step={1} digits={1} unit="°" onChange={(fov) => setRender({ fov })} />
        )}
      </Section>
      <Section title="Output">
        <SwitchRow
          label="Crop to the model"
          hint="Cut every frame to the one box that holds the model in all of them"
          checked={options.crop}
          onChange={(crop) => setRender({ crop })}
        />
        <SwitchRow
          label="Sprite sheet"
          hint="Also write every frame into one image, with a JSON file that says where each one is"
          checked={options.sheet}
          onChange={(sheet) => setRender({ sheet })}
        />
        {options.sheet && (
          <NumberField label="Columns" value={options.columns} min={1} max={64} step={1} digits={0} onChange={(columns) => setRender({ columns })} />
        )}
        <AnimatedOptions options={options} set={setRender} />
        <SwitchRow
          label="Keep the Blender scene"
          hint="Also save the .blend file the frames were rendered from"
          checked={options.blend}
          onChange={(blend) => setRender({ blend })}
        />
      </Section>
      <Program blender={blender} />
    </>
  )
}

/** The foot of the Render tab: the button, the progress of a running render and its result. */
export function RenderBar() {
  const selected = useApp((s) => s.selected)
  const kind = useApp((s) => s.info?.type)
  const found = useApp((s) => s.blender?.found ?? false)
  const job = useApp((s) => s.job)
  const error = useApp((s) => s.renderError)
  const renderModel = useApp((s) => s.render)
  const renderEffect = useApp((s) => s.renderEffect)
  const cancel = useApp((s) => s.cancelRender)
  const select = useApp((s) => s.select)
  const modelFrames = useSettings((s) => s.render.frames)
  const effectFrames = useSettings((s) => s.effect.frames)
  const output = useApp((s) => s.server?.output)
  const drawing = useApp((s) => Boolean(s.batch?.running && s.batch.kind === 'effect'))
  // A model is rendered by Blender; the frames of an effect are drawn by awd2gltf itself.
  const effect = kind === 'effect'
  if (!effect && (kind !== 'awd' || !found)) return null
  const frames = effect ? effectFrames : modelFrames
  const render = effect ? renderEffect : renderModel
  const running = job?.state === 'running'
  const mine = job?.path === selected
  const again = mine && job?.state === 'done'
  return (
    <div className="shrink-0 border-t border-seam bg-bar p-2.5">
      {running && job && (
        <div className="mb-2 animate-rise rounded-md border border-seam bg-card p-2" role="status">
          <div className="flex items-center gap-1.5">
            <LoaderCircle className="size-3.5 shrink-0 animate-spin text-mark" />
            <span className="min-w-0 flex-1 truncate font-medium">
              Rendering{' '}
              {mine ? (
                baseName(job.path)
              ) : (
                <button className="rounded-sm underline decoration-dotted outline-none hover:text-mark focus-visible:ring-2 focus-visible:ring-ring/60" onClick={() => select(job.path)}>
                  {baseName(job.path)}
                </button>
              )}
            </span>
            <Button variant="ghost" size="xs" disabled={job.message === 'stopping'} onClick={() => void cancel()}>
              <X /> Cancel
            </Button>
          </div>
          <Progress className="mt-2" value={job.total ? (job.done / job.total) * 100 : 0} />
          <p className="mt-1.5 flex justify-between text-[0.8rem] text-muted-foreground tabular-nums">
            <span>{job.message || 'starting'}</span>
            <span>{Math.round(job.seconds)} s</span>
          </p>
        </div>
      )}
      {(error || (mine && job?.state === 'failed')) && (
        <div role="alert" className="mb-2 flex animate-rise gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 p-2">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-destructive" />
          <span className="min-w-0 break-words whitespace-pre-line">{error ?? job?.error}</span>
        </div>
      )}
      {mine && job?.state === 'cancelled' && !error && (
        <p className="mb-2 text-muted-foreground">The render was cancelled. No frames were kept.</p>
      )}
      <Button
        className="h-8 w-full font-heading text-[0.95rem] font-semibold"
        disabled={running || drawing}
        title={drawing && !running ? 'Every listed effect is being drawn: one render runs at a time' : undefined}
        onClick={() => void render()}
      >
        {running ? <LoaderCircle className="animate-spin" /> : null}
        {running ? 'Rendering…' : `Render ${frames === 1 ? '1 frame' : `${frames} frames`}${again ? ' again' : ''}`}
      </Button>
      {output && (
        <p className="mt-1.5 flex items-center gap-1.5 text-[0.8rem] text-muted-foreground" title={output}>
          <FolderOutput className="size-3 shrink-0" />
          <span className="truncate" dir="rtl">
            <bdi>{output}</bdi>
          </span>
        </p>
      )}
    </div>
  )
}
