import { Pause, Play, Repeat, SkipBack } from 'lucide-react'
import { useRef } from 'react'
import { num } from '@/lib/format'
import { useApp } from '@/lib/store'
import { cn } from '@/lib/utils'
import { Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Toggle } from '@/components/ui/toggle'

const SPEEDS = [0.25, 0.5, 1, 2]
const field = 'bg-field px-2 text-[0.86rem] data-[size=sm]:h-6 dark:bg-field'

/** The scrub track: frame ticks, a filled run and a playhead you can drag. */
function Track({ duration, frames }: { duration: number; frames: number }) {
  const time = useApp((s) => s.time)
  const viewer = useApp((s) => s.viewer)
  const patch = useApp((s) => s.patch)
  const track = useRef<HTMLDivElement>(null)
  const at = duration > 0 ? Math.min(1, time / duration) : 0
  const seekTo = (clientX: number) => {
    const box = track.current!.getBoundingClientRect()
    const k = Math.min(1, Math.max(0, (clientX - box.left) / box.width))
    viewer?.seek(k * duration)
  }
  const step = frames > 1 ? duration / (frames - 1) : duration / 20
  // At most ~60 ticks, however many frames the clip has.
  const every = Math.max(1, Math.ceil(frames / 60))
  const ticks = frames > 1 ? Array.from({ length: Math.floor((frames - 1) / every) + 1 }, (_, i) => i * every) : []
  return (
    <div
      ref={track}
      role="slider"
      tabIndex={0}
      aria-label="Position in the clip"
      aria-valuemin={0}
      aria-valuemax={Number(duration.toFixed(3))}
      aria-valuenow={Number(time.toFixed(3))}
      aria-valuetext={`${num(time, 2)} of ${num(duration, 2)} seconds`}
      className="group relative h-7 min-w-24 flex-1 cursor-ew-resize touch-none rounded-[5px] border border-input/70 bg-field outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId)
        patch({ playing: false })
        seekTo(e.clientX)
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) seekTo(e.clientX)
      }}
      onKeyDown={(e) => {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
        e.preventDefault()
        e.stopPropagation()
        patch({ playing: false })
        viewer?.seek(Math.min(duration, Math.max(0, time + (e.key === 'ArrowRight' ? step : -step))))
      }}
    >
      <div className="absolute inset-y-0 left-0 rounded-l-[4px] bg-primary/20" style={{ width: `${at * 100}%` }} />
      {ticks.map((frame) => (
        <span
          key={frame}
          aria-hidden
          className={cn('absolute bottom-0 w-px bg-muted-foreground/35', frame % (every * 5) === 0 ? 'h-2.5' : 'h-1.5')}
          style={{ left: `${(frame / (frames - 1)) * 100}%` }}
        />
      ))}
      <div className="absolute inset-y-0 w-0.5 -translate-x-1/2 bg-primary" style={{ left: `${at * 100}%` }}>
        <span className="absolute -top-px left-1/2 size-2 -translate-x-1/2 rotate-45 rounded-[1px] bg-primary" />
      </div>
    </div>
  )
}

export function Timeline() {
  const clips = useApp((s) => s.clips)
  const clip = useApp((s) => s.clip)
  const playing = useApp((s) => s.playing)
  const time = useApp((s) => s.time)
  const speed = useApp((s) => s.speed)
  const loop = useApp((s) => s.loop)
  const viewer = useApp((s) => s.viewer)
  const patch = useApp((s) => s.patch)
  const frames = useApp((s) => (s.info?.type === 'awd' ? (s.info.animations.find((a) => a.name === s.clip)?.frames ?? 0) : 0))
  const current = clips.find((c) => c.name === clip)
  if (!current) return null
  const frame = frames > 1 && current.duration > 0 ? Math.round((time / current.duration) * (frames - 1)) + 1 : 1
  return (
    <section aria-label="Animation" className="flex h-11 shrink-0 animate-rise items-center gap-2 border-t border-seam bg-bar px-2">
      <div className="flex items-center gap-0.5">
        <Tip label="Back to the start" side="top">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="Back to the start"
            onClick={() => {
              patch({ playing: false })
              viewer?.seek(0)
            }}
          >
            <SkipBack />
          </Button>
        </Tip>
        <Tip label={playing ? 'Pause' : 'Play'} keys="Space" side="top">
          <Button
            size="icon-sm"
            aria-label={playing ? 'Pause' : 'Play'}
            className="rounded-full"
            onClick={() => patch({ playing: !playing })}
          >
            {playing ? <Pause className="fill-current" /> : <Play className="fill-current" />}
          </Button>
        </Tip>
      </div>
      {clips.length > 1 ? (
        <Select value={current.name} onValueChange={(name) => patch({ clip: name })}>
          <SelectTrigger size="sm" aria-label="Clip" className={cn(field, 'w-36 shrink-0')}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {clips.map((c) => (
              <SelectItem key={c.name} value={c.name}>
                {c.name || 'unnamed'}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <span className="max-w-36 shrink-0 truncate font-medium" title={current.name}>
          {current.name || 'unnamed'}
        </span>
      )}
      <Track duration={current.duration} frames={frames} />
      <output className="w-28 shrink-0 text-right text-[0.86rem]">
        {frames > 1 && (
          <>
            <span className="text-foreground">{frame}</span>
            <span className="text-muted-foreground"> / {frames}</span>
            <span className="mx-1.5 text-seam">|</span>
          </>
        )}
        <span className="text-muted-foreground">{time.toFixed(2)} s</span>
      </output>
      <Select value={String(speed)} onValueChange={(v) => patch({ speed: Number(v) })}>
        <SelectTrigger size="sm" aria-label="Playback speed" className={cn(field, 'w-[4.6rem] shrink-0')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {SPEEDS.map((s) => (
            <SelectItem key={s} value={String(s)}>
              {s}×
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Tip label={loop ? 'Looping: play once instead' : 'Playing once: loop instead'} side="top">
        <Toggle size="sm" aria-label="Loop" pressed={loop} onPressedChange={(on) => patch({ loop: on })} className="size-7 min-w-0 p-0 data-[state=on]:text-mark">
          <Repeat />
        </Toggle>
      </Tip>
    </section>
  )
}
