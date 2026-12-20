import { FolderOpen } from 'lucide-react'
import { useEffect, useState, useSyncExternalStore } from 'react'
import { usePanelRef } from 'react-resizable-panels'
import { actions } from '@/lib/actions'
import { desktop } from '@/lib/desktop'
import { baseName, count, kindOf } from '@/lib/format'
import { useApp, useSettings, type Panels, type ViewDirection } from '@/lib/store'
import { useThemeClass } from '@/lib/theme'
import { CommandPalette } from '@/components/CommandPalette'
import { AboutDialog, BatchDialog, SettingsDialog, ShortcutsDialog } from '@/components/Dialogs'
import { FolderDialog, TexturePicker } from '@/components/Pickers'
import { FileBrowser } from '@/components/FileBrowser'
import { Segmented } from '@/components/kit'
import { Outliner } from '@/components/Outliner'
import { Properties } from '@/components/Properties'
import { StatusBar } from '@/components/StatusBar'
import { Timeline } from '@/components/Timeline'
import { Logo, TopBar } from '@/components/TopBar'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'
import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from '@/components/ui/resizable'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import { EffectView } from '@/components/viewport/EffectView'
import { TextureView } from '@/components/viewport/TextureView'
import { Viewport } from '@/components/viewport/Viewport'

const VIEW_KEYS: Record<string, [ViewDirection, ViewDirection]> = {
  Digit1: ['front', 'back'],
  Numpad1: ['front', 'back'],
  Digit3: ['right', 'left'],
  Numpad3: ['right', 'left'],
  Digit7: ['top', 'bottom'],
  Numpad7: ['top', 'bottom'],
}

function onKey(event: KeyboardEvent) {
  const app = useApp.getState()
  const control = event.ctrlKey || event.metaKey
  const key = event.key.toLowerCase()
  if (control && key === 'k') {
    event.preventDefault()
    app.open(app.dialog === 'palette' ? null : 'palette')
    return
  }
  if (app.dialog) return
  if (control && key === ',') {
    event.preventDefault()
    app.open('settings')
    return
  }
  if (control && key === 'o') {
    event.preventDefault()
    actions.openFolder()
    return
  }
  if (control && event.key === 'Enter') {
    event.preventDefault()
    if (event.shiftKey) actions.batch()
    else actions.convert()
    return
  }
  const target = event.target as HTMLElement
  const typing = target.closest('input, textarea, select, [contenteditable="true"], [role="menu"], [role="listbox"][data-radix-select-viewport]')
  if (typing || control) return
  const run = (action: () => void) => {
    event.preventDefault()
    action()
  }
  if (event.code in VIEW_KEYS) return run(() => app.viewer?.look(VIEW_KEYS[event.code][event.shiftKey ? 1 : 0]))
  if (event.altKey) {
    if (key === 'h') run(actions.showAll)
    return
  }
  // Space and the arrows belong to a focused button, slider or tree row.
  const onControl = target.closest('button, [role="slider"], [role="spinbutton"], [role="tab"], [role="treeitem"], a')
  switch (event.key) {
    case '/':
      return run(actions.focusSearch)
    case '?':
      return run(() => app.open('shortcuts'))
    case 'ArrowDown':
      return onControl && !target.closest('[role="option"]') ? undefined : run(() => app.step(1))
    case 'ArrowUp':
      return onControl && !target.closest('[role="option"]') ? undefined : run(() => app.step(-1))
    case ' ':
      return onControl ? undefined : run(actions.togglePlay)
    case 'Home':
      return run(actions.rewind)
    case 'Escape':
      return app.selectedNode ? run(() => app.patch({ selectedNode: null })) : undefined
    case '[':
      return run(() => useSettings.getState().togglePanel('files'))
    case ']':
      return run(() => useSettings.getState().togglePanel('side'))
  }
  switch (key) {
    case 'f':
      return run(() => app.viewer?.frame())
    case '5':
      return run(() => actions.toggleView('ortho'))
    case 'z':
      return run(actions.nextShading)
    case 'g':
      return run(() => actions.toggleView('grid'))
    case 'b':
      return run(() => actions.toggleView('bones'))
    case 't':
      return run(() => actions.toggleView('turntable'))
    case 'h':
      return target.closest('[role="treeitem"]') ? undefined : run(actions.hideSelected)
  }
}

/** Tie a collapsible panel to its on/off setting, in both directions. */
function usePanel(panel: keyof Panels) {
  const open = useSettings((s) => s.panels[panel])
  const ref = usePanelRef()
  useEffect(() => {
    const handle = ref.current
    if (!handle) return
    if (open && handle.isCollapsed()) handle.expand()
    if (!open && !handle.isCollapsed()) handle.collapse()
  }, [open, ref])
  const onResize = (_size: unknown, _id: unknown, previous: unknown) => {
    // Dragging a panel shut, or open again, flips the setting too.
    if (previous === undefined || !ref.current) return
    const shown = !ref.current.isCollapsed()
    if (shown !== useSettings.getState().panels[panel]) useSettings.getState().togglePanel(panel)
  }
  return { panelRef: ref, onResize, collapsible: true, collapsedSize: 0 }
}

/** "12 models, 40 textures and 3 effects are", leaving out what the folder has none of. */
function contents(counts: { model: number; texture: number; effect: number }): string {
  const parts = [
    [counts.model, 'model'],
    [counts.texture, 'texture'],
    [counts.effect, 'particle effect'],
  ]
    .filter(([total]) => total)
    .map(([total, noun]) => `${count(total as number)} ${noun}${total === 1 ? '' : 's'}`)
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]
  return `${list} ${parts.length === 1 && list.startsWith('1 ') ? 'is' : 'are'}`
}

function Welcome() {
  const offline = useApp((s) => s.offline)
  const listing = useApp((s) => s.listing)
  const server = useApp((s) => s.server)
  const empty = listing !== null && listing.counts.model + listing.counts.texture + listing.counts.effect === 0
  const recent = useSettings((s) => s.recent).filter((path) => path !== server?.root)
  const openFolder = useApp((s) => s.openFolder)
  const folders = server?.switchable && (
    <div className="mt-5 flex flex-col items-center gap-2">
      <Button size="sm" onClick={actions.openFolder}>
        <FolderOpen /> Open a folder…
      </Button>
      {recent.length > 0 && (
        <ul className="mt-1 flex max-w-full flex-col items-center gap-0.5 text-white/60">
          {recent.slice(0, 4).map((path) => (
            <li key={path} className="max-w-full">
              <button
                title={path}
                onClick={() => void openFolder(path)}
                className="block max-w-full truncate rounded-sm px-1.5 outline-none hover:text-white focus-visible:ring-2 focus-visible:ring-ring/60"
                dir="rtl"
              >
                <bdi>{path}</bdi>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
  return (
    <div className="viewport-slate grid size-full place-items-center p-8">
      <div className="max-w-md animate-rise text-center text-white/85">
        <Logo className="mx-auto size-10 text-mark" />
        {offline ? (
          <>
            <h1 className="mt-4 font-heading text-xl font-semibold">The server is not answering</h1>
            <p className="mt-1.5 text-white/65">
              {desktop ? (
                'The part of awd2gltf that reads your files has stopped. Close the application and start it again.'
              ) : (
                <>
                  This page talks to the awd2gltf program on your computer. Start it again with <Kbd>awd2gltf ui</Kbd> and reload.
                </>
              )}
            </p>
          </>
        ) : server && server.root === null ? (
          <>
            <h1 className="mt-4 font-heading text-xl font-semibold">Open a folder to begin</h1>
            <p className="mt-1.5 text-white/65">
              Choose the folder that holds your Away3D models (.awd) and their textures{desktop ? ', or drop it on this window' : ''}.
              Nothing leaves this computer.
            </p>
            {folders}
          </>
        ) : empty ? (
          <>
            <h1 className="mt-4 font-heading text-xl font-semibold">Nothing to open here</h1>
            <p className="mt-1.5 text-white/65">
              <span className="break-all">{server?.root}</span> holds no models (.awd), textures (.atf, .png, .jpg) or particle effects (.awp).{' '}
              {server?.switchable ? (
                'Open the folder that holds your models.'
              ) : (
                <>
                  Start the program on another folder: <Kbd>awd2gltf ui path/to/assets</Kbd>
                </>
              )}
            </p>
            {folders}
          </>
        ) : (
          <>
            <h1 className="mt-4 font-heading text-xl font-semibold">Choose a file to open</h1>
            <p className="mt-1.5 text-white/65">
              {listing
                ? `${contents(listing.counts)} in this folder. Pick one from the list to look at it and convert it.`
                : 'Reading the folder…'}
            </p>
            <p className="mt-5 flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-white/55">
              <span className="flex items-center gap-1.5">
                <Kbd>Ctrl K</Kbd> search
              </span>
              <span className="flex items-center gap-1.5">
                <Kbd>↑</Kbd>
                <Kbd>↓</Kbd> browse
              </span>
              <span className="flex items-center gap-1.5">
                <Kbd>?</Kbd> all shortcuts
              </span>
            </p>
            {folders}
          </>
        )}
      </div>
    </div>
  )
}

function Stage() {
  const selected = useApp((s) => s.selected)
  const showTimeline = useSettings((s) => s.panels.timeline)
  if (!selected) return <Welcome />
  const kind = kindOf(selected)
  const model = kind === 'model'
  return (
    <div className="flex size-full flex-col">
      <div className="min-h-0 flex-1">
        {model ? (
          <Viewport path={selected} />
        ) : kind === 'effect' ? (
          <EffectView key={selected} path={selected} />
        ) : (
          <TextureView key={selected} path={selected} />
        )}
      </div>
      {model && showTimeline && <Timeline />}
    </div>
  )
}

function Side() {
  const selected = useApp((s) => s.selected)
  if (!selected) {
    return (
      <div className="grid size-full place-items-center bg-card p-6 text-center text-muted-foreground">
        Open a file to see what is inside it and how it will be converted.
      </div>
    )
  }
  if (kindOf(selected) !== 'model') return <Properties />
  return (
    <ResizablePanelGroup orientation="vertical">
      <ResizablePanel id="outliner" defaultSize="34%" minSize={90}>
        <Outliner />
      </ResizablePanel>
      <ResizableHandle className="bg-seam" />
      <ResizablePanel id="properties" minSize={200}>
        <Properties />
      </ResizablePanel>
    </ResizablePanelGroup>
  )
}

const narrow = window.matchMedia('(max-width: 760px)')
const watchNarrow = (notify: () => void) => {
  narrow.addEventListener('change', notify)
  return () => narrow.removeEventListener('change', notify)
}

type Pane = 'files' | 'view' | 'details'

/** A narrow window shows one pane at a time: the list, the view or the details. */
function Compact() {
  const selected = useApp((s) => s.selected)
  const [chosen, setChosen] = useState<{ pane: Pane; selected: string | null }>({ pane: 'files', selected: null })
  // Opening a file moves to the view; after that the choice is the user's.
  const pane = chosen.selected === selected ? chosen.pane : selected ? 'view' : 'files'
  return (
    <div className="flex size-full flex-col">
      <div className="shrink-0 border-b border-seam bg-bar p-1.5">
        <Segmented
          label="Pane"
          value={pane}
          onChange={(next) => setChosen({ pane: next, selected })}
          options={[
            { value: 'files', label: 'Files' },
            { value: 'view', label: 'View' },
            { value: 'details', label: 'Details' },
          ]}
        />
      </div>
      <div className="min-h-0 flex-1">{pane === 'files' ? <FileBrowser /> : pane === 'view' ? <Stage /> : <Side />}</div>
    </div>
  )
}

function Workspace({ isModel }: { isModel: boolean }) {
  const files = usePanel('files')
  const side = usePanel('side')
  return (
    <ResizablePanelGroup orientation="horizontal">
      <ResizablePanel id="files" defaultSize={264} minSize={190} maxSize={480} {...files}>
        <FileBrowser />
      </ResizablePanel>
      <ResizableHandle className="bg-seam" />
      <ResizablePanel id="stage" minSize={280}>
        <Stage />
      </ResizablePanel>
      <ResizableHandle className="bg-seam" />
      <ResizablePanel id="side" defaultSize={312} minSize={250} maxSize={540} {...side}>
        <div key={isModel ? 'model' : 'other'} className="size-full">
          <Side />
        </div>
      </ResizablePanel>
    </ResizablePanelGroup>
  )
}

export default function App() {
  useThemeClass()
  const compact = useSyncExternalStore(watchNarrow, () => narrow.matches)
  const selected = useApp((s) => s.selected)
  const isModel = selected !== null && kindOf(selected) === 'model'

  useEffect(() => {
    void useApp.getState().boot()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    document.title = selected ? `${baseName(selected)} – awd2gltf` : 'awd2gltf'
  }, [selected])

  return (
    <TooltipProvider delayDuration={350}>
      <div className="flex h-dvh flex-col bg-background text-foreground">
        <TopBar />
        <main className="min-h-0 flex-1">
          {compact ? <Compact /> : <Workspace isModel={isModel} />}
        </main>
        <StatusBar />
      </div>
      <CommandPalette />
      <SettingsDialog />
      <ShortcutsDialog />
      <AboutDialog />
      <BatchDialog />
      <FolderDialog />
      <TexturePicker />
      <Toaster position="top-center" offset={44} />
    </TooltipProvider>
  )
}
