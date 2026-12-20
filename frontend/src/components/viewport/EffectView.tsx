// The stage of a particle effect: its frames, simulated by the server, played in a loop.
import { ChevronDown, Eye, LoaderCircle, Pause, Play, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, type EffectFrames } from '@/lib/api'
import { BACKDROPS } from '@/lib/choices'
import { num } from '@/lib/format'
import { useApp, useSettings } from '@/lib/store'
import { cn } from '@/lib/utils'
import { PanelBar, Segmented, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Message } from './Viewport'

/** The most frames and the largest frame the server simulates for the page. */
const MOST_FRAMES = 120
const LARGEST = 384

interface Loaded extends EffectFrames {
  sheet: ImageBitmap
  key: string
}

const still = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

export function EffectView({ path }: { path: string }) {
  const effect = useApp((s) => s.effectName)
  const playing = useApp((s) => s.playing)
  const patch = useApp((s) => s.patch)
  const options = useSettings((s) => s.effect)
  const setEffect = useSettings((s) => s.setEffect)
  const canvas = useRef<HTMLCanvasElement>(null)
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [error, setError] = useState<{ key: string; text: string } | null>(null)
  const [at, setAt] = useState(0)
  // The picture of the frames is large: it is given back as soon as it is not shown.
  const held = useRef<ImageBitmap | null>(null)
  useEffect(() => () => held.current?.close(), [])
  // The frames on screen are the ones a render writes, only smaller.
  const frames = Math.min(options.frames, MOST_FRAMES)
  const resolution = Math.max(32, Math.min(options.resolution, LARGEST))
  const duration = options.whole ? undefined : options.length
  const key = `${effect ?? ''}:${frames}:${resolution}:${options.margin}:${options.elevation}:${duration ?? ''}`

  useEffect(() => {
    const request = new AbortController()
    // Dragging a number asks once, when the drag rests.
    const timer = setTimeout(() => {
      api
        .effectFrames(
          path,
          { frames, resolution, margin: options.margin, elevation: options.elevation, ...(duration === undefined ? {} : { duration }), effect },
          request.signal,
        )
        .then(async ({ sheet, ...facts }) => {
          const bitmap = await createImageBitmap(sheet)
          if (request.signal.aborted) return bitmap.close()
          held.current?.close()
          held.current = bitmap
          setLoaded({ ...facts, sheet: bitmap, key })
          setAt((frame) => Math.min(frame, facts.frames - 1))
          if (!useApp.getState().playing && !still() && facts.frames > 1) patch({ playing: true })
        })
        .catch((failure: Error) => {
          if (failure.name !== 'AbortError') setError({ key, text: failure.message })
        })
    }, 180)
    return () => {
      clearTimeout(timer)
      request.abort()
    }
  }, [path, effect, frames, resolution, options.margin, options.elevation, duration, key, patch])

  // Play at the speed of the effect: all its frames in the time one run takes.
  useEffect(() => {
    if (!playing || !loaded || loaded.frames < 2) return
    const step = (Math.max(loaded.duration, 0.1) * 1000) / loaded.frames
    const timer = setInterval(() => setAt((frame) => (frame + 1) % loaded.frames), Math.max(step, 16))
    return () => clearInterval(timer)
  }, [playing, loaded])

  const shown = loaded ? Math.min(at, loaded.frames - 1) : 0
  useEffect(() => {
    const context = canvas.current?.getContext('2d')
    if (!context || !loaded) return
    const { size, columns, sheet } = loaded
    context.clearRect(0, 0, size, size)
    context.drawImage(sheet, (shown % columns) * size, Math.floor(shown / columns) * size, size, size, 0, 0, size, size)
  }, [loaded, shown])

  const failed = error?.key === key ? error.text : null
  const waiting = !failed && loaded?.key !== key
  return (
    <div className="flex size-full flex-col">
      <PanelBar className="gap-1.5">
        <Tip label={playing ? 'Pause' : 'Play'} keys="Space">
          <Button variant="ghost" size="icon-xs" aria-label={playing ? 'Pause the effect' : 'Play the effect'} disabled={!loaded || loaded.frames < 2} onClick={() => patch({ playing: !playing })}>
            {playing ? <Pause /> : <Play />}
          </Button>
        </Tip>
        <input
          type="range"
          aria-label="Frame"
          min={0}
          max={Math.max((loaded?.frames ?? 1) - 1, 0)}
          value={shown}
          disabled={!loaded || loaded.frames < 2}
          onChange={(e) => {
            patch({ playing: false })
            setAt(Number(e.target.value))
          }}
          className="h-1 min-w-0 flex-1 accent-(--color-primary)"
        />
        <span className="shrink-0 text-[0.8rem] text-muted-foreground tabular-nums">
          {loaded ? `${shown + 1} / ${loaded.frames}` : ''}
          {loaded && <span className="ml-2 hidden sm:inline">{num(loaded.duration, 2)} s</span>}
        </span>
        {waiting && <LoaderCircle aria-label="Simulating the particles" className="size-3.5 shrink-0 animate-spin text-mark" />}
        <Popover>
          <Tip label="Display">
            <PopoverTrigger asChild>
              <Button variant="ghost" size="xs" aria-label="Display">
                <Eye /> <ChevronDown className="text-muted-foreground" />
              </Button>
            </PopoverTrigger>
          </Tip>
          <PopoverContent align="end" className="w-60 gap-1.5 p-3">
            <Segmented
              label="Backdrop"
              value={options.backdrop}
              onChange={(backdrop) => setEffect({ backdrop })}
              options={[
                { value: 'dark', label: 'Dark' },
                { value: 'checker', label: 'Checker' },
                { value: 'light', label: 'Light' },
              ]}
            />
            <p className="text-[0.86rem] text-muted-foreground">Only what is behind the effect here: the frames are written with a clear background.</p>
          </PopoverContent>
        </Popover>
      </PanelBar>
      <div data-effect-view className={cn('relative grid min-h-0 flex-1 place-items-center overflow-hidden p-6', BACKDROPS[options.backdrop])}>
        {loaded && !failed && (
          <canvas
            ref={canvas}
            role="img"
            aria-label={`Frame ${shown + 1} of ${loaded.frames}`}
            width={loaded.size}
            height={loaded.size}
            className={cn('size-full max-h-[720px] object-contain transition-opacity', waiting && 'opacity-60')}
          />
        )}
        {failed && <Message title="No preview">{failed}</Message>}
        {!loaded && !failed && <Message title="Simulating the particles">The frames appear here in a moment.</Message>}
        {loaded && !failed && (loaded.warnings.length > 0 || options.frames > MOST_FRAMES) && (
          <ul className="absolute bottom-2 left-2 flex max-w-[80%] flex-col gap-0.5 rounded-md border border-seam bg-card/90 px-2 py-1.5 text-[0.82rem] backdrop-blur-sm">
            {loaded.warnings.map((warning) => (
              <li key={warning} className="flex gap-1.5">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-mark" />
                <span className="min-w-0 break-words">{warning}</span>
              </li>
            ))}
            {options.frames > MOST_FRAMES && (
              <li className="text-muted-foreground">
                Showing {MOST_FRAMES} of the {options.frames} frames a render writes.
              </li>
            )}
          </ul>
        )}
      </div>
    </div>
  )
}
