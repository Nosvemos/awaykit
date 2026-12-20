// The desktop application shows this page in a window of its own. There the
// page can ask the application for the few things a browser cannot do.
import { toast } from 'sonner'
import { baseName, dirName } from './format'

type Invoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>

const invoke = (window as { __TAURI__?: { core?: { invoke?: Invoke } } }).__TAURI__?.core?.invoke

/** What the desktop application offers, or null in a browser. */
export const desktop = invoke
  ? {
      /** The system's folder dialog. Null when it was closed without a choice. */
      pickFolder: (start: string | null) => invoke<string | null>('pick_folder', { start }),
      /** Open a web address in the system's browser. */
      openExternal: (url: string) => invoke<void>('open_external', { url }),
      /** A folder or file dropped on the window or opened with the application, once. */
      takeOpened: () => invoke<string | null>('take_opened'),
    }
  : null

/**
 * Take what the application wants shown: a folder or file dropped on its
 * window, or a file opened with it while it was already running.
 */
export function listenToDesktop(open: (path: string) => void) {
  if (!desktop) return
  const take = () =>
    void desktop
      .takeOpened()
      .then((path) => path && open(path))
      .catch(() => {})
  // The application says when a path is waiting; one may also have come while the page loaded.
  window.addEventListener('awd2gltf:open', take)
  take()
  // Where the application saves a download itself, it says how that went: a window
  // has no bar of downloads to show it.
  window.addEventListener('awd2gltf:download', (event) => {
    const { path, saved } = (event as CustomEvent<{ path?: string | null; saved?: boolean }>).detail ?? {}
    if (!saved) {
      toast.error(path ? `${baseName(path)} was not saved` : 'The file was not saved', {
        description: 'The download did not finish. Try it again.',
      })
    } else if (path) {
      toast.success(`${baseName(path)} was saved`, { description: `It is in ${dirName(path) || 'the Downloads folder'}.` })
    } else {
      toast.success('The file was saved', { description: 'It is in the Downloads folder.' })
    }
  })
  // A link to another site belongs in the system's browser, not in this window.
  document.addEventListener('click', (event) => {
    const link = event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href]') : null
    if (!link || link.origin === location.origin) return
    event.preventDefault()
    void desktop.openExternal(link.href)
  })
}
