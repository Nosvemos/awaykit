// Lists of choices that more than one component shows.

import type { Format, PictureFormat, TextureFormat } from '@/lib/api'
import type { Backdrop } from '@/lib/store'

export const FORMATS: { value: Format; label: string; title: string; note: string }[] = [
  { value: 'glb', label: 'GLB', title: 'One binary file', note: 'One file with the geometry, textures and animations inside.' },
  { value: 'gltf', label: 'glTF', title: 'JSON with separate files', note: 'A .gltf file with a .bin and the textures as PNG beside it.' },
  { value: 'obj', label: 'OBJ', title: 'Wavefront OBJ', note: 'An .obj with an .mtl and textures. Holds no animations.' },
]

/** What an ATF texture can be written as. */
export const PICTURE_FORMATS: { value: PictureFormat; label: string; title: string; note: string }[] = [
  { value: 'png', label: 'PNG', title: 'Lossless, opens everywhere', note: 'Decoded at full size, lossless, with transparency kept.' },
  { value: 'webp', label: 'WebP', title: 'Much smaller, with transparency', note: 'Much smaller than PNG, with transparency kept. Quality 100 is lossless.' },
  { value: 'jpeg', label: 'JPEG', title: 'Small, without transparency', note: 'Small, but JPEG has no transparency: the alpha of the texture is dropped.' },
  { value: 'tga', label: 'TGA', title: 'Uncompressed, for older tools', note: 'Uncompressed, with transparency kept, for tools that read nothing newer.' },
  { value: 'dds', label: 'DDS', title: 'The compressed texture as it is', note: 'Not decoded: the compressed blocks and every mip level go into a file a game engine loads as it is.' },
]

/** How the textures of a model can be stored. */
export const TEXTURE_FORMATS: { value: TextureFormat; label: string }[] = [
  { value: 'png', label: 'PNG, lossless' },
  { value: 'webp', label: 'WebP, much smaller' },
  { value: 'jpeg', label: 'JPEG, where opaque' },
]

/** The class that paints each backdrop of the 3D view and the texture viewer. */
export const BACKDROPS: Record<Backdrop, string> = {
  slate: 'viewport-slate',
  dark: 'bg-[#101216]',
  light: 'bg-[#e9edf2]',
  checker: 'checker',
}

/** The animated pictures a render can also write. */
export const ANIMATED_NAMES = { gif: 'GIF', apng: 'APNG', webp: 'WebP' } as const
