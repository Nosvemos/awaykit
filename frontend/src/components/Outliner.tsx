import { Bone, Box, ChevronRight, Crosshair, Eye, EyeOff, FolderTree, Lightbulb, Video } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { count } from '@/lib/format'
import { useApp, type SceneNode } from '@/lib/store'
import { cn } from '@/lib/utils'
import { PanelBar, Tip } from '@/components/kit'
import { Button } from '@/components/ui/button'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from '@/components/ui/context-menu'

/** Ids of the nodes that do not draw: hidden themselves, or inside a hidden parent. */
function useUnseen(nodes: SceneNode[], hidden: Record<string, true>): Set<string> {
  return useMemo(() => {
    const unseen = new Set<string>()
    // Parents come before their children in the list.
    for (const node of nodes) {
      if (hidden[node.id] || (node.parent && unseen.has(node.parent))) unseen.add(node.id)
    }
    return unseen
  }, [nodes, hidden])
}

const ICONS = { mesh: Box, group: FolderTree, bone: Bone, marker: Crosshair, light: Lightbulb, camera: Video }
const KINDS = { mesh: 'Mesh', group: 'Group', bone: 'Joint', marker: 'Marker', light: 'Light', camera: 'Camera' }

/**
 * Which rows have children, and which of those are open. A branch is open
 * unless it holds a skeleton, whose many joints would bury the objects; a row
 * flipped by hand is the other way round.
 */
function useBranches(nodes: SceneNode[], flipped: Record<string, true>) {
  return useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.id, n]))
    const parents = new Set<string>()
    const armatures = new Set<string>()
    for (const node of nodes) {
      if (!node.parent) continue
      parents.add(node.parent)
      if (node.kind === 'bone' && byId.get(node.parent)?.kind !== 'bone') armatures.add(node.parent)
    }
    const open = new Set([...parents].filter((id) => armatures.has(id) === Boolean(flipped[id])))
    const shown: SceneNode[] = []
    const folded = new Set<string>()
    // Parents come before their children in the list.
    for (const node of nodes) {
      if (node.parent && (folded.has(node.parent) || !open.has(node.parent))) folded.add(node.id)
      else shown.push(node)
    }
    return { parents, armatures, open, shown }
  }, [nodes, flipped])
}

export function Outliner() {
  const nodes = useApp((s) => s.nodes)
  const hidden = useApp((s) => s.hidden)
  const flipped = useApp((s) => s.flipped)
  const toggleFlipped = useApp((s) => s.toggleFlipped)
  const selectedNode = useApp((s) => s.selectedNode)
  const model = useApp((s) => s.model)
  const toggleHidden = useApp((s) => s.toggleHidden)
  const patch = useApp((s) => s.patch)
  const unseen = useUnseen(nodes, hidden)
  const { parents, armatures, open, shown } = useBranches(nodes, flipped)
  const list = useRef<HTMLDivElement>(null)
  const hiddenCount = Object.keys(hidden).length
  const objects = nodes.filter((n) => n.kind !== 'bone').length

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [selectedNode])

  const isolate = (id: string) => {
    // Hide every top-level branch but the one holding this node.
    const byId = new Map(nodes.map((n) => [n.id, n]))
    const keep = new Set<string>()
    for (let at = byId.get(id); at; at = at.parent ? byId.get(at.parent) : undefined) keep.add(at.id)
    const next: Record<string, true> = {}
    for (const node of nodes) {
      const parentKept = !node.parent || keep.has(node.parent)
      if (parentKept && !keep.has(node.id)) next[node.id] = true
    }
    patch({ hidden: next, selectedNode: id })
  }

  return (
    <section aria-label="Outliner" className="flex size-full flex-col bg-card">
      <PanelBar title="Outliner">
        {nodes.length > 0 && <span className="text-[0.8rem] text-muted-foreground">{count(objects)}</span>}
        {hiddenCount > 0 && (
          <Button variant="ghost" size="xs" className="ml-auto animate-rise text-muted-foreground" onClick={() => patch({ hidden: {} })}>
            Show all
          </Button>
        )}
      </PanelBar>
      <div ref={list} role="tree" aria-label="Objects in this model" className="min-h-0 flex-1 overflow-y-auto py-1">
        {model === 'loading' &&
          nodes.length === 0 &&
          [72, 54, 63, 40].map((width, i) => (
            <div key={i} className="flex h-6 items-center gap-2 px-3">
              <span className="size-3.5 animate-pulse rounded-sm bg-muted" />
              <span className="h-2.5 animate-pulse rounded-sm bg-muted" style={{ width: `${width}%` }} />
            </div>
          ))}
        {model === 'ready' && nodes.length === 0 && (
          <p className="px-4 py-5 text-center text-muted-foreground">This model has no objects.</p>
        )}
        {shown.map((node) => {
          const active = node.id === selectedNode
          const off = unseen.has(node.id)
          const Icon = armatures.has(node.id) ? Bone : ICONS[node.kind]
          const branch = parents.has(node.id)
          const expanded = open.has(node.id)
          return (
            <ContextMenu key={node.id}>
              <ContextMenuTrigger asChild>
                <div
                  role="treeitem"
                  aria-selected={active}
                  aria-level={node.depth + 1}
                  aria-expanded={branch ? expanded : undefined}
                  tabIndex={0}
                  onClick={() => patch({ selectedNode: active ? null : node.id })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      patch({ selectedNode: active ? null : node.id })
                    }
                    if (e.key === 'h' || e.key === 'H') toggleHidden(node.id)
                    if (branch && (e.key === 'ArrowRight') !== expanded && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
                      e.preventDefault()
                      toggleFlipped(node.id)
                    }
                  }}
                  className={cn(
                    'group relative flex h-6 cursor-default items-center gap-1 pr-1 outline-none',
                    active ? 'bg-primary/15' : 'hover:bg-accent/60 focus-visible:bg-accent',
                  )}
                  style={{ paddingLeft: 4 + node.depth * 14 }}
                >
                  {active && <span aria-hidden className="absolute inset-y-0 left-0 w-[3px] bg-primary" />}
                  {Array.from({ length: node.depth }, (_, i) => (
                    <span key={i} aria-hidden className="absolute inset-y-0 w-px bg-seam/60" style={{ left: 11 + i * 14 }} />
                  ))}
                  {branch ? (
                    <button
                      tabIndex={-1}
                      aria-label={expanded ? `Fold ${node.name}` : `Unfold ${node.name}`}
                      onClick={(e) => {
                        e.stopPropagation()
                        toggleFlipped(node.id)
                      }}
                      className="relative grid size-3.5 shrink-0 place-items-center rounded-sm text-muted-foreground outline-none hover:bg-accent hover:text-foreground"
                    >
                      <ChevronRight className={cn('size-3 transition-transform duration-150', expanded && 'rotate-90')} />
                    </button>
                  ) : (
                    <span aria-hidden className="size-3.5 shrink-0" />
                  )}
                  <Icon
                    aria-label={armatures.has(node.id) ? 'Skeleton' : KINDS[node.kind]} className={cn('size-3.5 shrink-0', active ? 'text-mark' : 'text-muted-foreground', off && 'opacity-40')} />
                  <span className={cn('min-w-0 flex-1 truncate', off && 'text-muted-foreground/60', !node.name && 'italic')}>
                    {node.name || 'unnamed'}
                  </span>
                  {node.kind === 'mesh' && (
                    <span className={cn('shrink-0 text-[0.78rem] text-muted-foreground', off && 'opacity-40')}>{count(node.triangles)}</span>
                  )}
                  {branch && !expanded && armatures.has(node.id) && (
                    <span className="shrink-0 text-[0.78rem] text-muted-foreground">
                      {count(nodes.filter((n) => n.kind === 'bone').length)} joints
                    </span>
                  )}
                  {node.kind !== 'bone' && <Tip label={hidden[node.id] ? 'Show' : 'Hide'} keys="H" side="left">
                    <button
                      aria-label={hidden[node.id] ? `Show ${node.name}` : `Hide ${node.name}`}
                      aria-pressed={Boolean(hidden[node.id])}
                      onClick={(e) => {
                        e.stopPropagation()
                        toggleHidden(node.id)
                      }}
                      className={cn(
                        'grid size-5 shrink-0 place-items-center rounded text-muted-foreground outline-none hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring/60',
                        !hidden[node.id] && 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100',
                      )}
                    >
                      {hidden[node.id] ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
                    </button>
                  </Tip>}
                </div>
              </ContextMenuTrigger>
              <ContextMenuContent className="w-44">
                <ContextMenuItem onSelect={() => patch({ selectedNode: node.id })}>Select</ContextMenuItem>
                <ContextMenuItem onSelect={() => toggleHidden(node.id)}>{hidden[node.id] ? 'Show' : 'Hide'}</ContextMenuItem>
                <ContextMenuItem onSelect={() => isolate(node.id)}>Hide the others</ContextMenuItem>
                <ContextMenuSeparator />
                <ContextMenuItem disabled={!hiddenCount} onSelect={() => patch({ hidden: {} })}>
                  Show all
                </ContextMenuItem>
              </ContextMenuContent>
            </ContextMenu>
          )
        })}
      </div>
    </section>
  )
}
