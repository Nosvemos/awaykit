import { useEffect, useSyncExternalStore } from 'react'
import { useSettings } from './store'

const media = window.matchMedia('(prefers-color-scheme: dark)')
const subscribe = (notify: () => void) => {
  media.addEventListener('change', notify)
  return () => media.removeEventListener('change', notify)
}

/** The theme in use: the chosen one, or the system's when set to follow it. */
export function useTheme(): 'dark' | 'light' {
  const theme = useSettings((s) => s.theme)
  const systemDark = useSyncExternalStore(subscribe, () => media.matches)
  return theme === 'system' ? (systemDark ? 'dark' : 'light') : theme
}

/** Keep the class on <html> in step with the theme. */
export function useThemeClass() {
  const theme = useTheme()
  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark')
    document.documentElement.style.colorScheme = theme
  }, [theme])
}

/** Whether the 3D view's backdrop is a light one, so what sits on it must be dark. */
export function useLightBackdrop(): boolean {
  const theme = useTheme()
  const backdrop = useSettings((s) => s.view.backdrop)
  return backdrop === 'light' || (backdrop === 'slate' && theme === 'light')
}
