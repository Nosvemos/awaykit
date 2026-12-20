import { ArrowDownAZ, ArrowDownWideNarrow, Box, FolderClosed, ImageOff, LayoutGrid, List, RefreshCw, Search, Sparkles, X } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { baseName, bytes, count, dirName, extension } from '@/lib/format'
import { api, type FileEntry, type Kind } from '@/lib/api'
import { PICTURE_FORMATS } from '@/lib/choices'
import { sortedFiles, useApp, useSettings } from '@/lib/store'
import { cn } from '@/lib/utils'
import { PanelBar, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Kbd } from '@/components/ui/kbd'

const NAMES: Record<Kind, { many: string; none: string }> = {
  model: { many: 'models', none: 'This folder has no .awd models.' },
  texture: { many: 'textures', none: 'This folder has no .atf, .png or .jpg textures.' },
  effect: { many: 'effects', none: 'This folder has no .awp particle effects, loose or in a .zip archive.' },
}

/** A texture's own picture, asked for only when its place in the list comes near the screen. */
function Thumbnail({ file, edge, className }: { file: FileEntry; edge: number; className?: string }) {
  const [state, setState] = useState<'waiting' | 'shown' | 'failed'>('waiting')
  return (
    <span className={cn('checker grid shrink-0 place-items-center overflow-hidden rounded-[3px] [background-size:8px_8px]', className)}>
      {state === 'failed' ? (
        <ImageOff className="size-3 text-white/80" />
      ) : (
        <img
          src={api.thumbnailUrl(file.path, edge, file.size)}
          alt=""
          loading="lazy"
          decoding="async"
          draggable={false}
          onLoad={() => setState('shown')}
          onError={() => setState('failed')}
          className={cn('max-h-full max-w-full object-contain transition-opacity duration-200', state === 'shown' ? 'opacity-100' : 'opacity-0')}
        />
      )}
    </span>
  )
}

function KindTab({ kind, label }: { kind: Kind; label: string }) {
  const active = useApp((s) => s.kind === kind)
  const setKind = useApp((s) => s.setKind)
  // How many the folder holds, and under a search how many of them it matches.
  const total = useApp((s) => s.listing?.all[kind])
  const matched = useApp((s) => (s.query.trim() ? s.listing?.counts[kind] : undefined))
  return (
    <button
      role="tab"
      aria-selected={active}
      title={
        total === undefined
          ? undefined
          : matched === undefined
            ? `${count(total)} ${NAMES[kind].many}`
            : `${count(matched)} of ${count(total)} ${NAMES[kind].many} ${matched === 1 ? 'matches' : 'match'} the search`
      }
      onClick={() => setKind(kind)}
      className={cn(
        'relative flex h-8 items-center gap-1.5 px-2 font-heading text-[0.9rem] font-semibold outline-none transition-colors focus-visible:bg-accent',
        active ? 'text-foreground' : 'text-muted-foreground hover:text-foreground',
      )}
    >
      {label}
      <span
        aria-hidden
        className={cn(
          'absolute inset-x-1 bottom-0 h-0.5 origin-left rounded-full bg-primary transition-transform duration-200',
          active ? 'scale-x-100' : 'scale-x-0',
        )}
      />
    </button>
  )
}

export function FileBrowser() {
  const kind = useApp((s) => s.kind)
  const query = useApp((s) => s.query)
  const listing = useApp((s) => s.listing)
  const selected = useApp((s) => s.selected)
  const select = useApp((s) => s.select)
  const setQuery = useApp((s) => s.setQuery)
  const refreshFiles = useApp((s) => s.refreshFiles)
  const open = useApp((s) => s.open)
  const folderless = useApp((s) => s.server?.root === null)
  const sort = useSettings((s) => s.sort)
  const grid = useSettings((s) => s.textureList === 'grid') && kind === 'texture'
  const setSettings = useSettings((s) => s.set)
  const list = useRef<HTMLDivElement>(null)

  const files = useMemo(() => sortedFiles(listing, sort), [listing, sort])
  // By name the list is grouped by folder; by size it is one flat list.
  const groups = useMemo(() => {
    if (sort === 'size') return [{ folder: null as string | null, files }]
    const out: { folder: string | null; files: typeof files }[] = []
    for (const file of files) {
      const folder = dirName(file.path)
      if (out.at(-1)?.folder !== folder) out.push({ folder, files: [] })
      out.at(-1)!.files.push(file)
    }
    return out
  }, [files, sort])

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [selected, listing])

  const convertible = (kind === 'texture' ? listing?.counts.atf : listing?.counts[kind]) ?? 0
  const noun = kind === 'model' ? 'model' : kind === 'effect' ? 'effect' : 'ATF texture'
  const verb = kind === 'effect' ? 'Draw' : 'Convert' // the frames of an effect are drawn, not converted
  const picture = useSettings((s) => s.picture.format)
  const target = kind === 'texture' && picture !== 'png' ? ` to ${PICTURE_FORMATS.find((f) => f.value === picture)?.label}` : ''
  const held = listing?.all[kind]
  return (
    <section aria-label="Files" className="flex size-full flex-col bg-card">
      <PanelBar className="gap-0 px-1">
        <div role="tablist" className="flex">
          <KindTab kind="model" label="Models" />
          <KindTab kind="texture" label="Textures" />
          <KindTab kind="effect" label="Effects" />
        </div>
        <div className="ml-auto flex">
          {kind === 'texture' && (
            <Tip label={grid ? 'Shown as a grid of pictures: show a list' : 'Shown as a list: show a grid of pictures'}>
              <Button variant="ghost" size="icon-xs" aria-label={grid ? 'Show the textures as a list' : 'Show the textures as a grid'} onClick={() => setSettings({ textureList: grid ? 'list' : 'grid' })}>
                {grid ? <List /> : <LayoutGrid />}
              </Button>
            </Tip>
          )}
          <Tip label={sort === 'name' ? 'Sorted by name: sort by size' : 'Sorted by size: sort by name'}>
            <Button variant="ghost" size="icon-xs" aria-label="Change the sort order" onClick={() => setSettings({ sort: sort === 'name' ? 'size' : 'name' })}>
              {sort === 'name' ? <ArrowDownAZ /> : <ArrowDownWideNarrow />}
            </Button>
          </Tip>
          <Tip label="Look for new files">
            <Button variant="ghost" size="icon-xs" aria-label="Look for new files" onClick={() => void refreshFiles()}>
              <RefreshCw />
            </Button>
          </Tip>
        </div>
      </PanelBar>

      <div className="relative border-b border-seam/70 p-1.5">
        <Search className="pointer-events-none absolute top-1/2 left-3.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          id="file-search"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              setQuery('')
              e.currentTarget.blur()
            }
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') e.currentTarget.blur()
          }}
          placeholder={held ? `Search ${count(held)} ${NAMES[kind].many}` : `Search ${NAMES[kind].many}`}
          aria-label="Search files"
          className="h-7 w-full rounded-[5px] border border-input/70 bg-field pr-8 pl-7 outline-none placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/30 [&::-webkit-search-cancel-button]:hidden"
        />
        {query ? (
          <button aria-label="Clear the search" onClick={() => setQuery('')} className="absolute top-1/2 right-3 -translate-y-1/2 rounded text-muted-foreground hover:text-foreground">
            <X className="size-3.5" />
          </button>
        ) : (
          <Kbd className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2">/</Kbd>
        )}
      </div>

      <div ref={list} role="listbox" aria-label={NAMES[kind].many} className="min-h-0 flex-1 overflow-y-auto py-1">
        {listing && files.length === 0 && (
          <p className="px-4 py-6 text-center text-muted-foreground">
            {folderless
              ? 'No folder is open yet.'
              : query
                ? `Nothing matches “${query}”.`
                : NAMES[kind].none}
          </p>
        )}
        {groups.map((group) => (
          <div key={group.folder ?? '*'}>
            {group.folder !== null && (
              <div className="sticky top-0 z-10 flex items-center gap-1.5 bg-card/95 px-2.5 py-1 text-[0.8rem] text-muted-foreground backdrop-blur-sm">
                <FolderClosed className="size-3 shrink-0" />
                <span className="truncate" dir="rtl">
                  <bdi>{group.folder || 'this folder'}</bdi>
                </span>
              </div>
            )}
            {grid ? (
              <div className="grid grid-cols-[repeat(auto-fill,minmax(4.6rem,1fr))] gap-0.5 px-1.5 pb-1">
                {group.files.map((file) => {
                  const active = file.path === selected
                  return (
                    <button
                      key={file.path}
                      role="option"
                      aria-selected={active}
                      title={`${file.path}, ${bytes(file.size)}`}
                      onClick={() => select(file.path)}
                      className={cn(
                        'flex min-w-0 flex-col gap-1 rounded-[5px] p-1 text-left outline-none [content-visibility:auto] [contain-intrinsic-size:auto_6.2rem]',
                        active ? 'bg-primary/15 text-foreground ring-1 ring-primary/80 ring-inset' : 'hover:bg-accent/60 focus-visible:bg-accent',
                      )}
                    >
                      <span className="relative block w-full">
                        <Thumbnail key={file.size} file={file} edge={160} className="aspect-square w-full" />
                        {extension(file.path) === 'atf' && (
                          <span className="absolute top-0.5 right-0.5 rounded-[3px] bg-black/65 px-1 text-[0.68rem] leading-[1.35] font-semibold tracking-wide text-white/90">
                            ATF
                          </span>
                        )}
                      </span>
                      <span className="w-full truncate text-center text-[0.8rem] leading-tight">{baseName(file.path)}</span>
                    </button>
                  )
                })}
              </div>
            ) : (
              group.files.map((file) => {
                const active = file.path === selected
                const Icon = file.kind === 'model' ? Box : Sparkles
                return (
                  <button
                    key={file.path}
                    role="option"
                    aria-selected={active}
                    title={file.path}
                    onClick={() => select(file.path)}
                    className={cn(
                      'relative flex h-6.5 w-full items-center gap-2 pr-2.5 pl-4 text-left outline-none [content-visibility:auto] [contain-intrinsic-size:auto_1.625rem]',
                      active ? 'bg-primary/15 text-foreground' : 'hover:bg-accent/60 focus-visible:bg-accent',
                    )}
                  >
                    {active && <span aria-hidden className="absolute inset-y-0 left-0 w-[3px] bg-primary" />}
                    {file.kind === 'texture' ? (
                      <Thumbnail key={file.size} file={file} edge={48} className="-ml-0.5 size-4.5" />
                    ) : (
                      <Icon className={cn('size-3.5 shrink-0', active ? 'text-mark' : 'text-muted-foreground')} />
                    )}
                    <span className="min-w-0 flex-1 truncate">{sort === 'size' ? file.path : baseName(file.path)}</span>
                    <span className="shrink-0 text-[0.8rem] text-muted-foreground">{bytes(file.size)}</span>
                  </button>
                )
              })
            )}
          </div>
        ))}
        {listing && listing.total > files.length && (
          <p className="px-4 py-2 text-center text-[0.8rem] text-muted-foreground">
            Showing the first {count(files.length)} of {count(listing.total)}. Search to narrow the list.
          </p>
        )}
      </div>

      <div className="border-t border-seam p-1.5">
        <Button variant="secondary" size="sm" className="w-full" disabled={!convertible} onClick={() => open('batch')}>
          {!convertible && !query ? `${verb} all ${noun}s${target}…` : query ? `${verb} the ${count(convertible)} matching ${noun}${convertible === 1 ? '' : 's'}${target}…` : `${verb} all ${count(convertible)} ${noun}${convertible === 1 ? '' : 's'}${target}…`}
        </Button>
      </div>
    </section>
  )
}
