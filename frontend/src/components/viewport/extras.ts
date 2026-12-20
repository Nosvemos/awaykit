// What a converted scene holds beyond meshes: lights, cameras, a sky box and
// textures that an animation moves. three.js loads the first two itself; the
// rest is written by awd2gltf in ways the loader does not read on its own.
import * as THREE from 'three'
import type { GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js'

/** An object the animation mixer moves, standing in for the textures it drives. */
export interface UvDriver {
  /** position: offset x, offset y, rotation; scale: scale x, scale y */
  object: THREE.Object3D
  textures: THREE.Texture[]
}

export interface SceneExtras {
  sky: THREE.CubeTexture | null
  drivers: UvDriver[]
  lights: THREE.Light[]
}

interface Channel {
  sampler: number
  target: { path: string; extensions?: { KHR_animation_pointer?: { pointer: string } } }
}

interface AnimationDef {
  name?: string
  channels: Channel[]
  samplers: { input: number; output: number }[]
}

const MAPS = [
  'map',
  'normalMap',
  'aoMap',
  'emissiveMap',
  'metalnessMap',
  'roughnessMap',
  'specularIntensityMap',
  'specularColorMap',
] as const
const POINTER = /^\/materials\/(\d+)\/.*\/KHR_texture_transform\/(offset|rotation|scale)$/

export function extrasOf(gltf: GLTF): SceneExtras {
  return gltf.userData.awd2gltf as SceneExtras
}

/** Read the parts of a loaded scene that three.js leaves alone. Call once, after loading. */
export async function prepareExtras(gltf: GLTF): Promise<void> {
  const extras: SceneExtras = { sky: null, drivers: [], lights: [] }
  gltf.userData.awd2gltf = extras
  const meshMaterials = new Map<number, Set<THREE.Material>>()
  gltf.scene.traverse((object) => {
    const light = object as THREE.Light
    if (light.isLight) {
      extras.lights.push(light)
      // Away3D's strength has no unit and does not weaken with distance until
      // the light's reach runs out. three.js divides a surface's colour by pi
      // and, left alone, weakens a point light by the square of the distance.
      light.intensity *= Math.PI
      if ((light as THREE.PointLight).isPointLight) (light as THREE.PointLight).decay = 0
      light.userData.strength = light.intensity
    }
    const mesh = object as THREE.Mesh
    if (!mesh.isMesh) return
    for (const material of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
      blend(material)
      const index = gltf.parser.associations.get(material)?.materials
      if (index === undefined) continue
      if (!meshMaterials.has(index)) meshMaterials.set(index, new Set())
      meshMaterials.get(index)!.add(material)
    }
  })

  const json = gltf.parser.json as {
    animations?: AnimationDef[]
    scenes?: { extras?: { awd2gltf_skybox?: { textures: number[] } } }[]
  }
  for (const [index, def] of (json.animations ?? []).entries()) {
    const moved = new Set<number>()
    const parts: Partial<Record<'offset' | 'rotation' | 'scale', number>> = {}
    for (const channel of def.channels) {
      const match = POINTER.exec(channel.target.extensions?.KHR_animation_pointer?.pointer ?? '')
      if (!match) continue
      moved.add(Number(match[1]))
      parts[match[2] as 'offset' | 'rotation' | 'scale'] = channel.sampler
    }
    if (parts.offset === undefined || parts.rotation === undefined || parts.scale === undefined) continue
    const read = (accessor: number) => gltf.parser.getDependency('accessor', accessor) as Promise<THREE.BufferAttribute>
    const [times, offsets, rotations, scales] = await Promise.all([
      read(def.samplers[parts.offset].input),
      read(def.samplers[parts.offset].output),
      read(def.samplers[parts.rotation].output),
      read(def.samplers[parts.scale].output),
    ])
    const object = new THREE.Object3D()
    object.name = `awd2gltf_uv_${index}`
    gltf.scene.add(object)
    const place: number[] = []
    const stretch: number[] = []
    for (let i = 0; i < times.count; i++) {
      place.push(offsets.getX(i), offsets.getY(i), rotations.getX(i))
      stretch.push(scales.getX(i), scales.getY(i), 1)
    }
    const at = Array.from(times.array as Float32Array)
    gltf.animations[index] = new THREE.AnimationClip(def.name ?? `animation ${index}`, -1, [
      new THREE.VectorKeyframeTrack(`${object.name}.position`, at, place),
      new THREE.VectorKeyframeTrack(`${object.name}.scale`, at, stretch),
    ])
    const textures = new Set<THREE.Texture>()
    for (const material of [...moved].flatMap((m) => [...(meshMaterials.get(m) ?? [])])) {
      for (const slot of MAPS) {
        const texture = (material as unknown as Record<string, THREE.Texture | null>)[slot]
        if (texture?.isTexture) textures.add(texture)
      }
    }
    extras.drivers.push({ object, textures: [...textures] })
  }

  const sky = json.scenes?.[0]?.extras?.awd2gltf_skybox?.textures
  if (sky?.length === 6) {
    const faces = (await Promise.all(sky.map((i) => gltf.parser.getDependency('texture', i)))) as THREE.Texture[]
    extras.sky = new THREE.CubeTexture(faces.map((face) => face.image))
    extras.sky.colorSpace = THREE.SRGBColorSpace
    extras.sky.needsUpdate = true
  }
}

/** Away3D's blend modes that a browser can draw. */
function blend(material: THREE.Material) {
  const mode = material.userData.awd2gltf_blend as string | undefined
  if (mode === 'add') material.blending = THREE.AdditiveBlending
  else if (mode === 'multiply') material.blending = THREE.MultiplyBlending
  else if (mode === 'screen') {
    material.blending = THREE.CustomBlending
    material.blendSrc = THREE.OneFactor
    material.blendDst = THREE.OneMinusSrcColorFactor
  } else return
  material.transparent = true
  material.depthWrite = false
  material.premultipliedAlpha = mode === 'multiply'
}

/** Put a driver's state on its textures, as KHR_texture_transform defines it. */
export function applyUv(driver: UvDriver) {
  const { x, y, z } = driver.object.position
  const { x: sx, y: sy } = driver.object.scale
  const cos = Math.cos(z)
  const sin = Math.sin(z)
  for (const texture of driver.textures) {
    texture.matrixAutoUpdate = false
    texture.matrix.set(sx * cos, sy * sin, x, -sx * sin, sy * cos, y, 0, 0, 1)
  }
}

export function disposeExtras(gltf: GLTF) {
  extrasOf(gltf)?.sky?.dispose()
}

const WIRE = {
  // a pyramid that opens the way the camera looks
  camera: [
    [0, 0, 0, -0.6, 0.4, -1.3], [0, 0, 0, 0.6, 0.4, -1.3], [0, 0, 0, 0.6, -0.4, -1.3], [0, 0, 0, -0.6, -0.4, -1.3],
    [-0.6, 0.4, -1.3, 0.6, 0.4, -1.3], [0.6, 0.4, -1.3, 0.6, -0.4, -1.3], [0.6, -0.4, -1.3, -0.6, -0.4, -1.3],
    [-0.6, -0.4, -1.3, -0.6, 0.4, -1.3], [-0.25, 0.5, -1.3, 0, 0.8, -1.3], [0, 0.8, -1.3, 0.25, 0.5, -1.3],
  ],
  // a small square with rays leaving it the way the light shines
  directional: [
    [-0.3, 0.3, 0, 0.3, 0.3, 0], [0.3, 0.3, 0, 0.3, -0.3, 0], [0.3, -0.3, 0, -0.3, -0.3, 0], [-0.3, -0.3, 0, -0.3, 0.3, 0],
    [0, 0, 0, 0, 0, -1.6], [-0.3, 0.3, 0, -0.3, 0.3, -1], [0.3, 0.3, 0, 0.3, 0.3, -1], [0.3, -0.3, 0, 0.3, -0.3, -1],
    [-0.3, -0.3, 0, -0.3, -0.3, -1],
  ],
  // rays to every side
  point: [
    [-0.7, 0, 0, 0.7, 0, 0], [0, -0.7, 0, 0, 0.7, 0], [0, 0, -0.7, 0, 0, 0.7],
    [-0.4, -0.4, -0.4, 0.4, 0.4, 0.4], [-0.4, 0.4, -0.4, 0.4, -0.4, 0.4],
    [0.4, -0.4, -0.4, -0.4, 0.4, 0.4], [0.4, 0.4, -0.4, -0.4, -0.4, 0.4],
  ],
}

/** Line drawings that show where the lights and cameras of a scene stand. */
export function sceneMarks(root: THREE.Object3D, unit: number): THREE.Group | null {
  const group = new THREE.Group()
  root.updateMatrixWorld(true)
  root.traverse((object) => {
    const light = object as THREE.Light
    const shape = (object as THREE.Camera).isCamera
      ? WIRE.camera
      : (light as THREE.DirectionalLight).isDirectionalLight
        ? WIRE.directional
        : light.isLight
          ? WIRE.point
          : null
    if (!shape) return
    const mark = new THREE.LineSegments(
      new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(shape.flat(), 3)),
      new THREE.LineBasicMaterial({
        color: light.isLight ? light.color.clone().lerp(new THREE.Color('#ffffff'), 0.25) : '#c9d2de',
        depthTest: false,
        transparent: true,
        opacity: 0.9,
      }),
    )
    // The scene's own scale must not shrink or stretch the drawing.
    object.matrixWorld.decompose(mark.position, mark.quaternion, mark.scale)
    mark.scale.setScalar(unit)
    mark.renderOrder = 8
    mark.raycast = () => {}
    mark.userData.of = object
    group.add(mark)
  })
  return group.children.length ? group : null
}

export function disposeMarks(group: THREE.Group | null) {
  for (const mark of (group?.children ?? []) as THREE.LineSegments[]) {
    mark.geometry.dispose()
    ;(mark.material as THREE.Material).dispose()
  }
}
