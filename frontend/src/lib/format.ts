export function bytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function count(n: number): string {
  return n.toLocaleString('en-US')
}

/** A number with at most `digits` decimals and no trailing zeros. */
export function num(n: number, digits = 3): string {
  if (!Number.isFinite(n)) return '–'
  const text = n.toFixed(digits)
  return text.includes('.') ? text.replace(/\.?0+$/, '') || '0' : text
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
