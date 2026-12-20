// Says whether the page that is committed, in src/awd2gltf/web, is what
// `npm run build` just wrote there. Run it after a build: it fails, naming the
// files, when a change to the sources was committed without the page it makes.
//
// The stylesheet is compared with some give. The same sources come out with a
// last digit of difference in a colour from one system to another, because the
// colours are converted with the system's own arithmetic. Every other file must
// be the same byte for byte.
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const PAGE = 'src/awd2gltf/web'
/** How far a number of the stylesheet with a decimal point may be from the committed one. */
const GIVE = 1e-5

const root = join(dirname(fileURLToPath(import.meta.url)), '..')
const git = (...args) => execFileSync('git', args, { cwd: root, encoding: 'utf8', maxBuffer: 1 << 28 })
const lines = (text) => text.split('\0').filter(Boolean)

/** A text as the pieces between its numbers, and the numbers. */
function pieces(text) {
  const number = /\d+\.\d*|\.\d+|\d+/g
  const between = []
  const numbers = []
  let from = 0
  for (const found of text.matchAll(number)) {
    between.push(text.slice(from, found.index))
    numbers.push(found[0])
    from = found.index + found[0].length
  }
  between.push(text.slice(from))
  return { between, numbers }
}

/** Whether two stylesheets differ in nothing but the last digits of their numbers. */
function sameStyles(built, committed) {
  if (built === committed) return true
  const a = pieces(built)
  const b = pieces(committed)
  if (a.numbers.length !== b.numbers.length) return false
  if (a.between.some((text, at) => text !== b.between[at])) return false
  return a.numbers.every((number, at) => {
    const other = b.numbers[at]
    if (number === other) return true
    // A whole number is a size, a count or a part of a name: it is never rounded.
    if (!number.includes('.') || !other.includes('.')) return false
    return Math.abs(Number(number) - Number(other)) <= GIVE
  })
}

function main() {
  // What differs from the commit that is being made or checked, and what it does not hold at all.
  const changed = lines(git('diff', '--name-only', '--no-renames', '-z', '--', PAGE))
  const added = lines(git('ls-files', '--others', '--exclude-standard', '-z', '--', PAGE))
  const stale = [
    ...changed.filter((path) => {
      if (!path.endsWith('.css')) return true
      let built
      try {
        built = readFileSync(join(root, path), 'utf8')
      } catch {
        return true // the build no longer writes it
      }
      return !sameStyles(built, git('show', `:${path}`))
    }),
    ...added,
  ]
  if (!stale.length) {
    console.log(`The committed page in ${PAGE} is the one this build makes.`)
    return
  }
  console.error(`The committed page in ${PAGE} is not the one this build makes. These files differ:`)
  for (const path of stale) console.error(`  ${path}`)
  console.error('Run `npm run build` in frontend/ and commit what it writes there.')
  process.exitCode = 1
}

main()
