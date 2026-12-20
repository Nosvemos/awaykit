import { ChevronDown, Eye, Maximize, Minus, Plus } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { BACKDROPS } from '@/lib/choices'
import { useApp, useSettings, type Channel } from '@/lib/store'
import { cn } from '@/lib/utils'
import { PanelBar, Segmented, SwitchRow, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Message } from './Viewport'

// Colour matrices that show one channel as grey, or drop the alpha.
const CHANNEL_MATRIX: Partial<Record<Channel, string>> = {
  rgb: '1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 0 1',
  r: '1 0 0 0 0  1 0 0 0 0  1 0 0 0 0  0 0 0 0 1',
  g: '0 1 0 0 0  0 1 0 0 0  0 1 0 0 0  0 0 0 0 1',
  b: '0 0 1 0 0  0 0 1 0 0  0 0 1 0 0  0 0 0 0 1',
  a: '0 0 0 1 0  0 0 0 1 0  0 0 0 1 0  0 0 0 0 1',
}

interface Pose {
  scale: number
  x: number
  y: number
}

export function TextureView({ path }: { path: string }) {
  const options = useSettings((s) => s.texture)
  const setTexture = useSettings((s) => s.setTexture)
  const infoError = useApp((s) => s.infoError)
  const frame = useRef<HTMLDivElement>(null)
  const [natural, setNatural] = useState<{ w: number; h: number } | null>(null)
  const [failed, setFailed] = useState(false)
  const [pose, setPose] = useState<Pose>({ scale: 1, x: 0, y: 0 })
  const drag = useRef<{ x: number; y: number; pose: Pose } | null>(null)
  const url = api.imageUrl(path)
  const tiles = options.tile ? 3 : 1

  const fit = useCallback(
    (size = natural) => {
      const box = frame.current?.getBoundingClientRect()
      if (!box || !size) return
      const scale = Math.min((box.width * 0.86) / (size.w * tiles), (box.height * 0.86) / (size.h * tiles), 16)
      setPose({ scale, x: 0, y: 0 })
    },
    [natural, tiles],
  )

  useEffect(() => fit(), [fit])

  // The F key and the View menu fit the texture through this.
  useEffect(() => {
    const fitView = () => fit()
    useApp.getState().patch({ fitView })
    return () => {
      if (useApp.getState().fitView === fitView) useApp.getState().patch({ fitView: null })
    }
  }, [fit])

  const zoomBy = (factor: number, at?: { x: number; y: number }) =>
    setPose((p) => {
      const scale = Math.min(64, Math.max(0.02, p.scale * factor))
      const k = scale / p.scale
      // Keep the point under the cursor where it is.
      return at ? { scale, x: at.x - (at.x - p.x) * k, y: at.y - (at.y - p.y) * k } : { scale, x: p.x * k, y: p.y * k }
    })

  const width = (natural?.w ?? 0) * tiles
  const height = (natural?.h ?? 0) * tiles
  const filter = options.channel === 'rgba' ? undefined : `url(#channel-${options.channel})`
  return (
    <div className="flex size-full flex-col">
      <PanelBar className="@container gap-1.5">
        <Segmented
          label="Channels"
          className="w-auto"
          value={options.channel}
          onChange={(channel) => setTexture({ channel })}
          options={[
            { value: 'rgba', label: 'RGBA', title: 'Colour with transparency' },
            { value: 'rgb', label: 'RGB', title: 'Colour without transparency' },
            { value: 'r', label: 'R', title: 'Red channel' },
            { value: 'g', label: 'G', title: 'Green channel' },
            { value: 'b', label: 'B', title: 'Blue channel' },
            { value: 'a', label: 'A', title: 'Alpha channel' },
          ]}
        />
        <div className="ml-auto flex items-center gap-0.5">
          <Popover>
            <Tip label="Display">
              <PopoverTrigger asChild>
                <Button variant="ghost" size="xs" aria-label="Display">
                  <Eye /> <ChevronDown className="text-muted-foreground" />
                </Button>
              </PopoverTrigger>
            </Tip>
            <PopoverContent align="end" className="w-60 gap-1.5 p-3">
              <SwitchRow label="Tile 3 × 3" hint="Repeat the texture to check its seams" checked={options.tile} onChange={(tile) => setTexture({ tile })} />
              <SwitchRow label="Smooth pixels" hint="Smooth pixels when zoomed in" checked={options.smooth} onChange={(smooth) => setTexture({ smooth })} />
              <Segmented
                label="Backdrop"
                className="mt-1"
                value={options.backdrop}
                onChange={(backdrop) => setTexture({ backdrop })}
                options={[
                  { value: 'checker', label: 'Checker' },
                  { value: 'dark', label: 'Dark' },
                  { value: 'light', label: 'Light' },
                ]}
              />
            </PopoverContent>
          </Popover>
          <Tip label="Zoom out">
            <Button variant="ghost" size="icon-xs" className="hidden @[400px]:inline-flex" aria-label="Zoom out" onClick={() => zoomBy(1 / 1.5)}>
              <Minus />
            </Button>
          </Tip>
          <Tip label="Actual size">
            <Button variant="ghost" size="xs" className="hidden w-14 @[400px]:inline-flex" onClick={() => setPose({ scale: 1, x: 0, y: 0 })}>
              {Math.round(pose.scale * 100)}%
            </Button>
          </Tip>
          <Tip label="Zoom in">
            <Button variant="ghost" size="icon-xs" className="hidden @[400px]:inline-flex" aria-label="Zoom in" onClick={() => zoomBy(1.5)}>
              <Plus />
            </Button>
          </Tip>
          <Tip label="Fit to the view" keys="F">
            <Button variant="ghost" size="icon-xs" aria-label="Fit to the view" onClick={() => fit()}>
              <Maximize />
            </Button>
          </Tip>
        </div>
      </PanelBar>
      <div
        ref={frame}
        data-texture-view
        className={cn('relative min-h-0 flex-1 cursor-grab touch-none overflow-hidden active:cursor-grabbing', BACKDROPS[options.backdrop])}
        onWheel={(e) => {
          const box = e.currentTarget.getBoundingClientRect()
          zoomBy(e.deltaY < 0 ? 1.2 : 1 / 1.2, {
            x: e.clientX - box.left - box.width / 2,
            y: e.clientY - box.top - box.height / 2,
          })
        }}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = { x: e.clientX, y: e.clientY, pose }
        }}
        onPointerMove={(e) => {
          const d = drag.current
          if (d) setPose({ ...d.pose, x: d.pose.x + e.clientX - d.x, y: d.pose.y + e.clientY - d.y })
        }}
        onPointerUp={() => (drag.current = null)}
        onDoubleClick={() => fit()}
      >
        <svg className="absolute size-0" aria-hidden>
          {Object.entries(CHANNEL_MATRIX).map(([channel, values]) => (
            <filter key={channel} id={`channel-${channel}`} x="0" y="0" width="1" height="1" colorInterpolationFilters="sRGB">
              <feColorMatrix type="matrix" values={values} />
            </filter>
          ))}
        </svg>
        {/* The hidden image measures the texture; the tiled box draws it. */}
        <img
          key={path}
          src={url}
          alt=""
          className="hidden"
          onLoad={(e) => {
            const size = { w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight }
            setNatural(size)
            fit(size)
          }}
          onError={() => setFailed(true)}
        />
        {natural && !failed && (
          <div
            role="img"
            aria-label={path}
            className="absolute top-1/2 left-1/2 animate-rise shadow-[0_0_0_1px_rgb(0_0_0/0.35)]"
            style={{
              width: width * pose.scale,
              height: height * pose.scale,
              marginLeft: (-width * pose.scale) / 2 + pose.x,
              marginTop: (-height * pose.scale) / 2 + pose.y,
              backgroundImage: `url("${url}")`,
              backgroundSize: `${natural.w * pose.scale}px ${natural.h * pose.scale}px`,
              imageRendering: options.smooth ? 'auto' : 'pixelated',
              filter,
            }}
          />
        )}
        {failed && <Message title="No preview">{infoError ?? 'This texture could not be decoded.'}</Message>}
      </div>
    </div>
  )
}
