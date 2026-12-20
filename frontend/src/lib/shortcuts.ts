// The keyboard shortcuts, listed once: the handler in App.tsx follows this list
// and the shortcuts dialog shows it.

export const SHORTCUTS: { group: string; items: { keys: string[]; label: string }[] }[] = [
  {
    group: 'General',
    items: [
      { keys: ['Ctrl', 'K'], label: 'Search files and commands' },
      { keys: ['Ctrl', 'O'], label: 'Open a folder' },
      { keys: ['/'], label: 'Search the file list' },
      { keys: ['↑', '↓'], label: 'Previous or next file' },
      { keys: ['Ctrl', 'Enter'], label: 'Convert the open file, or draw the open effect' },
      { keys: ['Ctrl', 'Shift', 'Enter'], label: 'Convert every listed file, or draw every listed effect' },
      { keys: ['Ctrl', ','], label: 'Settings' },
      { keys: ['?'], label: 'Keyboard shortcuts' },
    ],
  },
  {
    group: 'Viewport',
    items: [
      { keys: ['F'], label: 'Frame the model, or fit the texture' },
      { keys: ['1', '3', '7'], label: 'Front, right, top view' },
      { keys: ['Shift', '1 3 7'], label: 'Back, left, bottom view' },
      { keys: ['5'], label: 'Perspective or orthographic' },
      { keys: ['Z'], label: 'Next shading mode' },
      { keys: ['G'], label: 'Floor grid' },
      { keys: ['B'], label: 'Skeleton' },
      { keys: ['T'], label: 'Turntable' },
      { keys: ['H'], label: 'Hide the selected object' },
      { keys: ['Alt', 'H'], label: 'Show every object' },
      { keys: ['Esc'], label: 'Clear the selection' },
    ],
  },
  {
    group: 'Animation',
    items: [
      { keys: ['Space'], label: 'Play or pause' },
      { keys: ['Home'], label: 'Back to the start' },
      { keys: ['←', '→'], label: 'Step one frame, on the timeline' },
    ],
  },
  {
    group: 'Panels',
    items: [
      { keys: ['['], label: 'File list' },
      { keys: [']'], label: 'Outliner and properties' },
    ],
  },
]
