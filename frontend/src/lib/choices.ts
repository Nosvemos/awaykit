// Lists of choices that more than one component shows.

import type { Format } from '@/lib/api'
import type { Backdrop } from '@/lib/store'

export const FORMATS: { value: Format; label: string; title: string; note: string }[] = [
  { value: 'glb', label: 'GLB', title: 'One binary file', note: 'One file with the geometry, textures and animations inside.' },
  { value: 'gltf', label: 'glTF', title: 'JSON with separate files', note: 'A .gltf file with a .bin and the textures as PNG beside it.' },
  { value: 'obj', label: 'OBJ', title: 'Wavefront OBJ', note: 'An .obj with an .mtl and textures. Holds no animations.' },
]

/** The class that paints each backdrop of the 3D view and the texture viewer. */
export const BACKDROPS: Record<Backdrop, string> = {
  slate: 'viewport-slate',
  dark: 'bg-[#101216]',
  light: 'bg-[#e9edf2]',
  checker: 'checker',
}
