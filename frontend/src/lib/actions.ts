// Things the menus, the command palette and the keyboard all do.
import { useApp, useSettings, type Shading } from './store'

export const SHADINGS: Shading[] = ['textured', 'solid', 'wireframe', 'normals']
export const REPOSITORY = 'https://github.com/Nosvemos/awd2gltf'

export const actions = {
  convert: () => void useApp.getState().convert(),
  batch: () => useApp.getState().open('batch'),
  refresh: () => void useApp.getState().loadFiles(),
  showRender: () => useApp.getState().showRender(),
  openInBlender: () => void useApp.getState().openInBlender(),
  openFolder: () => {
    const app = useApp.getState()
    if (app.server?.switchable) app.open('folder')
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
    if (state.clips.length) state.patch({ playing: !state.playing })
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
