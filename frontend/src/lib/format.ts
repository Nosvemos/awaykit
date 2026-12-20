export function bytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function count(n: number): string {
  return n.toLocaleString('en-US')
}

/** "12 models, 40 textures and 3 particle effects are", leaving out what there is none of. */
export function contents(counts: { model: number; texture: number; effect: number }): string {
  const parts = [
    [counts.model, 'model'],
    [counts.texture, 'texture'],
    [counts.effect, 'particle effect'],
  ]
    .filter(([total]) => total)
    .map(([total, noun]) => `${count(total as number)} ${noun}${total === 1 ? '' : 's'}`)
  if (!parts.length) return 'No files are'
  const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]
  return `${list} ${parts.length === 1 && list.startsWith('1 ') ? 'is' : 'are'}`
}

/** A number with at most `digits` decimals and no trailing zeros. */
export function num(n: number, digits = 3): string {
  if (!Number.isFinite(n)) return '–'
  const text = n.toFixed(digits)
  return text.includes('.') ? text.replace(/\.?0+$/, '') || '0' : text
}

/** A folder path with the home folder written as "~", the way a terminal shows it. */
export function tidyPath(path: string, home?: string | null): string {
  const base = home?.replace(/[\\/]+$/, '')
  if (!base || base.length < 3) return path
  // Windows does not tell a capital from a small letter in a path.
  const same = path.includes('\\') ? path.toLowerCase().startsWith(base.toLowerCase()) : path.startsWith(base)
  if (!same) return path
  const rest = path.slice(base.length)
  return rest === '' || rest[0] === '/' || rest[0] === '\\' ? `~${rest}` : path
}

export function baseName(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1)
}

export function dirName(path: string): string {
  const cut = path.lastIndexOf('/')
  return cut < 0 ? '' : path.slice(0, cut)
}

export function stem(path: string): string {
  const name = baseName(path)
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(0, dot) : name
}

/** Which of the three lists a file belongs to. */
export function kindOf(path: string): 'model' | 'texture' | 'effect' {
  const suffix = extension(path)
  return suffix === 'awd' ? 'model' : suffix === 'awp' || suffix === 'zip' ? 'effect' : 'texture'
}

export function extension(path: string): string {
  const name = baseName(path)
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : ''
}
