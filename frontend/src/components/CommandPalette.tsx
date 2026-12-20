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
import { useEffect, useState } from 'react'
import { api, type Listing } from '@/lib/api'
import type { ReactNode } from 'react'
import { actions, SHADINGS } from '@/lib/actions'
import { baseName, dirName, extension } from '@/lib/format'
import { sortedFiles, useApp, useSettings } from '@/lib/store'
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

const FILE_LIMIT = 300

export function CommandPalette() {
  const open = useApp((s) => s.dialog === 'palette')
  const setDialog = useApp((s) => s.open)
  // Every file in the folder, whichever tab the list is on.
  const [listing, setListing] = useState<Listing | null>(null)
  useEffect(() => {
    if (!open) return
    let current = true
    api
      .files('', '', 2000)
      .then((all) => current && setListing(all))
      .catch(() => {})
    return () => {
      current = false
    }
  }, [open])
  const select = useApp((s) => s.select)
  const viewer = useApp((s) => s.viewer)
  const hasClips = useApp((s) => s.clips.length > 0)
  const canConvert = useApp((s) => s.info !== null && s.info.type !== 'image')
  const switchable = useApp((s) => s.server?.switchable ?? false)
  const isModel = useApp((s) => s.info?.type === 'awd')
  const effects = useApp((s) => s.kind === 'effect')
  const canOpen = useApp((s) => s.info?.type === 'awd' && Boolean(s.blender?.found && s.blender.local))
  const sort = useSettings((s) => s.sort)
  const setView = useSettings((s) => s.setView)
  const togglePanel = useSettings((s) => s.togglePanel)
  const files = sortedFiles(listing, sort).slice(0, FILE_LIMIT)

  const run = (action: () => void) => () => {
    setDialog(null)
    action()
  }
  const commands: { label: string; icon: ReactNode; keys?: string; show?: boolean; run: () => void }[] = [
    { label: 'Open a folder…', icon: <FolderOpen />, keys: 'Ctrl O', show: switchable, run: actions.openFolder },
    { label: 'Convert the open file', icon: <Sparkles />, keys: 'Ctrl Enter', show: canConvert, run: actions.convert },
    { label: effects ? 'Draw every listed effect…' : 'Convert every listed file…', icon: <Layers />, keys: 'Ctrl Shift Enter', run: actions.batch },
    { label: 'Render sprites with Blender', icon: <Clapperboard />, show: isModel, run: actions.showRender },
    { label: 'Open the model in Blender', icon: <ExternalLink />, show: canOpen, run: actions.openInBlender },
    { label: 'Frame the model', icon: <Focus />, keys: 'F', show: Boolean(viewer), run: () => viewer?.frame() },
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

  return (
    <CommandDialog
      open={open}
      onOpenChange={(on) => setDialog(on ? 'palette' : null)}
      title="Search files and commands"
      description="Type to find a file to open or a command to run."
      className="sm:max-w-xl"
    >
      <Command>
        <CommandInput placeholder="Search files and commands" />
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
            <CommandGroup heading={listing && listing.files.length > FILE_LIMIT ? `Files (first ${FILE_LIMIT})` : 'Files'}>
              {files.map((file) => (
                <CommandItem key={file.path} value={file.path} onSelect={run(() => select(file.path))}>
                  {file.kind === 'model' ? <Box /> : file.kind === 'effect' ? <Sparkles /> : extension(file.path) === 'atf' ? <Layers /> : <Image />}
                  <span className="truncate">{baseName(file.path)}</span>
                  <span className="ml-auto truncate pl-4 text-[0.82rem] text-muted-foreground">{dirName(file.path)}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          )}
        </CommandList>
      </Command>
    </CommandDialog>
  )
}
