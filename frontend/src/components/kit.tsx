// Small building blocks shared by the panels.
import { ChevronRight } from 'lucide-react'
import { useRef, useState, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { num, tidyPath } from '@/lib/format'
import { useApp } from '@/lib/store'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { Kbd } from '@/components/ui/kbd'
import { Switch } from '@/components/ui/switch'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'

export function Tip({
  label,
  keys,
  side = 'bottom',
  children,
}: {
  label: string
  keys?: string
  side?: 'top' | 'bottom' | 'left' | 'right'
  children: ReactNode
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side={side} className="flex items-center gap-2">
        {label}
        {keys && <Kbd>{keys}</Kbd>}
      </TooltipContent>
    </Tooltip>
  )
}

/** A folder path on one line. The home folder is written "~", and a path too long for its place loses its start, not its end. */
export function PathText({ path, className }: { path: string; className?: string }) {
  const home = useApp((s) => s.server?.home)
  return (
    <span className={cn('truncate', className)} dir="rtl">
      <bdi>{tidyPath(path, home)}</bdi>
    </span>
  )
}

/** The strip at the top of a panel: its name on the left, its tools on the right. */
export function PanelBar({ title, children, className }: { title?: ReactNode; children?: ReactNode; className?: string }) {
  return (
    <div className={cn('flex h-8 shrink-0 items-center gap-1 border-b border-seam bg-bar px-2', className)}>
      {title && <h2 className="font-heading text-[0.86rem] font-semibold tracking-wide text-muted-foreground">{title}</h2>}
      {children}
    </div>
  )
}

export function Section({
  title,
  defaultOpen = true,
  aside,
  children,
}: {
  title: string
  defaultOpen?: boolean
  aside?: ReactNode
  children: ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="border-b border-seam/70">
      <div className="flex items-center pr-2">
        <CollapsibleTrigger className="group flex h-7 flex-1 items-center gap-1 px-2 text-left font-heading text-[0.86rem] font-semibold outline-none hover:text-accent-foreground focus-visible:bg-accent">
          <ChevronRight className="size-3.5 text-muted-foreground transition-transform duration-150 group-data-[state=open]:rotate-90" />
          {title}
        </CollapsibleTrigger>
        {aside}
      </div>
      <CollapsibleContent className="overflow-hidden data-[state=closed]:animate-collapsible-up data-[state=open]:animate-collapsible-down">
        <div className="flex flex-col gap-1.5 px-2.5 pt-0.5 pb-2.5">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  )
}

/** A labelled control on one line, label left and control right. */
export function Row({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="grid grid-cols-[minmax(0,5fr)_minmax(0,6fr)] items-center gap-2">
      <span className="truncate text-right text-muted-foreground" title={hint}>
        {label}
      </span>
      <span className="flex min-w-0 items-center">{children}</span>
    </label>
  )
}

/** An on/off option on one line; the whole line is the target. */
export function SwitchRow({
  label,
  hint,
  checked,
  onChange,
  disabled,
}: {
  label: string
  hint?: string
  checked: boolean
  onChange: (on: boolean) => void
  disabled?: boolean
}) {
  return (
    <label
      title={hint}
      className={cn('flex min-h-6 items-center justify-between gap-3', disabled && 'text-muted-foreground/60')}
    >
      <span className="min-w-0 truncate">{label}</span>
      <Switch size="sm" checked={checked} onCheckedChange={onChange} disabled={disabled} />
    </label>
  )
}

/** A line of text with its label inside the field, like the number fields. */
export function TextField({
  label,
  hint,
  value,
  onChange,
  placeholder,
}: {
  label: string
  hint?: string
  value: string
  onChange: (value: string) => void
  placeholder?: string
}) {
  return (
    <label
      title={hint}
      className="flex h-6 w-full items-center gap-2 rounded-[5px] border border-input/70 bg-field px-2 text-[0.86rem] focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/30 hover:border-input"
    >
      <span className="shrink-0 text-muted-foreground">{label}</span>
      <input
        value={value}
        spellCheck={false}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => e.key === 'Escape' && e.currentTarget.blur()}
        className="min-w-0 flex-1 bg-transparent text-right outline-none placeholder:text-muted-foreground/55"
      />
    </label>
  )
}

/** A read-only fact: name on the left, value on the right. */
export function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,5fr)_minmax(0,6fr)] items-baseline gap-2">
      <dt className="truncate text-right text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </div>
  )
}

/**
 * A number you can drag: pull sideways to change it, click to type, arrow keys
 * to step. Hold Shift while dragging for fine steps.
 */
export function NumberField({
  label,
  value,
  onChange,
  min,
  max,
  step = 0.1,
  digits = 3,
  unit = '',
  readOnly = false,
  tint,
}: {
  label: string
  value: number
  onChange?: (value: number) => void
  min?: number
  max?: number
  step?: number
  digits?: number
  unit?: string
  readOnly?: boolean
  tint?: string
}) {
  const [text, setText] = useState<string | null>(null)
  const drag = useRef<{ x: number; start: number; moved: boolean } | null>(null)
  const clamp = (v: number) => Number(Math.min(max ?? Infinity, Math.max(min ?? -Infinity, v)).toFixed(digits))
  const fill = min !== undefined && max !== undefined ? (value - min) / (max - min) : null
  const frame =
    'relative flex h-6 w-full items-center overflow-hidden rounded-[5px] border border-input/70 bg-field text-[0.86rem]'

  if (text !== null) {
    const commit = () => {
      const parsed = Number(text.replace(',', '.'))
      if (text.trim() && Number.isFinite(parsed)) onChange?.(clamp(parsed))
      setText(null)
    }
    return (
      <input
        autoFocus
        aria-label={label}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onFocus={(e) => e.target.select()}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
          if (e.key === 'Escape') setText(null)
          e.stopPropagation()
        }}
        className={cn(frame, 'px-2 text-center outline-none ring-2 ring-ring/60')}
      />
    )
  }
  return (
    <div
      role="spinbutton"
      tabIndex={readOnly ? -1 : 0}
      aria-label={label}
      aria-valuenow={value}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-readonly={readOnly}
      className={cn(
        frame,
        'select-none px-2 outline-none',
        readOnly ? 'border-transparent bg-field/60' : 'cursor-ew-resize hover:border-input focus-visible:ring-2 focus-visible:ring-ring/60',
      )}
      onPointerDown={(e) => {
        if (readOnly || e.button !== 0) return
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { x: e.clientX, start: value, moved: false }
      }}
      onPointerMove={(e) => {
        const d = drag.current
        if (!d) return
        const dx = e.clientX - d.x
        if (Math.abs(dx) > 3) d.moved = true
        if (d.moved) onChange?.(clamp(d.start + Math.round(dx / 3) * step * (e.shiftKey ? 0.1 : 1)))
      }}
      onPointerUp={() => {
        const d = drag.current
        drag.current = null
        if (d && !d.moved) setText(num(value, digits))
      }}
      onKeyDown={(e) => {
        if (readOnly) return
        if (e.key === 'ArrowRight' || e.key === 'ArrowUp') onChange?.(clamp(value + step))
        else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') onChange?.(clamp(value - step))
        else if (e.key === 'Enter') setText(num(value, digits))
        else return
        e.preventDefault()
        e.stopPropagation()
      }}
    >
      {fill !== null && (
        <span
          aria-hidden
          className="absolute inset-y-0 left-0 bg-accent transition-[width] duration-75"
          style={{ width: `${Math.max(0, Math.min(1, fill)) * 100}%` }}
        />
      )}
      {tint && <span aria-hidden className="absolute inset-y-0 left-0 w-[3px]" style={{ background: tint }} />}
      <span className="relative truncate text-muted-foreground">{label}</span>
      <span className="relative ml-auto pl-2">
        {num(value, digits)}
        {unit}
      </span>
    </div>
  )
}

export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
  fit = false,
  className,
}: {
  value: T
  onChange: (value: T) => void
  options: { value: T; label: ReactNode; title?: string }[]
  label: string
  /** As wide as its labels need, for a toolbar; otherwise it fills its row in equal parts. */
  fit?: boolean
  className?: string
}) {
  return (
    <ToggleGroup
      type="single"
      size="sm"
      variant="outline"
      spacing={0}
      aria-label={label}
      value={value}
      onValueChange={(v) => v && onChange(v as T)}
      className={cn(fit ? 'w-auto shrink-0' : 'w-full', className)}
    >
      {options.map((o) => (
        <ToggleGroupItem
          key={o.value}
          value={o.value}
          title={o.title}
          className={cn(
            'h-6 text-[0.86rem] data-[state=on]:bg-primary data-[state=on]:text-primary-foreground data-[state=on]:hover:bg-primary',
            fit ? 'min-w-7 flex-none px-2.5!' : 'flex-1 px-2',
          )}
        >
          {o.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}
