// Things the menus, the command palette and the keyboard all do.
import { desktop } from './desktop'
import { kindOf } from './format'
import { useApp, useSettings, type Shading } from './store'

export const SHADINGS: Shading[] = ['textured', 'solid', 'wireframe', 'normals']
export const REPOSITORY = 'https://github.com/Nosvemos/awd2gltf'

export const actions = {
  convert: () => void useApp.getState().convert(),
  batch: () => {
    // Effects are drawn one at a time: there is no batch of them.
    if (useApp.getState().kind !== 'effect') useApp.getState().open('batch')
  },
  refresh: () => void useApp.getState().loadFiles(),
  showRender: () => useApp.getState().showRender(),
  openInBlender: () => void useApp.getState().openInBlender(),
  openFolder: () => {
    const app = useApp.getState()
    if (!app.server?.switchable) return
    if (!desktop) return app.open('folder')
    // The application has the system's own dialog; the page's stays as a fallback.
    desktop
      .pickFolder(app.server.root)
      .then((path) => (path ? app.openFolder(path) : false))
      .catch(() => app.open('folder'))
  },
  focusSearch: () => {
    const settings = useSettings.getState()
    if (!settings.panels.files) settings.togglePanel('files')
    requestAnimationFrame(() => document.getElementById('file-search')?.focus())
  },
  nextShading: () => {
    const { view, setView } = useSettings.getState()
    setView({ shading: SHADINGS[(SHADINGS.indexOf(view.shading) + 1) % SHADINGS.length] })
  },
  toggleView: (key: 'grid' | 'axes' | 'gizmo' | 'stats' | 'bounds' | 'bones' | 'backfaces' | 'ortho' | 'turntable') => {
    const { view, setView } = useSettings.getState()
    setView({ [key]: !view[key] })
  },
  hideSelected: () => {
    const { selectedNode, toggleHidden } = useApp.getState()
    if (selectedNode) toggleHidden(selectedNode)
  },
  showAll: () => useApp.getState().patch({ hidden: {} }),
  togglePlay: () => {
    const state = useApp.getState()
    const effect = state.selected !== null && kindOf(state.selected) === 'effect'
    if (state.clips.length || effect) state.patch({ playing: !state.playing })
  },
  rewind: () => {
    const state = useApp.getState()
    state.patch({ playing: false })
    state.viewer?.seek(0)
  },
  cycleTheme: () => {
    // From what is showing, so it also works while following the system.
    const dark = document.documentElement.classList.contains('dark')
    useSettings.getState().set({ theme: dark ? 'light' : 'dark' })
  },
}
