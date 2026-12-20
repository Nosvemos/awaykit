import { Folder, LoaderCircle } from 'lucide-react'
import { actions } from '@/lib/actions'
import { baseName, bytes, count, num } from '@/lib/format'
import { useApp } from '@/lib/store'
import { cn } from '@/lib/utils'
import { PathText } from '@/components/kit'

export function StatusBar() {
  const server = useApp((s) => s.server)
  const offline = useApp((s) => s.offline)
  const listing = useApp((s) => s.listing)
  const selected = useApp((s) => s.selected)
  const info = useApp((s) => s.info)
  const batch = useApp((s) => s.batch)
  const job = useApp((s) => s.job)
  const select = useApp((s) => s.select)
  const showRender = useApp((s) => s.showRender)
  const open = useApp((s) => s.open)
  return (
    <footer className="flex h-6 shrink-0 items-center gap-4 border-t border-seam bg-bar px-2.5 text-[0.82rem] text-muted-foreground">
      <button
        disabled={!server?.switchable}
        title={server?.switchable ? (server.root ? `${server.root}: open another folder` : 'Open a folder') : (server?.root ?? undefined)}
        onClick={actions.openFolder}
        className="flex min-w-0 items-center gap-1.5 rounded-sm outline-none enabled:hover:text-foreground focus-visible:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60"
      >
        <Folder className="size-3 shrink-0" />
        {server?.root ? <PathText path={server.root} /> : <span className="truncate">{server ? 'No folder open' : '…'}</span>}
      </button>
      {listing && (
        <span className="hidden shrink-0 sm:inline">
          {count(listing.all.model)} models, {count(listing.all.texture)} textures
          {listing.all.effect > 0 && `, ${count(listing.all.effect)} effects`}
        </span>
      )}
      {selected && info && (
        <span className="hidden min-w-0 truncate md:inline">
          <span className="mr-2 text-foreground">{baseName(selected)}</span>
          {info.type === 'awd'
            ? `AWD ${info.version}, ${count(info.triangles)} triangles, ${bytes(info.bytes)}`
            : info.type === 'effect'
              ? `Particle effect, ${count(info.layers.length)} layer${info.layers.length === 1 ? '' : 's'}, ${num(info.duration, 2)} s, ${bytes(info.bytes)}`
              : `${info.format}, ${info.width} × ${info.height}, ${bytes(info.bytes)}`}
        </span>
      )}
      <span className="ml-auto flex shrink-0 items-center gap-4">
        {batch?.running && (
          <button onClick={() => open('batch')} className="flex items-center gap-1.5 text-foreground outline-none hover:text-mark focus-visible:text-mark">
            <LoaderCircle className="size-3 animate-spin text-mark" />
            {batch.kind === 'effect' ? 'Drawing' : 'Converting'} {count(batch.done)} of {count(batch.total)}
          </button>
        )}
        {job?.state === 'running' && (
          <button
            title={`${baseName(job.path)}: show the render`}
            onClick={() => (select(job.path), showRender())}
            className="flex items-center gap-1.5 text-foreground outline-none hover:text-mark focus-visible:text-mark"
          >
            <LoaderCircle className="size-3 animate-spin text-mark" />
            {job.total && job.done ? `Rendering ${job.done} of ${job.total}` : 'Rendering'}
          </button>
        )}
        <span className="flex items-center gap-1.5" role="status">
          <span className={cn('size-1.5 rounded-full', offline ? 'bg-destructive' : 'bg-ok')} />
          {offline ? 'The server is not answering' : `awaykit ${server?.version ?? ''}`}
        </span>
      </span>
    </footer>
  )
}
