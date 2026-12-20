// The two dialogs that choose something from disk: a folder to open, and a
// texture file for one channel of the open model.
import { ArrowUp, CornerDownLeft, Folder as FolderIcon, HardDrive, History, House, LoaderCircle, Search } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type FileEntry, type Folder, type Listing } from '@/lib/api'
import { baseName, count, dirName, extension, stem } from '@/lib/format'
import { useApp, useSettings } from '@/lib/store'
import { cn } from '@/lib/utils'
import { Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

const OPENABLE = ['awd', 'atf', 'png', 'jpg', 'jpeg', 'awp', 'zip']
const field =
  'h-7 w-full rounded-[5px] border border-input/70 bg-field px-2 outline-none placeholder:text-muted-foreground/70 focus:border-ring focus:ring-2 focus:ring-ring/30'
const row =
  'flex h-6.5 w-full items-center gap-2 rounded-[5px] px-2 text-left outline-none hover:bg-accent/60 focus-visible:bg-accent [&_svg]:size-3.5 [&_svg]:shrink-0 [&_svg]:text-muted-foreground'

/** The last part of a folder path, whichever way its slashes lean. */
const leaf = (path: string) => path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path

export function FolderDialog() {
  const open = useApp((s) => s.dialog === 'folder')
  const setDialog = useApp((s) => s.open)
  const openFolder = useApp((s) => s.openFolder)
  const root = useApp((s) => s.server?.root)
  const recent = useSettings((s) => s.recent)
  const [folder, setFolder] = useState<Folder | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const asked = useRef(0)

  const go = useCallback((path: string) => {
    const mine = ++asked.current
    api
      .browse(path)
      .then((next) => {
        if (mine !== asked.current) return
        setFolder(next)
        setText(next.path)
        setError(null)
      })
      .catch((problem: Error) => mine === asked.current && setError(problem.message))
  }, [])

  useEffect(() => {
    if (open) go('')
  }, [open, go])

  const choose = async (path: string) => {
    setBusy(true)
    const done = await openFolder(path)
    setBusy(false)
    if (done) setDialog(null)
  }
  const typed = text.trim()
  // A typed file opens its folder and shows the file.
  const isFile = OPENABLE.includes(extension(typed.replace(/\\/g, '/')))
  const others = recent.filter((path) => path !== root)

  return (
    <Dialog open={open} onOpenChange={(on) => setDialog(on ? 'folder' : null)}>
      <DialogContent className="flex h-[min(34rem,86vh)] flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl">
        <DialogHeader className="border-b border-seam bg-bar px-4 py-2.5">
          <DialogTitle className="font-heading text-base">Open a folder</DialogTitle>
          <DialogDescription className="sr-only">
            Choose the folder whose models and textures the page shows. Its subfolders are included.
          </DialogDescription>
        </DialogHeader>
        <form
          className="flex gap-1.5 border-b border-seam/70 p-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!typed) return
            if (isFile) void choose(typed)
            else go(typed)
          }}
        >
          <Tip label="Up one folder">
            <Button type="button" variant="outline" size="icon-sm" aria-label="Up one folder" disabled={!folder?.parent} onClick={() => folder?.parent && go(folder.parent)}>
              <ArrowUp />
            </Button>
          </Tip>
          <input
            aria-label="Folder path"
            value={text}
            spellCheck={false}
            onChange={(e) => setText(e.target.value)}
            placeholder="Type or paste the path of a folder or a file"
            className={field}
          />
          <Tip label="Go to this path">
            <Button type="submit" variant="outline" size="icon-sm" aria-label="Go to this path">
              <CornerDownLeft />
            </Button>
          </Tip>
        </form>
        <div className="flex min-h-0 flex-1">
          <nav aria-label="Places" className="flex w-44 shrink-0 flex-col gap-0.5 overflow-y-auto border-r border-seam bg-bar/60 p-1.5">
            {folder?.places.map((place) => (
              <button key={place.path} className={row} onClick={() => go(place.path)}>
                {place.name === 'Home' ? <House /> : /^[A-Z]:$/.test(place.name) || place.name === '/' ? <HardDrive /> : <FolderIcon />}
                <span className="truncate">{place.name}</span>
              </button>
            ))}
            {others.length > 0 && (
              <>
                <div className="mt-2 px-2 pb-0.5 text-[0.8rem] text-muted-foreground">Opened lately</div>
                {others.map((path) => (
                  <button key={path} className={row} title={path} onClick={() => void choose(path)}>
                    <History />
                    <span className="truncate">{leaf(path)}</span>
                  </button>
                ))}
              </>
            )}
          </nav>
          <div role="list" aria-label="Folders" className="min-w-0 flex-1 overflow-y-auto p-1.5">
            {error ? (
              <p role="alert" className="px-3 py-6 text-center text-destructive">
                {error}
              </p>
            ) : !folder ? (
              <p className="px-3 py-6 text-center text-muted-foreground">Reading the folder…</p>
            ) : folder.folders.length === 0 ? (
              <p className="px-3 py-6 text-center text-muted-foreground">This folder has no folders inside it.</p>
            ) : (
              folder.folders.map((child) => (
                <button key={child.path} role="listitem" className={row} onClick={() => go(child.path)} onDoubleClick={() => void choose(child.path)}>
                  <FolderIcon />
                  <span className="truncate">{child.name}</span>
                </button>
              ))
            )}
          </div>
        </div>
        <div className="flex items-center justify-between gap-3 border-t border-seam bg-bar px-3 py-2">
          <span className="min-w-0 truncate text-muted-foreground">
            {folder &&
              !error &&
              (folder.models
                ? `${count(folder.models)} model${folder.models === 1 ? '' : 's'} right in this folder; its subfolders are searched too.`
                : 'No models right in this folder; its subfolders are searched too.')}
          </span>
          <span className="flex shrink-0 gap-1.5">
            <Button variant="outline" size="sm" onClick={() => setDialog(null)}>
              Cancel
            </Button>
            <Button size="sm" disabled={busy || !typed} onClick={() => void choose(typed)}>
              {busy && <LoaderCircle className="animate-spin" />}
              {isFile ? 'Open this file' : `Open ${folder && typed === folder.path ? leaf(folder.path) : 'this folder'}`}
            </Button>
          </span>
        </div>
      </DialogContent>
    </Dialog>
  )
}

const PICK_LIMIT = 240

export function TexturePicker() {
  const open = useApp((s) => s.dialog === 'texture')
  const channel = useApp((s) => s.picking)
  const selected = useApp((s) => s.selected)
  const setDialog = useApp((s) => s.open)
  const setTexture = useApp((s) => s.setTexture)
  const [query, setQuery] = useState('')
  const [listing, setListing] = useState<Listing | null>(null)

  useEffect(() => {
    if (!open) return
    let current = true
    // Typing settles before the folder is searched again.
    const timer = setTimeout(() => {
      api
        .files('texture', query, { limit: PICK_LIMIT })
        .then((found) => current && setListing(found))
        .catch(() => {})
    }, 140)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [open, query])

  // Files named after the model come first: they are the likely ones.
  const own = selected ? stem(selected).toLowerCase() : ''
  const near = (file: FileEntry) => (own && baseName(file.path).toLowerCase().startsWith(own) ? 0 : 1)
  const files = listing ? [...listing.files].sort((a, b) => near(a) - near(b)) : []
  const pick = (path: string) => {
    if (channel) setTexture(channel, path)
    setDialog(null)
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(on) => {
        setDialog(on ? 'texture' : null)
        if (!on) setQuery('')
      }}
    >
      <DialogContent className="flex h-[min(36rem,86vh)] flex-col gap-0 overflow-hidden p-0 sm:max-w-3xl">
        <DialogHeader className="border-b border-seam bg-bar px-4 py-2.5">
          <DialogTitle className="font-heading text-base">Choose the {channel} texture</DialogTitle>
          <DialogDescription className="sr-only">
            Pick an image from the open folder to use for this channel of the model.
          </DialogDescription>
        </DialogHeader>
        <div className="relative border-b border-seam/70 p-2">
          <Search className="pointer-events-none absolute top-1/2 left-4 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            autoFocus
            type="search"
            aria-label="Search textures"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search the textures in this folder"
            className={cn(field, 'pl-7 [&::-webkit-search-cancel-button]:hidden')}
          />
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {!listing ? (
            <p className="px-3 py-6 text-center text-muted-foreground">Reading the folder…</p>
          ) : files.length === 0 ? (
            <p className="px-3 py-6 text-center text-muted-foreground">
              {query ? `No texture matches “${query}”.` : 'This folder has no .atf, .png or .jpg textures.'}
            </p>
          ) : (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(7.5rem,1fr))] gap-2">
              {files.map((file) => (
                <li key={file.path} className="[content-visibility:auto] [contain-intrinsic-size:auto_9.5rem]">
                  <button
                    title={file.path}
                    onClick={() => pick(file.path)}
                    className="group flex w-full flex-col gap-1 rounded-md p-1 text-left outline-none hover:bg-accent/60 focus-visible:bg-accent"
                  >
                    <span className="checker block aspect-square w-full overflow-hidden rounded-sm ring-1 ring-seam group-hover:ring-primary group-focus-visible:ring-2 group-focus-visible:ring-ring">
                      <img src={api.imageUrl(file.path)} alt="" loading="lazy" decoding="async" className="size-full object-contain" />
                    </span>
                    <span className="truncate">{baseName(file.path)}</span>
                    <span className="-mt-1 truncate text-[0.78rem] text-muted-foreground">{dirName(file.path) || 'this folder'}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {listing && listing.total > files.length && (
            <p className="px-4 py-3 text-center text-[0.8rem] text-muted-foreground">
              Showing the first {count(files.length)} of {count(listing.total)}. Search to narrow the list.
            </p>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
