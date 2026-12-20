// What the properties panel shows of a particle effect: how its frames are drawn, and what is in it.
import { RotateCcw, TriangleAlert } from 'lucide-react'
import type { EffectInfo } from '@/lib/api'
import { baseName, bytes, count, extension, num, stem } from '@/lib/format'
import { changedEffectOptions, useApp, useSettings } from '@/lib/store'
import { cn } from '@/lib/utils'
import { Fact, NumberField, Section, SwitchRow, Tip } from '@/components/kit'
import { AnimatedOptions, Sprites } from '@/components/RenderPanel'
import { Button } from '@/components/ui/button'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const BLENDS: Record<string, string> = { add: 'adds light', normal: 'covers', multiply: 'darkens', screen: 'brightens' }

/** The effects of an archive that holds more than one. */
function Members({ info }: { info: EffectInfo }) {
  const setEffectName = useApp((s) => s.setEffectName)
  const effects = info.effects ?? []
  if (effects.length < 2) return null
  return (
    <Section title="Effect" aside={<span className="text-[0.8rem] text-muted-foreground">{effects.length}</span>}>
      <Select value={info.effect ?? effects[0]} onValueChange={setEffectName}>
        <SelectTrigger size="sm" aria-label="Effect" className="w-full bg-field px-2 text-[0.86rem] data-[size=sm]:h-6 dark:bg-field">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {effects.map((name) => (
            <SelectItem key={name} value={name}>
              {stem(name)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <p className="text-[0.86rem] text-muted-foreground">This archive holds {effects.length} effects. Each is drawn on its own.</p>
    </Section>
  )
}

export function EffectTab({ info }: { info: EffectInfo | null }) {
  const options = useSettings((s) => s.effect)
  const setEffect = useSettings((s) => s.setEffect)
  const reset = useSettings((s) => s.reset)
  if (!info) return <p className="px-4 py-6 text-center text-muted-foreground">Reading the effect…</p>
  const changed = changedEffectOptions(options)
  const length = options.whole ? info.duration : options.length
  const rate = length > 0 ? options.frames / length : 0
  return (
    <>
      <Sprites />
      <Members info={info} />
      <Section
        title="Frames"
        aside={
          changed > 0 && (
            <Tip label={`Put ${changed} changed option${changed === 1 ? '' : 's'} back to default`} side="left">
              <Button variant="ghost" size="icon-xs" aria-label="Reset the frame options" className="animate-rise text-mark" onClick={() => reset('effect')}>
                <RotateCcw />
              </Button>
            </Tip>
          )
        }
      >
        <NumberField label="Frames" value={options.frames} min={1} max={1000} step={1} digits={0} onChange={(frames) => setEffect({ frames })} />
        <NumberField label="Size" value={options.resolution} min={16} max={4096} step={16} digits={0} unit=" px" onChange={(resolution) => setEffect({ resolution })} />
        <NumberField label="Margin" value={options.margin} min={0.05} max={10} step={0.05} digits={2} unit="×" onChange={(margin) => setEffect({ margin })} />
        <NumberField label="Height" value={options.elevation} min={-90} max={90} step={1} digits={0} unit="°" onChange={(elevation) => setEffect({ elevation })} />
        <SwitchRow
          label="Whole effect"
          hint="Draw the effect from its start to its end. Off, only its first seconds are drawn"
          checked={options.whole}
          onChange={(whole) => setEffect({ whole })}
        />
        {!options.whole && (
          <NumberField label="Length" value={options.length} min={0.05} max={3600} step={0.1} digits={2} unit=" s" onChange={(length) => setEffect({ length })} />
        )}
        <p className="text-[0.86rem] text-muted-foreground">
          {options.frames === 1
            ? 'One picture, from the start of the effect.'
            : options.whole
              ? `One run of the effect, ${num(length, 2)} s, as ${options.frames} frames: ${num(rate, rate < 10 ? 1 : 0)} a second.`
              : `The first ${num(length, 2)} s of the effect, as ${options.frames} frames: ${num(rate, rate < 10 ? 1 : 0)} a second.`}{' '}
          A margin above 1 leaves room around the particles. The height is how far the camera stands above the front of the effect: 90° looks straight down.
        </p>
      </Section>
      <Section title="Output">
        <SwitchRow
          label="Crop to the effect"
          hint="Cut every frame to the one box that holds the particles in all of them"
          checked={options.crop}
          onChange={(crop) => setEffect({ crop })}
        />
        {options.crop && (
          <NumberField label="Padding" value={options.padding} min={0} max={256} step={1} digits={0} unit=" px" onChange={(padding) => setEffect({ padding })} />
        )}
        <SwitchRow
          label="Sprite sheet"
          hint="Also write every frame into one image, with a JSON file that says where each one is"
          checked={options.sheet}
          onChange={(sheet) => setEffect({ sheet })}
        />
        {options.sheet && (
          <NumberField label="Columns" value={options.columns} min={1} max={64} step={1} digits={0} onChange={(columns) => setEffect({ columns })} />
        )}
        <AnimatedOptions options={options} set={setEffect} ownSpeed={Math.min(100, Math.max(0.1, rate || 12))} />
        <p className="text-[0.86rem] text-muted-foreground">The frames are PNG files with a clear background. No Blender is needed.</p>
      </Section>
    </>
  )
}

export function EffectFile({ info }: { info: EffectInfo }) {
  const archive = extension(info.file) === 'zip'
  const particles = info.layers.reduce((sum, layer) => sum + layer.particles, 0)
  return (
    <>
      <Section title="File">
        <dl className="flex flex-col gap-1">
          <Fact label="Name">{baseName(info.file)}</Fact>
          <Fact label="Size">{bytes(info.bytes)}</Fact>
          <Fact label="Kind">{archive ? 'Archive of an Away3D particle effect' : 'Away3D particle effect'}</Fact>
          {archive && info.effect && <Fact label="Effect">{info.effect}</Fact>}
          <Fact label="Runs for">{num(info.duration, 2)} s</Fact>
          <Fact label="Particles">{count(particles)}</Fact>
        </dl>
      </Section>
      <Section title="Layers" aside={<span className="text-[0.8rem] text-muted-foreground">{info.layers.length}</span>}>
        <ul className="flex flex-col gap-1.5">
          {info.layers.map((layer, i) => (
            <li key={i} className="min-w-0">
              <span className="flex justify-between gap-3">
                <span className="truncate">{layer.name || 'unnamed'}</span>
                <span className="shrink-0 text-muted-foreground" title={`Blend mode: ${layer.blend}`}>
                  {count(layer.particles)} {layer.particles === 1 ? 'particle' : 'particles'}, {BLENDS[layer.blend.toLowerCase()] ?? layer.blend}
                </span>
              </span>
              <span className={cn('block truncate text-[0.8rem]', layer.found ? 'text-muted-foreground' : 'text-mark')} title={layer.texture}>
                {layer.texture ? `${baseName(layer.texture)}${layer.found ? '' : ', file not found'}` : 'no texture'}
              </span>
              {layer.unknown_nodes.length > 0 && (
                <span className="flex gap-1.5 text-[0.8rem] text-muted-foreground">
                  <TriangleAlert className="mt-0.5 size-3 shrink-0 text-mark" />
                  <span className="min-w-0 break-words">Not simulated: {layer.unknown_nodes.join(', ')}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      </Section>
    </>
  )
}
