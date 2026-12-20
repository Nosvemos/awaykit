import { CircleAlert, CircleCheck, Eye, Image, SlidersHorizontal, Wrench } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { REPOSITORY } from '@/lib/actions'
import { count } from '@/lib/format'
import { SHORTCUTS } from '@/lib/shortcuts'
import { ANIMATED_NAMES, FORMATS, PICTURE_FORMATS } from '@/lib/choices'
import { changedExportOptions, useApp, useSettings } from '@/lib/store'
import { cn } from '@/lib/utils'
import { NumberField, Row, Section, Segmented, SwitchRow } from '@/components/kit'
import { ExportOptionsForm, FormatPicker } from '@/components/ExportOptions'
import { Logo } from '@/components/TopBar'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Kbd } from '@/components/ui/kbd'
import { Progress } from '@/components/ui/progress'

type Page = 'general' | 'viewport' | 'textures' | 'export'
const PAGES: { value: Page; label: string; icon: ReactNode }[] = [
  { value: 'general', label: 'General', icon: <SlidersHorizontal /> },
  { value: 'viewport', label: 'Viewport', icon: <Eye /> },
  { value: 'textures', label: 'Texture viewer', icon: <Image /> },
  { value: 'export', label: 'Export', icon: <Wrench /> },
]

function GeneralPage() {
  const theme = useSettings((s) => s.theme)
  const sort = useSettings((s) => s.sort)
  const textureList = useSettings((s) => s.textureList)
  const confirmBatch = useSettings((s) => s.confirmBatch)
  const panels = useSettings((s) => s.panels)
  const set = useSettings((s) => s.set)
  const togglePanel = useSettings((s) => s.togglePanel)
  const reset = useSettings((s) => s.reset)
  return (
    <>
      <Section title="Appearance">
        <Row label="Theme">
          <Segmented
            label="Theme"
            value={theme}
            onChange={(value) => set({ theme: value })}
            options={[
              { value: 'dark', label: 'Dark' },
              { value: 'light', label: 'Light' },
              { value: 'system', label: 'System', title: 'Follow the system setting' },
            ]}
          />
        </Row>
      </Section>
      <Section title="Files">
        <Row label="Order">
          <Segmented
            label="File order"
            value={sort}
            onChange={(value) => set({ sort: value })}
            options={[
              { value: 'name', label: 'By name', title: 'Grouped by folder' },
              { value: 'size', label: 'By size', title: 'Largest first' },
            ]}
          />
        </Row>
        <Row label="Textures">
          <Segmented
            label="How the textures are listed"
            value={textureList}
            onChange={(value) => set({ textureList: value })}
            options={[
              { value: 'list', label: 'List', title: 'A line for each texture, with a small picture' },
              { value: 'grid', label: 'Grid', title: 'A grid of pictures' },
            ]}
          />
        </Row>
        <SwitchRow
          label="Ask before converting a whole list"
          hint="Show what will be converted and wait for a go-ahead"
          checked={confirmBatch}
          onChange={(value) => set({ confirmBatch: value })}
        />
      </Section>
      <Section title="Panels">
        <SwitchRow label="File list" checked={panels.files} onChange={() => togglePanel('files')} />
        <SwitchRow label="Outliner and properties" checked={panels.side} onChange={() => togglePanel('side')} />
        <SwitchRow label="Animation timeline" checked={panels.timeline} onChange={() => togglePanel('timeline')} />
      </Section>
      <div className="p-2.5">
        <Button variant="outline" size="sm" onClick={() => reset()}>
          Put every setting back to default
        </Button>
      </div>
    </>
  )
}

function ViewportPage() {
  const view = useSettings((s) => s.view)
  const setView = useSettings((s) => s.setView)
  const reset = useSettings((s) => s.reset)
  return (
    <>
      <Section title="Shading">
        <Segmented
          label="Shading"
          value={view.shading}
          onChange={(shading) => setView({ shading })}
          options={[
            { value: 'textured', label: 'Textured' },
            { value: 'solid', label: 'Solid' },
            { value: 'wireframe', label: 'Wireframe' },
            { value: 'normals', label: 'Normals' },
          ]}
        />
        <SwitchRow label="Draw back faces" checked={view.backfaces} onChange={(backfaces) => setView({ backfaces })} />
      </Section>
      <Section title="Overlays">
        <SwitchRow label="Floor grid" checked={view.grid} onChange={(grid) => setView({ grid })} />
        <SwitchRow label="Axis lines" checked={view.axes} onChange={(axes) => setView({ axes })} />
        <SwitchRow label="Axis gizmo" checked={view.gizmo} onChange={(gizmo) => setView({ gizmo })} />
        <SwitchRow label="Statistics" checked={view.stats} onChange={(stats) => setView({ stats })} />
        <SwitchRow label="Bounding box" checked={view.bounds} onChange={(bounds) => setView({ bounds })} />
        <SwitchRow label="Skeleton" hint="Draw the joints of a rigged model over it" checked={view.bones} onChange={(bones) => setView({ bones })} />
      </Section>
      <Section title="Light and backdrop">
        <NumberField label="Light" value={view.light} min={0} max={3} step={0.05} digits={2} onChange={(light) => setView({ light })} />
        <NumberField label="Light angle" value={view.lightAngle} min={0} max={360} step={5} digits={0} unit="°" onChange={(lightAngle) => setView({ lightAngle })} />
        <Row label="Backdrop">
          <Segmented
            label="Backdrop"
            value={view.backdrop}
            onChange={(backdrop) => setView({ backdrop })}
            options={[
              { value: 'slate', label: 'Slate' },
              { value: 'dark', label: 'Dark' },
              { value: 'light', label: 'Light' },
              { value: 'checker', label: 'Check' },
            ]}
          />
        </Row>
      </Section>
      <Section title="Camera">
        <Row label="Projection">
          <Segmented
            label="Projection"
            value={view.ortho ? 'ortho' : 'perspective'}
            onChange={(value) => setView({ ortho: value === 'ortho' })}
            options={[
              { value: 'perspective', label: 'Perspective' },
              { value: 'ortho', label: 'Orthographic' },
            ]}
          />
        </Row>
        <NumberField label="Field of view" value={view.fov} min={10} max={90} step={1} digits={0} unit="°" onChange={(fov) => setView({ fov })} />
        <SwitchRow label="Turntable" hint="Turn the camera slowly around the model" checked={view.turntable} onChange={(turntable) => setView({ turntable })} />
        <NumberField label="Turntable speed" value={view.turntableSpeed} min={0.1} max={5} step={0.1} digits={1} unit="×" onChange={(turntableSpeed) => setView({ turntableSpeed })} />
      </Section>
      <div className="p-2.5">
        <Button variant="outline" size="sm" onClick={() => reset('view')}>
          Put the viewport back to default
        </Button>
      </div>
    </>
  )
}

function TexturesPage() {
  const texture = useSettings((s) => s.texture)
  const setTexture = useSettings((s) => s.setTexture)
  return (
    <Section title="Texture viewer">
      <Row label="Backdrop">
        <Segmented
          label="Backdrop"
          value={texture.backdrop}
          onChange={(backdrop) => setTexture({ backdrop })}
          options={[
            { value: 'checker', label: 'Check' },
            { value: 'dark', label: 'Dark' },
            { value: 'light', label: 'Light' },
          ]}
        />
      </Row>
      <Row label="Channels">
        <Segmented
          label="Channels"
          value={texture.channel}
          onChange={(channel) => setTexture({ channel })}
          options={[
            { value: 'rgba', label: 'RGBA' },
            { value: 'rgb', label: 'RGB' },
            { value: 'r', label: 'R' },
            { value: 'g', label: 'G' },
            { value: 'b', label: 'B' },
            { value: 'a', label: 'A' },
          ]}
        />
      </Row>
      <SwitchRow label="Tile 3 × 3" hint="Repeat the texture to check its seams" checked={texture.tile} onChange={(tile) => setTexture({ tile })} />
      <SwitchRow label="Smooth when zoomed in" checked={texture.smooth} onChange={(smooth) => setTexture({ smooth })} />
    </Section>
  )
}

function ExportPage() {
  const options = useSettings((s) => s.export)
  const setExport = useSettings((s) => s.setExport)
  const reset = useSettings((s) => s.reset)
  const changed = changedExportOptions(options)
  return (
    <>
      <Section title="Format">
        <FormatPicker />
      </Section>
      <ExportOptionsForm />
      <Section title="Animations">
        <SwitchRow label="Include animations" checked={options.animations} onChange={(animations) => setExport({ animations })} />
      </Section>
      <div className="flex items-center gap-3 p-2.5">
        <Button variant="outline" size="sm" disabled={!changed} onClick={() => reset('export')}>
          Put the export options back to default
        </Button>
        <span className="text-muted-foreground">These apply to every conversion, one file or many.</span>
      </div>
    </>
  )
}

export function SettingsDialog() {
  const open = useApp((s) => s.dialog === 'settings')
  const setDialog = useApp((s) => s.open)
  const [page, setPage] = useState<Page>('general')
  return (
    <Dialog open={open} onOpenChange={(on) => setDialog(on ? 'settings' : null)}>
      <DialogContent className="flex h-[min(34rem,86vh)] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
        <DialogHeader className="border-b border-seam bg-bar px-4 py-2.5">
          <DialogTitle className="font-heading text-base">Settings</DialogTitle>
          <DialogDescription className="sr-only">Choose how the page looks and how files are converted. Changes are kept in this browser.</DialogDescription>
        </DialogHeader>
        <div className="flex min-h-0 flex-1">
          <nav aria-label="Settings pages" className="flex w-40 shrink-0 flex-col gap-0.5 border-r border-seam bg-bar/60 p-1.5">
            {PAGES.map((p) => (
              <button
                key={p.value}
                aria-current={page === p.value ? 'page' : undefined}
                onClick={() => setPage(p.value)}
                className={cn(
                  'flex h-7 items-center gap-2 rounded-[5px] px-2 text-left outline-none focus-visible:ring-2 focus-visible:ring-ring/60 [&_svg]:size-3.5',
                  page === p.value ? 'bg-primary/15 text-foreground [&_svg]:text-mark' : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
                )}
              >
                {p.icon}
                {p.label}
              </button>
            ))}
          </nav>
          <div key={page} className="min-w-0 flex-1 animate-rise overflow-y-auto">
            {page === 'general' && <GeneralPage />}
            {page === 'viewport' && <ViewportPage />}
            {page === 'textures' && <TexturesPage />}
            {page === 'export' && <ExportPage />}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}

export function ShortcutsDialog() {
  const open = useApp((s) => s.dialog === 'shortcuts')
  const setDialog = useApp((s) => s.open)
  return (
    <Dialog open={open} onOpenChange={(on) => setDialog(on ? 'shortcuts' : null)}>
      <DialogContent className="max-h-[86vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="font-heading text-base">Keyboard shortcuts</DialogTitle>
          <DialogDescription className="sr-only">Every key the page answers to.</DialogDescription>
        </DialogHeader>
        <div className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
          {SHORTCUTS.map((group) => (
            <section key={group.group}>
              <h3 className="mb-1.5 font-heading font-semibold text-muted-foreground">{group.group}</h3>
              <dl className="flex flex-col gap-1">
                {group.items.map((item) => (
                  <div key={item.label} className="flex items-center justify-between gap-3">
                    <dt>{item.label}</dt>
                    <dd className="flex shrink-0 gap-1">
                      {item.keys.map((key) => (
                        <Kbd key={key}>{key}</Kbd>
                      ))}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  )
}

export function AboutDialog() {
  const open = useApp((s) => s.dialog === 'about')
  const setDialog = useApp((s) => s.open)
  const server = useApp((s) => s.server)
  return (
    <Dialog open={open} onOpenChange={(on) => setDialog(on ? 'about' : null)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 font-heading text-lg">
            <Logo className="size-5 text-mark" />
            awaykit <span className="text-sm font-normal text-muted-foreground">{server?.version}</span>
          </DialogTitle>
          <DialogDescription>
            Converts Away3D models (AWD) to glTF, GLB or OBJ and Adobe textures (ATF) to PNG. Everything runs on this
            computer: files are read from the folder you opened and nothing is uploaded.
          </DialogDescription>
        </DialogHeader>
        <dl className="flex flex-col gap-1">
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">Reads</dt>
            <dd className="min-w-0 break-all">{server?.root}</dd>
          </div>
          <div className="flex gap-2">
            <dt className="w-16 shrink-0 text-muted-foreground">Writes</dt>
            <dd className="min-w-0 break-all">{server?.output}</dd>
          </div>
        </dl>
        <DialogFooter>
          <Button asChild variant="outline" size="sm">
            <a href={REPOSITORY} target="_blank" rel="noreferrer">
              Open the project on GitHub
            </a>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function BatchDialog() {
  const open = useApp((s) => s.dialog === 'batch')
  const setDialog = useApp((s) => s.open)
  const batch = useApp((s) => s.batch)
  const shown = useApp((s) => s.kind)
  const kind = batch?.kind ?? shown // a batch that runs keeps its words when another list is shown
  const query = useApp((s) => s.query)
  const listing = useApp((s) => s.listing)
  const server = useApp((s) => s.server)
  const rendering = useApp((s) => s.job?.state === 'running')
  const effect = useSettings((s) => s.effect)
  const runBatch = useApp((s) => s.runBatch)
  const stopBatch = useApp((s) => s.stopBatch)
  const patch = useApp((s) => s.patch)
  const format = useSettings((s) => s.format)
  const confirmBatch = useSettings((s) => s.confirmBatch)
  const options = useSettings((s) => s.export)
  const changed = changedExportOptions(options)
  const total = (kind === 'texture' ? listing?.counts.atf : listing?.counts[kind]) ?? 0
  const noun = kind === 'model' ? 'model' : kind === 'effect' ? 'effect' : 'ATF texture'
  const draws = kind === 'effect' // the frames of an effect are drawn by a render job each
  const also = [effect.sheet && 'a sprite sheet', effect.animated !== 'none' && `an animated ${ANIMATED_NAMES[effect.animated]}`].filter(Boolean)
  const picture = useSettings((s) => s.picture.format)
  const target =
    kind === 'model'
      ? (FORMATS.find((f) => f.value === format)?.label ?? format)
      : (PICTURE_FORMATS.find((f) => f.value === picture)?.label ?? picture)

  // With the question turned off, opening the dialog starts the work.
  useEffect(() => {
    if (open && !confirmBatch && !batch && !(draws && rendering)) void runBatch()
  }, [open, confirmBatch, batch, runBatch, draws, rendering])

  const close = () => {
    setDialog(null)
    // The result stays on screen until the dialog has faded out.
    if (batch && !batch.running) {
      setTimeout(() => {
        if (!useApp.getState().batch?.running) patch({ batch: null })
      }, 200)
    }
  }
  const percent = batch && batch.total ? (batch.done / batch.total) * 100 : 0
  const stopped = batch && !batch.running && batch.done < batch.total
  return (
    <Dialog open={open} onOpenChange={(on) => (on ? setDialog('batch') : close())}>
      <DialogContent className="*:min-w-0 sm:max-w-lg">
        {!batch ? (
          <>
            <DialogHeader>
              <DialogTitle className="font-heading text-base">
                {draws ? 'Draw' : 'Convert'} {count(total)} {noun}
                {total === 1 ? '' : 's'}
                {draws ? '' : ` to ${target}`}
              </DialogTitle>
              <DialogDescription>
                {query ? `Every ${noun} matching “${query}”` : `Every ${noun} in the folder`} is {draws ? 'drawn as PNG frames' : 'converted'} and saved under{' '}
                <span className="break-all text-foreground">{server?.output}</span>. {draws ? 'Frames drawn' : 'Files converted'} before are written again.
              </DialogDescription>
            </DialogHeader>
            {draws && (
              <p className="text-muted-foreground">
                Each effect gets {effect.frames === 1 ? '1 frame' : `${count(effect.frames)} frames`} of {effect.resolution} px
                {also.length ? `, with ${also.join(' and ')}` : ''}, as the frame options say. An archive that holds several effects has every one of them drawn.
              </p>
            )}
            {draws && rendering && <p className="text-mark">A render is running. Wait for it to end, or cancel it, before drawing them all.</p>}
            {kind === 'model' && (
              <p className="text-muted-foreground">
                {changed
                  ? `${changed} export option${changed === 1 ? ' is' : 's are'} changed from the defaults and will be used for every model.`
                  : 'The default export options are used for every model.'}
              </p>
            )}
            <DialogFooter>
              <Button variant="outline" size="sm" onClick={close}>
                Cancel
              </Button>
              <Button size="sm" disabled={!total || (draws && rendering)} onClick={() => void runBatch()}>
                {draws ? 'Draw' : 'Convert'} {count(total)} {noun}
                {total === 1 ? '' : 's'}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 font-heading text-base">
                {!batch.running && !stopped && batch.failed.length === 0 && <CircleCheck className="size-4 text-ok" />}
                {batch.running ? (draws ? 'Drawing the effects' : `Converting to ${target}`) : stopped ? 'Stopped' : draws ? 'Drawn' : 'Converted'}
              </DialogTitle>
              <DialogDescription className="truncate">
                {batch.running ? batch.current || 'Listing the files…' : `Saved under ${server?.output}`}
              </DialogDescription>
            </DialogHeader>
            <div>
              <Progress value={percent} className="h-1.5" />
              <div className="mt-1.5 flex justify-between text-muted-foreground">
                <span>
                  <span className="text-foreground">{count(batch.done)}</span> of {count(batch.total)}
                </span>
                <span>
                  {count(batch.converted)} {draws ? 'drawn' : 'converted'}
                  {batch.failed.length > 0 && <span className="text-destructive">, {count(batch.failed.length)} failed</span>}
                </span>
              </div>
            </div>
            {batch.failed.length > 0 && (
              <ul className="max-h-40 overflow-y-auto rounded-md border border-destructive/30 bg-destructive/5 p-2 text-[0.86rem]">
                {batch.failed.map((failure, i) => (
                  <li key={i} className="flex gap-1.5 py-0.5">
                    <CircleAlert className="mt-0.5 size-3 shrink-0 text-destructive" />
                    <span className="min-w-0 break-words">
                      {failure.path && <span className="font-medium">{failure.path}: </span>}
                      <span className="text-muted-foreground">{failure.error}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <DialogFooter>
              {batch.running ? (
                <>
                  <Button variant="outline" size="sm" onClick={() => setDialog(null)}>
                    Keep going in the background
                  </Button>
                  <Button variant="destructive" size="sm" onClick={stopBatch}>
                    Stop
                  </Button>
                </>
              ) : (
                <Button size="sm" onClick={close}>
                  Done
                </Button>
              )}
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
