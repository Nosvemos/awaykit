import { Check, CircleAlert, Download, Ellipsis, FolderOutput, Image, LoaderCircle, Plus, RotateCcw, TriangleAlert, Video } from 'lucide-react'
import { useState } from 'react'
import { api, type ModelInfo, type PictureFormat, type TextureInfo } from '@/lib/api'
import { baseName, bytes, count, extension, kindOf, num } from '@/lib/format'
import { changedExportOptions, shownTab, useApp, useSettings, type SideTab } from '@/lib/store'
import { cn } from '@/lib/utils'
import { FolderButton } from '@/components/FolderButton'
import { PICTURE_FORMATS } from '@/lib/choices'
import { EffectFile, EffectTab } from '@/components/EffectPanel'
import { Fact, NumberField, Section, Segmented, SwitchRow, Tip } from '@/components/kit'
import { ExportOptionsForm, FormatPicker } from '@/components/ExportOptions'
import { RenderBar, RenderTab } from '@/components/RenderPanel'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

const AXES = ['X', 'Y', 'Z'] as const
const TINTS = ['var(--color-axis-x)', 'var(--color-axis-y)', 'var(--color-axis-z)']

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-4 py-6 text-center text-muted-foreground">{children}</p>
}

const CLIP_KINDS = {
  skeleton: { label: 'joints', title: 'Moves the joints of a skeleton' },
  vertex: { label: 'vertices', title: 'Moves the vertices themselves (morph targets)' },
  uv: { label: 'textures', title: 'Slides, turns or stretches the textures on the surface' },
}

function Animations({ info }: { info: ModelInfo }) {
  const include = useSettings((s) => s.export.animations)
  const obj = useSettings((s) => s.format === 'obj')
  const setExport = useSettings((s) => s.setExport)
  const skipped = useApp((s) => s.skippedClips)
  const clip = useApp((s) => s.clip)
  const toggleClip = useApp((s) => s.toggleClip)
  const patch = useApp((s) => s.patch)
  // Several meshes can carry a clip of the same name: it plays and exports as one.
  const clips = [...new Map(info.animations.map((a) => [a.name, a])).values()]
  if (!clips.length) return null
  return (
    <Section title="Animations" aside={<span className="text-[0.8rem] text-muted-foreground">{clips.length}</span>}>
      {obj ? (
        <p className="text-muted-foreground">OBJ holds no animations. Choose GLB or glTF to keep them.</p>
      ) : (
        <>
          <SwitchRow label="Include animations" checked={include} onChange={(animations) => setExport({ animations })} />
          <ul className={cn('flex flex-col', !include && 'pointer-events-none opacity-45')}>
            {clips.map((a) => (
              <li key={a.name} className="flex h-6 items-center gap-2">
                <Checkbox
                  aria-label={`Export ${a.name}`}
                  checked={!skipped[a.name]}
                  onCheckedChange={() => toggleClip(a.name)}
                />
                <button
                  title="Play this clip in the viewport"
                  onClick={() => patch({ clip: a.name, playing: true })}
                  className={cn(
                    'min-w-0 flex-1 truncate rounded-sm text-left outline-none hover:text-mark focus-visible:ring-2 focus-visible:ring-ring/60',
                    clip === a.name && 'text-mark',
                    skipped[a.name] && 'text-muted-foreground line-through',
                  )}
                >
                  {a.name || 'unnamed'}
                </button>
                <span
                  className="shrink-0 text-[0.8rem] text-muted-foreground"
                  title={CLIP_KINDS[a.type].title}
                >
                  {CLIP_KINDS[a.type].label}, {a.frames} fr, {num(a.duration_ms / 1000, 2)} s
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
    </Section>
  )
}

function ConvertBar() {
  const info = useApp((s) => s.info)
  const server = useApp((s) => s.server)
  const converting = useApp((s) => s.converting)
  const result = useApp((s) => s.result)
  const error = useApp((s) => s.convertError)
  const convert = useApp((s) => s.convert)
  const format = useSettings((s) => s.format)
  const picture = useSettings((s) => s.picture.format)
  if (!info || info.type === 'image' || info.type === 'effect') return null
  const target = info.type === 'awd' ? format.toUpperCase().replace('GLTF', 'glTF') : pictureLabel(picture)
  return (
    <div className="shrink-0 border-t border-seam bg-bar p-2.5">
      {result && (
        <div className="mb-2 animate-rise rounded-md border border-ok/35 bg-ok/10 p-2">
          <div className="flex items-center gap-1.5 font-medium">
            <Check className="size-3.5 text-ok" />
            Saved {result.files.length === 1 ? '1 file' : `${result.files.length} files`}
          </div>
          <ul className="mt-1 max-h-24 overflow-y-auto text-[0.86rem]">
            {result.files.map((file) => (
              <li key={file.path} className="flex justify-between gap-3">
                <span className="truncate" title={file.path}>
                  {file.name}
                </span>
                <span className="shrink-0 text-muted-foreground">{bytes(file.size)}</span>
              </li>
            ))}
          </ul>
          {result.warnings.map((warning) => (
            <p key={warning} className="mt-1 flex gap-1.5 text-[0.86rem] text-muted-foreground">
              <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-mark" />
              <span className="min-w-0 break-words">{warning}</span>
            </p>
          ))}
          <div className="mt-2 flex gap-1.5">
            <Button asChild variant="outline" size="xs" className="flex-1">
              <a href={api.downloadUrl(result)} download>
                <Download /> {result.files.length === 1 ? 'Download' : 'Download .zip'}
              </a>
            </Button>
            <FolderButton folder={result.folder} target={result.files[0].path} />
          </div>
        </div>
      )}
      {error && (
        <div role="alert" className="mb-2 flex animate-rise gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 p-2">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-destructive" />
          <span className="min-w-0 break-words">{error}</span>
        </div>
      )}
      <Button className="h-8 w-full font-heading text-[0.95rem] font-semibold" disabled={converting} onClick={() => void convert()}>
        {converting ? <LoaderCircle className="animate-spin" /> : null}
        {converting ? 'Converting…' : result ? `Convert to ${target} again` : `Convert to ${target}`}
      </Button>
      {server && (
        <p className="mt-1.5 flex items-center gap-1.5 text-[0.8rem] text-muted-foreground" title={server.output ?? undefined}>
          <FolderOutput className="size-3 shrink-0" />
          <span className="truncate" dir="rtl">
            <bdi>{server.output}</bdi>
          </span>
        </p>
      )}
    </div>
  )
}

const pictureLabel = (format: PictureFormat) => PICTURE_FORMATS.find((f) => f.value === format)?.label ?? format

/** What an ATF texture is written as. */
function PictureFormatPicker({ info }: { info: TextureInfo }) {
  const picture = useSettings((s) => s.picture)
  const setPicture = useSettings((s) => s.setPicture)
  const lossy = picture.format === 'webp' || picture.format === 'jpeg'
  return (
    <Section title="Format">
      <Segmented label="Format" value={picture.format} onChange={(format) => setPicture({ format })} options={PICTURE_FORMATS} />
      <p className="text-[0.86rem] text-muted-foreground">
        {PICTURE_FORMATS.find((f) => f.value === picture.format)?.note}
        {info.cubemap ? (picture.format === 'dds' ? ' A cube map stays one file.' : ' A cube map is written as six images.') : ''}
      </p>
      {lossy && (
        <NumberField label="Quality" value={picture.quality} min={1} max={100} step={1} digits={0} onChange={(quality) => setPicture({ quality })} />
      )}
    </Section>
  )
}

/**
 * The image each texture channel gets. The converter finds them by file name;
 * a channel can be given another file, or none, for this model.
 */
function TextureChoices({ info }: { info: ModelInfo }) {
  const channels = useApp((s) => s.server?.channels ?? [])
  const chosen = useApp((s) => s.textures)
  const setTexture = useApp((s) => s.setTexture)
  const pickTexture = useApp((s) => s.pickTexture)
  const findTextures = useSettings((s) => s.export.findTextures)
  const found = new Map(findTextures ? info.textures.map((t) => [t.channel, t.path]) : [])
  const shown = channels.filter((channel) => found.has(channel) || channel in chosen)
  const free = channels.filter((channel) => !shown.includes(channel))
  const changes = Object.keys(chosen).length
  return (
    <Section
      title="Textures"
      defaultOpen={shown.length > 0}
      aside={
        changes > 0 && (
          <Tip label="Go back to the textures found by file name" side="left">
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label="Reset the texture choices"
              className="animate-rise text-mark"
              onClick={() => Object.keys(chosen).forEach((channel) => setTexture(channel, undefined))}
            >
              <RotateCcw />
            </Button>
          </Tip>
        )
      }
    >
      {shown.length === 0 && (
        <p className="text-muted-foreground">
          {findTextures ? 'No texture file is named after this model.' : 'Textures are not looked up by file name.'} The textures
          the file itself links to are still used.
        </p>
      )}
      <ul className="flex flex-col gap-1">
        {shown.map((channel) => {
          const own = channel in chosen
          const path = own ? chosen[channel] : found.get(channel)
          return (
            <li key={channel} className="flex items-center gap-2">
              {path ? (
                <span className="checker size-8 shrink-0 overflow-hidden rounded-sm ring-1 ring-seam">
                  <img src={api.imageUrl(path)} alt="" loading="lazy" className="size-full object-cover" />
                </span>
              ) : (
                <span className="grid size-8 shrink-0 place-items-center rounded-sm bg-field text-muted-foreground ring-1 ring-seam">
                  <Image className="size-3.5" />
                </span>
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate capitalize">{channel}</span>
                <span className={cn('block truncate text-[0.8rem]', own ? 'text-mark' : 'text-muted-foreground')} title={path ?? undefined}>
                  {path ? baseName(path) : 'no texture'}
                  {own ? '' : ', found by name'}
                </span>
              </span>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="icon-xs" aria-label={`Change the ${channel} texture`}>
                    <Ellipsis />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-52">
                  <DropdownMenuItem onSelect={() => pickTexture(channel)}>Choose a file…</DropdownMenuItem>
                  <DropdownMenuItem disabled={own && path === null} onSelect={() => setTexture(channel, null)}>
                    No texture
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem disabled={!own} onSelect={() => setTexture(channel, undefined)}>
                    {found.has(channel) ? 'The one found by name' : 'Leave it to the file'}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </li>
          )
        })}
      </ul>
      {free.length > 0 && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="xs" className="self-start">
              <Plus /> Set a texture
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-44">
            {free.map((channel) => (
              <DropdownMenuItem key={channel} className="capitalize" onSelect={() => pickTexture(channel)}>
                {channel}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </Section>
  )
}

function ExportTab({ info }: { info: ModelInfo | TextureInfo | null }) {
  const options = useSettings((s) => s.export)
  const reset = useSettings((s) => s.reset)
  const hiddenCount = useApp((s) => Object.keys(s.hidden).length)
  const changed = changedExportOptions(options)
  if (!info) return <Empty>Reading the file…</Empty>
  if (info.type === 'image') {
    return <Empty>This is already an ordinary image, so there is nothing to convert. Models that use it pick it up on their own.</Empty>
  }
  if (info.type !== 'awd') return <PictureFormatPicker info={info} />
  return (
    <>
      <Section
        title="Format"
        aside={
          changed > 0 && (
            <Tip label={`Put ${changed} changed option${changed === 1 ? '' : 's'} back to default`} side="left">
              <Button variant="ghost" size="icon-xs" aria-label="Reset the export options" className="animate-rise text-mark" onClick={() => reset('export')}>
                <RotateCcw />
              </Button>
            </Tip>
          )
        }
      >
        <FormatPicker />
      </Section>
      <ExportOptionsForm hiddenCount={hiddenCount} />
      <TextureChoices info={info} />
      <Animations info={info} />
    </>
  )
}

function Vector({ label, value, digits = 3, unit }: { label: string; value: number[]; digits?: number; unit?: string }) {
  return (
    <div>
      <div className="mb-1 text-muted-foreground">{label}</div>
      <div className="flex flex-col gap-px">
        {AXES.map((axis, i) => (
          <NumberField key={axis} label={axis} value={value[i]} digits={digits} unit={unit} tint={TINTS[i]} readOnly />
        ))}
      </div>
    </div>
  )
}

function ObjectTab() {
  const nodes = useApp((s) => s.nodes)
  const size = useApp((s) => s.size)
  const node = useApp((s) => s.nodes.find((n) => n.id === s.selectedNode))
  const hidden = useApp((s) => (s.selectedNode ? Boolean(s.hidden[s.selectedNode]) : false))
  const toggleHidden = useApp((s) => s.toggleHidden)
  const viewer = useApp((s) => s.viewer)
  const model = useApp((s) => s.model)
  if (model !== 'ready') return <Empty>{model === 'error' ? 'The model did not load.' : 'Loading the model…'}</Empty>
  if (!node) {
    return (
      <>
        <Section title="Whole model">
          <dl className="flex flex-col gap-1">
            <Fact label="Objects">{count(nodes.filter((n) => n.kind === 'mesh').length)}</Fact>
            <Fact label="Vertices">{count(nodes.reduce((sum, n) => sum + n.vertices, 0))}</Fact>
            <Fact label="Triangles">{count(nodes.reduce((sum, n) => sum + n.triangles, 0))}</Fact>
          </dl>
        </Section>
        {size && (
          <Section title="Dimensions">
            <Vector label="Size as exported" value={size} />
          </Section>
        )}
        <Empty>Click an object in the viewport or the outliner to see its details.</Empty>
      </>
    )
  }
  return (
    <>
      <Section title="Object">
        <dl className="flex flex-col gap-1">
          <Fact label="Name">{node.name || 'unnamed'}</Fact>
          <Fact label="Kind">
            {{ mesh: 'Mesh', group: 'Group', bone: 'Joint of a skeleton', marker: 'Marker', light: 'Light', camera: 'Camera' }[node.kind]}
          </Fact>
          {node.facts?.map(([label, value]) => (
            <Fact key={label} label={label}>
              {value}
            </Fact>
          ))}
          {node.kind === 'mesh' && (
            <>
              <Fact label="Vertices">{count(node.vertices)}</Fact>
              <Fact label="Triangles">{count(node.triangles)}</Fact>
            </>
          )}
        </dl>
        <SwitchRow label="Visible" checked={!hidden} onChange={() => toggleHidden(node.id)} />
        {node.kind === 'camera' && (
          <Button variant="outline" size="sm" className="mt-1 w-full" onClick={() => viewer?.through(node.id)}>
            <Video /> Look through this camera
          </Button>
        )}
      </Section>
      <Section title="Transform">
        <Vector label="Location" value={node.position} />
        <Vector label="Rotation" value={node.rotation} digits={1} unit="°" />
        <Vector label="Scale" value={node.scale} />
      </Section>
      {node.materials.length > 0 && (
        <Section title="Materials">
          <ul className="flex flex-col gap-0.5">
            {node.materials.map((name) => (
              <li key={name} className="flex items-center gap-2">
                <span className="size-2.5 shrink-0 rounded-full bg-gradient-to-br from-mark to-mark/40" />
                <span className="truncate">{name}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </>
  )
}

function ModelFile({ info }: { info: ModelInfo }) {
  const select = useApp((s) => s.select)
  const setKind = useApp((s) => s.setKind)
  const openTexture = (path: string) => {
    setKind('texture')
    select(path)
  }
  const skipped = Object.entries(info.skipped_blocks)
  const metadata = Object.entries(info.metadata)
  return (
    <>
      <Section title="File">
        <dl className="flex flex-col gap-1">
          <Fact label="Name">{baseName(info.file)}</Fact>
          <Fact label="Size">{bytes(info.bytes)}</Fact>
          <Fact label="AWD version">{info.version}</Fact>
          <Fact label="Compression">{info.compression}</Fact>
          {metadata.map(([key, value]) => (
            <Fact key={key} label={key}>
              {value}
            </Fact>
          ))}
        </dl>
      </Section>
      <Section title="Contents">
        <dl className="flex flex-col gap-1">
          <Fact label="Objects">{count(info.nodes.length)}</Fact>
          <Fact label="Vertices">{count(info.vertices)}</Fact>
          <Fact label="Triangles">{count(info.triangles)}</Fact>
          <Fact label="Materials">{count(info.materials.length)}</Fact>
          <Fact label="Animations">{count(info.animations.length)}</Fact>
          {info.skeletons.map((skeleton) => (
            <Fact key={skeleton.name} label="Skeleton">
              {skeleton.name}, {count(skeleton.joints)} joints
            </Fact>
          ))}
          {info.lights.length > 0 && <Fact label="Lights">{count(info.lights.length)}</Fact>}
          {info.cameras.length > 0 && <Fact label="Cameras">{count(info.cameras.length)}</Fact>}
          {info.sky_boxes.map((sky, i) => (
            <Fact key={i} label="Sky box">
              {sky.name || 'unnamed'}
            </Fact>
          ))}
        </dl>
      </Section>
      {info.textures.length > 0 && (
        <Section title="Textures" aside={<span className="text-[0.8rem] text-muted-foreground">{info.textures.length}</span>}>
          <ul className="flex flex-col gap-1">
            {info.textures.map((texture, i) => (
              <li key={i} className="flex items-center gap-2">
                {texture.path ? (
                  <button
                    title={`Open ${texture.path}`}
                    onClick={() => openTexture(texture.path!)}
                    className="checker size-8 shrink-0 overflow-hidden rounded-sm outline-none ring-1 ring-seam hover:ring-primary focus-visible:ring-2 focus-visible:ring-ring"
                  >
                    <img src={api.imageUrl(texture.path)} alt="" loading="lazy" className="size-full object-cover" />
                  </button>
                ) : (
                  <span className="grid size-8 shrink-0 place-items-center rounded-sm bg-field text-muted-foreground ring-1 ring-seam">
                    <Image className="size-3.5" />
                  </span>
                )}
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{texture.name}</span>
                  <span className={cn('block truncate text-[0.8rem]', texture.path ? 'text-muted-foreground' : 'text-mark')}>
                    {texture.channel}
                    {texture.path ? '' : ', file not found'}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {info.materials.length > 0 && (
        <Section title="Materials" defaultOpen={false} aside={<span className="text-[0.8rem] text-muted-foreground">{info.materials.length}</span>}>
          <ul className="flex flex-col gap-1">
            {info.materials.map((material, i) => (
              <li key={i} className="flex justify-between gap-3">
                <span className="truncate">{material.name || 'unnamed'}</span>
                <span className="shrink-0 text-muted-foreground" title={material.methods.join(', ') || undefined}>
                  {[material.type, material.blend === 'normal' ? '' : `${material.blend} blend`].filter(Boolean).join(', ')}
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {skipped.length > 0 && (
        <Section title="Not converted" defaultOpen={false}>
          <p className="text-muted-foreground">Blocks in this file that have no place in the output:</p>
          <dl className="flex flex-col gap-1">
            {skipped.map(([name, total]) => (
              <Fact key={name} label={name}>
                {count(total)}
              </Fact>
            ))}
          </dl>
        </Section>
      )}
    </>
  )
}

function TextureFile({ info }: { info: TextureInfo }) {
  return (
    <Section title="File">
      <dl className="flex flex-col gap-1">
        <Fact label="Name">{baseName(info.file)}</Fact>
        <Fact label="Size">{bytes(info.bytes)}</Fact>
        <Fact label="Kind">{info.type === 'atf' ? 'Adobe Texture Format' : extension(info.file).toUpperCase()}</Fact>
        <Fact label="Dimensions">
          {info.width} × {info.height} px
        </Fact>
        <Fact label="Pixel format">{info.format}</Fact>
        {info.mipmaps !== undefined && <Fact label="Mipmaps">{info.mipmaps}</Fact>}
        {info.cubemap !== undefined && <Fact label="Cube map">{info.cubemap ? 'Yes' : 'No'}</Fact>}
        {info.mode && <Fact label="Mode">{info.mode}</Fact>}
      </dl>
    </Section>
  )
}

export function Properties() {
  const info = useApp((s) => s.info)
  const infoError = useApp((s) => s.infoError)
  const selected = useApp((s) => s.selected)
  const kind = useApp((s) => (s.selected === null ? 'texture' : kindOf(s.selected)))
  const hasNode = useApp((s) => s.selectedNode !== null)
  const tab = useApp((s) => s.tab)
  const patch = useApp((s) => s.patch)
  const rendering = useApp((s) => s.job?.state === 'running')
  // A finished render puts its sprites at the top of the tab: show the tab from its top again.
  const finished = useApp((s) => (s.job?.state === 'done' && s.job.path === s.selected ? s.job.id : ''))
  // The first tab of an effect stands where Export does, so that looking at an
  // effect does not leave the next model open on its Render tab.
  const setTab = (next: SideTab) => patch({ tab: kind === 'effect' && next === 'render' ? 'export' : next })
  const [seenNode, setSeenNode] = useState(false)
  // Picking an object brings its details forward; dropping the pick goes back.
  if (hasNode !== seenNode) {
    setSeenNode(hasNode)
    if (hasNode) setTab('object')
    else if (tab === 'object') setTab('export')
  }
  const tabs: { value: SideTab; label: string }[] =
    kind === 'model'
      ? [
          { value: 'export', label: 'Export' },
          { value: 'object', label: 'Object' },
          { value: 'render', label: 'Render' },
          { value: 'file', label: 'File' },
        ]
      : kind === 'effect'
        ? [
            { value: 'render', label: 'Frames' },
            { value: 'file', label: 'File' },
          ]
        : [
            { value: 'export', label: 'Export' },
            { value: 'file', label: 'File' },
          ]
  const shown = shownTab(selected, tab)
  return (
    <section aria-label="Properties" className="flex size-full flex-col bg-card">
      <div role="tablist" className="flex h-8 shrink-0 items-stretch border-b border-seam bg-bar px-1">
        {tabs.map((t) => (
          <button
            key={t.value}
            role="tab"
            aria-selected={shown === t.value}
            onClick={() => setTab(t.value)}
            className={cn(
              'relative px-2.5 font-heading text-[0.9rem] font-semibold outline-none transition-colors focus-visible:bg-accent',
              shown === t.value ? 'text-foreground' : 'text-muted-foreground hover:text-foreground',
            )}
          >
            {t.label}
            {t.value === 'render' && rendering && (
              <span aria-label="A render is running" className="ml-1 inline-block size-1.5 animate-pulse rounded-full bg-mark align-middle" />
            )}
            <span
              aria-hidden
              className={cn(
                'absolute inset-x-1.5 bottom-0 h-0.5 origin-left rounded-full bg-primary transition-transform duration-200',
                shown === t.value ? 'scale-x-100' : 'scale-x-0',
              )}
            />
          </button>
        ))}
      </div>
      <div key={`${selected}:${shown}:${shown === 'render' ? finished : ''}`} role="tabpanel" className="min-h-0 flex-1 animate-rise overflow-y-auto">
        {infoError ? (
          <div role="alert" className="m-2.5 flex gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 p-2">
            <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-destructive" />
            <span className="min-w-0 break-words">{infoError}</span>
          </div>
        ) : shown === 'export' ? (
          <ExportTab info={info?.type === 'effect' ? null : info} />
        ) : shown === 'object' ? (
          <ObjectTab />
        ) : shown === 'render' && kind === 'effect' ? (
          <EffectTab info={info?.type === 'effect' ? info : null} />
        ) : shown === 'render' ? (
          <RenderTab info={info?.type === 'awd' ? info : null} />
        ) : !info ? (
          <Empty>Reading the file…</Empty>
        ) : info.type === 'awd' ? (
          <ModelFile info={info} />
        ) : info.type === 'effect' ? (
          <EffectFile info={info} />
        ) : (
          <TextureFile info={info} />
        )}
      </div>
      {!infoError && (shown === 'render' ? <RenderBar /> : <ConvertBar />)}
    </section>
  )
}
