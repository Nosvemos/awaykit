import type { Origin } from '@/lib/api'
import type { TextureFormat } from '@/lib/api'
import { FORMATS, TEXTURE_FORMATS } from '@/lib/choices'
import { useSettings } from '@/lib/store'
import { NumberField, Row, Section, Segmented, SwitchRow, TextField } from '@/components/kit'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'

const ORIGINS: { value: Origin; label: string; title: string }[] = [
  { value: 'keep', label: 'Keep', title: 'Leave the model where the file puts it' },
  { value: 'center', label: 'Centre', title: 'Move the middle of the model to the origin' },
  { value: 'base', label: 'Base', title: 'Stand the model on the origin, centred' },
]

const TEXTURE_SIZES = [0, 4096, 2048, 1024, 512, 256]

export function FormatPicker() {
  const format = useSettings((s) => s.format)
  const set = useSettings((s) => s.set)
  return (
    <>
      <Segmented label="Format" value={format} onChange={(value) => set({ format: value })} options={FORMATS} />
      <p className="text-[0.86rem] text-muted-foreground">{FORMATS.find((f) => f.value === format)?.note}</p>
    </>
  )
}

/** The conversion options, shared by the Export tab and the settings. */
export function ExportOptionsForm({ hiddenCount }: { hiddenCount?: number }) {
  const options = useSettings((s) => s.export)
  const format = useSettings((s) => s.format)
  const setExport = useSettings((s) => s.setExport)
  const obj = format === 'obj'
  // An OBJ material cannot name a WebP picture, so those textures stay PNG.
  const stored = obj && options.textureFormat === 'webp' ? 'png' : options.textureFormat
  return (
    <>
      <Section title="Transform">
        <NumberField
          label="Scale"
          value={options.scale}
          min={0.001}
          max={1000}
          step={options.scale >= 10 ? 1 : options.scale >= 1 ? 0.1 : 0.01}
          digits={3}
          unit="×"
          onChange={(scale) => setExport({ scale })}
        />
        <Row label="Origin" hint="Where the model sits in the exported file">
          <Segmented label="Origin" value={options.origin} onChange={(origin) => setExport({ origin })} options={ORIGINS} />
        </Row>
      </Section>
      <Section title="Geometry">
        <SwitchRow
          label="Recompute normals"
          hint="Replace the stored normals with smooth ones worked out from the triangles"
          checked={options.recomputeNormals}
          onChange={(recomputeNormals) => setExport({ recomputeNormals })}
        />
        <SwitchRow
          label={hiddenCount ? `Leave out hidden objects (${hiddenCount})` : 'Leave out hidden objects'}
          hint="Objects hidden in the outliner are not written to the file"
          checked={options.skipHidden}
          onChange={(skipHidden) => setExport({ skipHidden })}
        />
      </Section>
      <Section title="Objects" defaultOpen={Boolean(options.markers || options.exclude)}>
        <TextField
          label="Markers"
          hint="Objects whose name starts with one of these are written as empty nodes: a place on the model, not a shape. Separate names with commas."
          value={options.markers}
          placeholder="gun_, engine_"
          onChange={(markers) => setExport({ markers })}
        />
        <TextField
          label="Leave out"
          hint="Objects whose name matches are not written, nor are their children. * stands for any text. Separate patterns with commas."
          value={options.exclude}
          placeholder="*_shadow, collision"
          onChange={(exclude) => setExport({ exclude })}
        />
      </Section>
      <Section title="Materials">
        <SwitchRow
          label="Find textures by file name"
          hint="When a material names no texture file, look for one whose name matches the model"
          checked={options.findTextures}
          onChange={(findTextures) => setExport({ findTextures })}
        />
        <SwitchRow
          label="Double-sided"
          hint="Draw both faces of every triangle"
          checked={options.doubleSided}
          onChange={(doubleSided) => setExport({ doubleSided })}
          disabled={obj}
        />
        <SwitchRow
          label="Unlit"
          hint="Show textures at full brightness, ignoring lights (KHR_materials_unlit)"
          checked={options.unlit}
          onChange={(unlit) => setExport({ unlit })}
          disabled={obj}
        />
        <Row label="Texture size" hint="Shrink larger textures so their longer side fits">
          <Select value={String(options.maxTextureSize)} onValueChange={(v) => setExport({ maxTextureSize: Number(v) })}>
            <SelectTrigger size="sm" aria-label="Largest texture size" className="w-full bg-field px-2 text-[0.86rem] data-[size=sm]:h-6 dark:bg-field">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {TEXTURE_SIZES.map((size) => (
                <SelectItem key={size} value={String(size)}>
                  {size ? `Up to ${size} px` : 'Original'}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Row>
        <Row label="Texture format" hint="What the textures of the model are stored as">
          <Select value={stored} onValueChange={(v) => setExport({ textureFormat: v as TextureFormat })}>
            <SelectTrigger size="sm" aria-label="Texture format" className="w-full bg-field px-2 text-[0.86rem] data-[size=sm]:h-6 dark:bg-field">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {TEXTURE_FORMATS.map((choice) => (
                <SelectItem key={choice.value} value={choice.value} disabled={obj && choice.value === 'webp'}>
                  {choice.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Row>
        {stored !== 'png' && (
          <NumberField
            label="Texture quality"
            value={options.textureQuality}
            min={1}
            max={100}
            step={1}
            digits={0}
            onChange={(textureQuality) => setExport({ textureQuality })}
          />
        )}
        {stored === 'webp' && (
          <p className="text-[0.86rem] text-muted-foreground">
            WebP textures make a much smaller file, which needs a viewer that knows EXT_texture_webp: Blender, three.js and Babylon.js do.
          </p>
        )}
        {stored === 'jpeg' && <p className="text-[0.86rem] text-muted-foreground">Textures with transparent pixels stay PNG, so nothing is lost.</p>}
        {obj && options.textureFormat === 'webp' && (
          <p className="text-[0.86rem] text-muted-foreground">An OBJ material cannot name WebP textures: they are written as PNG.</p>
        )}
      </Section>
    </>
  )
}
