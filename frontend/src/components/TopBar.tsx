import { Moon, PanelBottom, PanelLeft, PanelRight, Search, Settings, Sun } from 'lucide-react'
import { actions, REPOSITORY, SHADINGS } from '@/lib/actions'
import { api } from '@/lib/api'
import { canConvert, useApp, useSettings, type Shading, type ViewDirection } from '@/lib/store'
import { useTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'
import { Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'
import {
  Menubar,
  MenubarCheckboxItem,
  MenubarContent,
  MenubarItem,
  MenubarMenu,
  MenubarRadioGroup,
  MenubarRadioItem,
  MenubarSeparator,
  MenubarShortcut,
  MenubarSub,
  MenubarSubContent,
  MenubarSubTrigger,
  MenubarTrigger,
} from '@/components/ui/menubar'

const SHADING_NAMES: Record<Shading, string> = {
  textured: 'Textured',
  solid: 'Solid',
  wireframe: 'Wireframe',
  normals: 'Normals',
}
const VIEWS: [ViewDirection, string, string][] = [
  ['front', 'Front', '1'],
  ['right', 'Right', '3'],
  ['top', 'Top', '7'],
  ['back', 'Back', 'Shift 1'],
  ['left', 'Left', 'Shift 3'],
  ['bottom', 'Bottom', 'Shift 7'],
]

export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M12 2.6 20.2 7.3v9.4L12 21.4l-8.2-4.7V7.3z" />
      <path d="M3.8 7.3 12 12l8.2-4.7M12 12v9.4" />
    </svg>
  )
}

function Menus() {
  const view = useSettings((s) => s.view)
  const panels = useSettings((s) => s.panels)
  const theme = useSettings((s) => s.theme)
  const setView = useSettings((s) => s.setView)
  const setSettings = useSettings((s) => s.set)
  const togglePanel = useSettings((s) => s.togglePanel)
  const open = useApp((s) => s.open)
  const viewer = useApp((s) => s.viewer)
  const result = useApp((s) => s.result)
  // An effect is not converted: its frames are drawn, by one render at a time.
  const isEffect = useApp((s) => s.info?.type === 'effect')
  const convertible = useApp(canConvert)
  const fitView = useApp((s) => s.fitView)
  const hasFiles = useApp((s) => (s.listing?.files.length ?? 0) > 0)
  const effects = useApp((s) => s.kind === 'effect')
  const switchable = useApp((s) => s.server?.switchable ?? false)
  const isModel = useApp((s) => s.info?.type === 'awd')
  const canOpen = useApp((s) => s.info?.type === 'awd' && Boolean(s.blender?.found && s.blender.local))
  const root = useApp((s) => s.server?.root)
  const openFolder = useApp((s) => s.openFolder)
  const recent = useSettings((s) => s.recent).filter((path) => path !== root)
  const trigger = 'h-6 rounded-[5px] px-2 font-normal text-foreground/85 data-[state=open]:bg-accent'
  return (
    <Menubar className="h-auto gap-0 border-0 bg-transparent p-0 shadow-none">
      <MenubarMenu>
        <MenubarTrigger className={trigger}>File</MenubarTrigger>
        <MenubarContent className="min-w-64">
          <MenubarItem disabled={!switchable} onSelect={actions.openFolder}>
            Open a folder… <MenubarShortcut>Ctrl O</MenubarShortcut>
          </MenubarItem>
          <MenubarSub>
            <MenubarSubTrigger disabled={!switchable || !recent.length}>Open a recent folder</MenubarSubTrigger>
            <MenubarSubContent className="max-w-96">
              {recent.map((path) => (
                <MenubarItem key={path} title={path} onSelect={() => void openFolder(path)}>
                  <span className="truncate" dir="rtl">
                    <bdi>{path}</bdi>
                  </span>
                </MenubarItem>
              ))}
            </MenubarSubContent>
          </MenubarSub>
          <MenubarSeparator />
          <MenubarItem disabled={!convertible} onSelect={actions.convert}>
            {isEffect ? 'Draw the frames' : 'Convert'} <MenubarShortcut>Ctrl Enter</MenubarShortcut>
          </MenubarItem>
          <MenubarItem disabled={!hasFiles} onSelect={actions.batch}>
            {effects ? 'Draw every listed effect…' : 'Convert every listed file…'} <MenubarShortcut>Ctrl Shift Enter</MenubarShortcut>
          </MenubarItem>
          <MenubarItem disabled={!result} asChild>
            <a href={result ? api.downloadUrl(result) : undefined} download>
              Download the result
            </a>
          </MenubarItem>
          <MenubarSeparator />
          <MenubarItem disabled={!isModel} onSelect={actions.showRender}>
            Render sprites…
          </MenubarItem>
          <MenubarItem disabled={!canOpen} onSelect={actions.openInBlender}>
            Open in Blender
          </MenubarItem>
          <MenubarSeparator />
          <MenubarItem disabled={!viewer} onSelect={() => viewer?.screenshot()}>
            Save a picture of the view
          </MenubarItem>
          <MenubarItem onSelect={actions.refresh}>Look for new files</MenubarItem>
          <MenubarSeparator />
          <MenubarItem onSelect={() => open('settings')}>
            Settings… <MenubarShortcut>Ctrl ,</MenubarShortcut>
          </MenubarItem>
        </MenubarContent>
      </MenubarMenu>
      <MenubarMenu>
        <MenubarTrigger className={trigger}>View</MenubarTrigger>
        <MenubarContent className="min-w-56">
          <MenubarCheckboxItem checked={panels.files} onCheckedChange={() => togglePanel('files')}>
            File list <MenubarShortcut>[</MenubarShortcut>
          </MenubarCheckboxItem>
          <MenubarCheckboxItem checked={panels.side} onCheckedChange={() => togglePanel('side')}>
            Outliner and properties <MenubarShortcut>]</MenubarShortcut>
          </MenubarCheckboxItem>
          <MenubarCheckboxItem checked={panels.timeline} onCheckedChange={() => togglePanel('timeline')}>
            Animation timeline
          </MenubarCheckboxItem>
          <MenubarSeparator />
          <MenubarSub>
            <MenubarSubTrigger>Shading</MenubarSubTrigger>
            <MenubarSubContent>
              <MenubarRadioGroup value={view.shading} onValueChange={(shading) => setView({ shading: shading as Shading })}>
                {SHADINGS.map((shading) => (
                  <MenubarRadioItem key={shading} value={shading}>
                    {SHADING_NAMES[shading]}
                  </MenubarRadioItem>
                ))}
              </MenubarRadioGroup>
            </MenubarSubContent>
          </MenubarSub>
          <MenubarSub>
            <MenubarSubTrigger>Overlays</MenubarSubTrigger>
            <MenubarSubContent className="min-w-44">
              <MenubarCheckboxItem checked={view.grid} onCheckedChange={() => actions.toggleView('grid')}>
                Floor grid <MenubarShortcut>G</MenubarShortcut>
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.axes} onCheckedChange={() => actions.toggleView('axes')}>
                Axis lines
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.gizmo} onCheckedChange={() => actions.toggleView('gizmo')}>
                Axis gizmo
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.stats} onCheckedChange={() => actions.toggleView('stats')}>
                Statistics
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.bounds} onCheckedChange={() => actions.toggleView('bounds')}>
                Bounding box
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.bones} onCheckedChange={() => actions.toggleView('bones')}>
                Skeleton <MenubarShortcut>B</MenubarShortcut>
              </MenubarCheckboxItem>
              <MenubarCheckboxItem checked={view.backfaces} onCheckedChange={() => actions.toggleView('backfaces')}>
                Back faces
              </MenubarCheckboxItem>
            </MenubarSubContent>
          </MenubarSub>
          <MenubarSub>
            <MenubarSubTrigger>Look from</MenubarSubTrigger>
            <MenubarSubContent className="min-w-40">
              {VIEWS.map(([direction, label, keys]) => (
                <MenubarItem key={direction} disabled={!viewer} onSelect={() => viewer?.look(direction)}>
                  {label} <MenubarShortcut>{keys}</MenubarShortcut>
                </MenubarItem>
              ))}
            </MenubarSubContent>
          </MenubarSub>
          <MenubarItem disabled={!viewer && !fitView} onSelect={actions.frame}>
            {fitView && !viewer ? 'Fit the texture to the view' : 'Frame the model'} <MenubarShortcut>F</MenubarShortcut>
          </MenubarItem>
          <MenubarCheckboxItem checked={view.ortho} onCheckedChange={() => actions.toggleView('ortho')}>
            Orthographic <MenubarShortcut>5</MenubarShortcut>
          </MenubarCheckboxItem>
          <MenubarCheckboxItem checked={view.turntable} onCheckedChange={() => actions.toggleView('turntable')}>
            Turntable <MenubarShortcut>T</MenubarShortcut>
          </MenubarCheckboxItem>
          <MenubarSeparator />
          <MenubarSub>
            <MenubarSubTrigger>Theme</MenubarSubTrigger>
            <MenubarSubContent>
              <MenubarRadioGroup value={theme} onValueChange={(value) => setSettings({ theme: value as typeof theme })}>
                <MenubarRadioItem value="dark">Dark</MenubarRadioItem>
                <MenubarRadioItem value="light">Light</MenubarRadioItem>
                <MenubarRadioItem value="system">Follow the system</MenubarRadioItem>
              </MenubarRadioGroup>
            </MenubarSubContent>
          </MenubarSub>
        </MenubarContent>
      </MenubarMenu>
      <MenubarMenu>
        <MenubarTrigger className={trigger}>Help</MenubarTrigger>
        <MenubarContent className="min-w-52">
          <MenubarItem onSelect={() => open('shortcuts')}>
            Keyboard shortcuts <MenubarShortcut>?</MenubarShortcut>
          </MenubarItem>
          <MenubarItem asChild>
            <a href={`${REPOSITORY}#readme`} target="_blank" rel="noreferrer">
              Documentation
            </a>
          </MenubarItem>
          <MenubarItem asChild>
            <a href={`${REPOSITORY}/issues`} target="_blank" rel="noreferrer">
              Report a problem
            </a>
          </MenubarItem>
          <MenubarSeparator />
          <MenubarItem onSelect={() => open('about')}>About awd2gltf</MenubarItem>
        </MenubarContent>
      </MenubarMenu>
    </Menubar>
  )
}

export function TopBar() {
  const open = useApp((s) => s.open)
  const panels = useSettings((s) => s.panels)
  const togglePanel = useSettings((s) => s.togglePanel)
  const hasClips = useApp((s) => s.clips.length > 0)
  const theme = useTheme()
  const toggle = (on: boolean) => cn('max-[760px]:hidden', on ? 'text-foreground' : 'text-muted-foreground/60')
  return (
    <header className="grid h-9 shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-3 border-b border-seam bg-bar px-2">
      <div className="flex min-w-0 items-center gap-2">
        <span className="flex items-center gap-1.5 pr-1 pl-0.5">
          <Logo className="size-[1.15rem] text-mark" />
          <span className="font-heading text-[1.02rem] font-semibold tracking-wide">awd2gltf</span>
        </span>
        <Menus />
      </div>
      <button
        onClick={() => open('palette')}
        className="flex h-6 w-[min(34vw,22rem)] items-center gap-2 rounded-[5px] border border-input/70 bg-field px-2 text-muted-foreground outline-none transition-colors hover:border-input hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60 max-sm:w-auto"
      >
        <Search className="size-3.5 shrink-0" />
        <span className="truncate max-sm:hidden">Search files and commands</span>
        <Kbd className="ml-auto max-sm:hidden">Ctrl K</Kbd>
      </button>
      <div className="flex items-center justify-end gap-0.5">
        <Tip label="File list" keys="[">
          <Button variant="ghost" size="icon-xs" aria-label="File list" aria-pressed={panels.files} className={toggle(panels.files)} onClick={() => togglePanel('files')}>
            <PanelLeft />
          </Button>
        </Tip>
        {hasClips && (
          <Tip label="Animation timeline">
            <Button variant="ghost" size="icon-xs" aria-label="Animation timeline" aria-pressed={panels.timeline} className={toggle(panels.timeline)} onClick={() => togglePanel('timeline')}>
              <PanelBottom />
            </Button>
          </Tip>
        )}
        <Tip label="Outliner and properties" keys="]">
          <Button variant="ghost" size="icon-xs" aria-label="Outliner and properties" aria-pressed={panels.side} className={toggle(panels.side)} onClick={() => togglePanel('side')}>
            <PanelRight />
          </Button>
        </Tip>
        <span className="mx-1 h-4 w-px bg-seam" />
        <Tip label={theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme'}>
          <Button variant="ghost" size="icon-xs" aria-label="Switch the theme" onClick={actions.cycleTheme}>
            {theme === 'dark' ? <Sun /> : <Moon />}
          </Button>
        </Tip>
        <Tip label="Settings" keys="Ctrl ,">
          <Button variant="ghost" size="icon-xs" aria-label="Settings" onClick={() => open('settings')}>
            <Settings />
          </Button>
        </Tip>
      </div>
    </header>
  )
}
