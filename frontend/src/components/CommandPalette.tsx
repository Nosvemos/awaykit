import {
  Bone,
  Box,
  Camera,
  Clapperboard,
  ExternalLink,
  Focus,
  FolderOpen,
  Image,
  Keyboard,
  Layers,
  Moon,
  PanelLeft,
  PanelRight,
  Play,
  RefreshCw,
  Settings,
  Shapes,
  Sparkles,
} from 'lucide-react'
import { defaultFilter } from 'cmdk'
import { useEffect, useMemo, useState } from 'react'
import { api, type Listing } from '@/lib/api'
import type { ReactNode } from 'react'
import { actions, SHADINGS } from '@/lib/actions'
import { baseName, count, dirName, extension } from '@/lib/format'
import { canConvert, sortedFiles, useApp, useSettings } from '@/lib/store'
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from '@/components/ui/command'

/** How many files are shown at a time: the search, which the server runs, narrows them down. */
const FILE_LIMIT = 300

export function CommandPalette() {
  const open = useApp((s) => s.dialog === 'palette')
  const setDialog = useApp((s) => s.open)
  return (
    <CommandDialog
      open={open}
      onOpenChange={(on) => setDialog(on ? 'palette' : null)}
      title="Search files and commands"
      description="Type to find a file to open or a command to run."
      className="sm:max-w-xl"
    >
      <Palette />
    </CommandDialog>
  )
}

/** Marks a file the server found for what is typed. */
const FOUND = 'found by the server'

/**
 * The palette's own matching, but for the files the server found: those are all
 * shown, the ones it would have matched itself first. The server matches every
 * word anywhere in the path, which this matching may not.
 */
function match(value: string, search: string, keywords?: string[]): number {
  if (keywords?.includes(FOUND)) return Math.max(defaultFilter(value, search), 0.001)
  return defaultFilter(value, search, keywords)
}

/** What the palette holds. It is made anew every time the palette opens, with nothing typed. */
function Palette() {
  const setDialog = useApp((s) => s.open)
  const [typed, setTyped] = useState('')
  const asked = typed.trim()
  // The files of every kind that the typed words match, whichever tab the list is on.
  // The server looks for them, in the whole folder: the page holds a part of a long list.
  const [found, setFound] = useState<{ asked: string; listing: Listing } | null>(null)
  useEffect(() => {
    let current = true
    // Typing settles before the folder is searched again; the first list is asked for at once.
    const timer = setTimeout(
      () => {
        api
          .files('', asked, { limit: FILE_LIMIT })
          // An answer to an older question must not replace a newer one.
          .then((listing) => current && setFound({ asked, listing }))
          .catch(() => {})
      },
      asked ? 140 : 0,
    )
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [asked])
  const select = useApp((s) => s.select)
  const viewer = useApp((s) => s.viewer)
  const fitView = useApp((s) => s.fitView)
  const hasClips = useApp((s) => s.clips.length > 0)
  const convertible = useApp(canConvert)
  const isEffect = useApp((s) => s.info?.type === 'effect')
  const switchable = useApp((s) => s.server?.switchable ?? false)
  const isModel = useApp((s) => s.info?.type === 'awd')
  const effects = useApp((s) => s.kind === 'effect')
  const canOpen = useApp((s) => s.info?.type === 'awd' && Boolean(s.blender?.found && s.blender.local))
  const sort = useSettings((s) => s.sort)
  const setView = useSettings((s) => s.setView)
  const togglePanel = useSettings((s) => s.togglePanel)
  const listing = found?.listing ?? null
  const files = useMemo(() => sortedFiles(listing, sort), [listing, sort])
  // Until the server's answer for what is typed is here, the palette's own matching goes
  // over the files of the answer before.
  const settled = found?.asked === asked

  const run = (action: () => void) => () => {
    setDialog(null)
    action()
  }
  const commands: { label: string; icon: ReactNode; keys?: string; show?: boolean; run: () => void }[] = [
    { label: 'Open a folder…', icon: <FolderOpen />, keys: 'Ctrl O', show: switchable, run: actions.openFolder },
    {
      label: isEffect ? 'Draw the frames of the open effect' : 'Convert the open file',
      icon: <Sparkles />,
      keys: 'Ctrl Enter',
      show: convertible,
      run: actions.convert,
    },
    { label: effects ? 'Draw every listed effect…' : 'Convert every listed file…', icon: <Layers />, keys: 'Ctrl Shift Enter', run: actions.batch },
    { label: 'Render sprites with Blender', icon: <Clapperboard />, show: isModel, run: actions.showRender },
    { label: 'Open the model in Blender', icon: <ExternalLink />, show: canOpen, run: actions.openInBlender },
    {
      label: fitView && !viewer ? 'Fit the texture to the view' : 'Frame the model',
      icon: <Focus />,
      keys: 'F',
      show: Boolean(viewer || fitView),
      run: actions.frame,
    },
    { label: 'Save a picture of the view', icon: <Camera />, show: Boolean(viewer), run: () => viewer?.screenshot() },
    { label: 'Play or pause the animation', icon: <Play />, keys: 'Space', show: hasClips, run: actions.togglePlay },
    ...SHADINGS.map((shading) => ({
      label: `Shading: ${shading}`,
      icon: <Shapes />,
      show: Boolean(viewer),
      run: () => setView({ shading }),
    })),
    { label: 'Show or hide the floor grid', icon: <Shapes />, keys: 'G', show: Boolean(viewer), run: () => actions.toggleView('grid') },
    { label: 'Perspective or orthographic', icon: <Shapes />, keys: '5', show: Boolean(viewer), run: () => actions.toggleView('ortho') },
    { label: 'Show or hide the skeleton', icon: <Bone />, keys: 'B', show: Boolean(viewer), run: () => actions.toggleView('bones') },
    { label: 'Turntable on or off', icon: <Shapes />, keys: 'T', show: Boolean(viewer), run: () => actions.toggleView('turntable') },
    { label: 'Show or hide the file list', icon: <PanelLeft />, keys: '[', run: () => togglePanel('files') },
    { label: 'Show or hide the outliner and properties', icon: <PanelRight />, keys: ']', run: () => togglePanel('side') },
    { label: 'Switch between the dark and light theme', icon: <Moon />, run: actions.cycleTheme },
    { label: 'Look for new files', icon: <RefreshCw />, run: actions.refresh },
    { label: 'Settings', icon: <Settings />, keys: 'Ctrl ,', run: () => setDialog('settings') },
    { label: 'Keyboard shortcuts', icon: <Keyboard />, keys: '?', run: () => setDialog('shortcuts') },
  ]

  const more = listing !== null && listing.total > files.length
  return (
    <Command filter={match}>
      <CommandInput placeholder="Search files and commands" value={typed} onValueChange={setTyped} />
      <CommandList className="max-h-[min(24rem,60vh)]">
        <CommandEmpty>Nothing matches.</CommandEmpty>
        <CommandGroup heading="Commands">
          {commands
            .filter((c) => c.show !== false)
            .map((c) => (
              <CommandItem key={c.label} value={c.label} onSelect={run(c.run)}>
                {c.icon}
                {c.label}
                {c.keys && <CommandShortcut>{c.keys}</CommandShortcut>}
              </CommandItem>
            ))}
        </CommandGroup>
        {files.length > 0 && (
          // A new key lists the files anew: the palette weighs a file once, when it is listed.
          <CommandGroup key={settled ? `found ${asked}` : 'kept'} heading={more ? `Files (the first ${count(files.length)} of ${count(listing.total)}: type to narrow them down)` : 'Files'}>
            {files.map((file) => (
              <CommandItem key={file.path} value={file.path} keywords={settled ? [FOUND] : undefined} onSelect={run(() => select(file.path))}>
                {file.kind === 'model' ? <Box /> : file.kind === 'effect' ? <Sparkles /> : extension(file.path) === 'atf' ? <Layers /> : <Image />}
                <span className="truncate">{baseName(file.path)}</span>
                <span className="ml-auto truncate pl-4 text-[0.82rem] text-muted-foreground">{dirName(file.path)}</span>
              </CommandItem>
            ))}
          </CommandGroup>
        )}
      </CommandList>
    </Command>
  )
}
