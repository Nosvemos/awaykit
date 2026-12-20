import { useLightBackdrop } from '@/lib/theme'
import { GizmoHelper, GizmoViewport, Grid, Line, OrbitControls } from '@react-three/drei'
import { useFrame, useThree } from '@react-three/fiber'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from 'react'
import * as THREE from 'three'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import type { GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js'
import {
  useApp,
  useSettings,
  type SceneNode,
  type Shading,
  type ViewDirection,
} from '@/lib/store'
import { stem } from '@/lib/format'
import { applyUv, disposeMarks, extrasOf, sceneMarks } from './extras'

const AXIS = { x: '#e5484d', y: '#5bb450', z: '#3e8ee8' }
const MARK = '#f2c230'
const DIRECTIONS: Record<ViewDirection, [number, number, number]> = {
  front: [0, 0, 1],
  back: [0, 0, -1],
  right: [1, 0, 0],
  left: [-1, 0, 0],
  top: [0, 1, 0.0001],
  bottom: [0, -1, 0.0001],
}
const DEG = 180 / Math.PI

type Controls = {
  target: THREE.Vector3
  object: THREE.Camera
  update: () => void
}

/** The loaded objects by outliner id, for moves that start outside the model. */
let sceneObjects = new Map<string, THREE.Object3D>()

interface Shot {
  fromDir: THREE.Vector3
  turn: THREE.Quaternion
  fromDistance: number
  toDistance: number
  fromTarget: THREE.Vector3
  toTarget: THREE.Vector3
  fromZoom: number
  toZoom: number
  t: number
}

/** The glTF nodes of a loaded scene, flattened in tree order for the outliner. */
function collectNodes(gltf: GLTF): { nodes: SceneNode[]; objects: Map<string, THREE.Object3D> } {
  const nodes: SceneNode[] = []
  const objects = new Map<string, THREE.Object3D>()
  const isNode = (o: THREE.Object3D) => gltf.parser.associations.get(o)?.nodes !== undefined
  const walk = (object: THREE.Object3D, depth: number, parent: string | null) => {
    const node = isNode(object)
    // The glTF node index: the same for every build of the same file.
    const id = String(gltf.parser.associations.get(object)?.nodes ?? '')
    if (node) {
      // A node with several primitives loads as a group of meshes.
      const meshes = (
        (object as THREE.Mesh).isMesh ? [object] : object.children.filter((c) => !isNode(c))
      ).filter((o): o is THREE.Mesh => (o as THREE.Mesh).isMesh)
      let vertices = 0
      let triangles = 0
      const materials = new Set<string>()
      for (const mesh of meshes) {
        const position = mesh.geometry.getAttribute('position')
        vertices += position?.count ?? 0
        triangles += (mesh.geometry.index?.count ?? position?.count ?? 0) / 3
        for (const m of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
          if (m?.name) materials.add(m.name)
        }
      }
      objects.set(id, object)
      nodes.push({
        id,
        name: (object.userData.name as string | undefined) ?? object.name,
        kind: meshes.length
          ? 'mesh'
          : (object as THREE.Bone).isBone
            ? 'bone'
            : (object as THREE.Light).isLight
              ? 'light'
              : (object as THREE.Camera).isCamera
                ? 'camera'
                : object.userData.marker
                  ? 'marker'
                  : 'group',
        facts: factsOf(object),
        depth,
        parent,
        vertices,
        triangles,
        materials: [...materials],
        position: object.position.toArray(),
        rotation: [object.rotation.x * DEG, object.rotation.y * DEG, object.rotation.z * DEG],
        scale: object.scale.toArray(),
      })
    }
    for (const child of object.children) {
      walk(child, node ? depth + 1 : depth, node ? id : parent)
    }
  }
  walk(gltf.scene, 0, null)
  return { nodes, objects }
}

/** What the side panel says about a light or a camera. */
function factsOf(object: THREE.Object3D): [string, string][] | undefined {
  const light = object as THREE.PointLight
  if (light.isLight) {
    const away = (object.userData.awd2gltf_light ?? {}) as { radius?: number; fallOff?: number; castsShadows?: boolean }
    const facts: [string, string][] = [
      ['Light', light.isPointLight ? 'Point' : 'Directional'],
      ['Colour', `#${light.color.getHexString()}`],
      ['Strength', String(Number((light.intensity / Math.PI).toFixed(3)))],
    ]
    if (away.radius !== undefined) facts.push(['Full up to', String(Number(away.radius.toFixed(3)))])
    if (away.fallOff !== undefined) facts.push(['Gone at', String(Number(away.fallOff.toFixed(3)))])
    if (away.castsShadows) facts.push(['Shadows', 'Casts shadows'])
    return facts
  }
  const camera = object as THREE.PerspectiveCamera & THREE.OrthographicCamera
  if (camera.isPerspectiveCamera) {
    return [
      ['Lens', 'Perspective'],
      ['Field of view', `${Number(camera.fov.toFixed(2))}°`],
      ['Near and far', `${Number(camera.near.toFixed(3))} to ${Number(camera.far.toFixed(3))}`],
    ]
  }
  if (camera.isOrthographicCamera) {
    return [
      ['Lens', 'Orthographic'],
      ['View', `${Number((camera.right - camera.left).toFixed(3))} × ${Number((camera.top - camera.bottom).toFixed(3))}`],
      ['Near and far', `${Number(camera.near.toFixed(3))} to ${Number(camera.far.toFixed(3))}`],
    ]
  }
  return undefined
}

function overrideMaterial(shading: Shading): THREE.Material | null {
  if (shading === 'solid') {
    return new THREE.MeshStandardMaterial({ color: '#b9bec7', roughness: 0.62, metalness: 0 })
  }
  if (shading === 'wireframe') {
    return new THREE.MeshBasicMaterial({ color: '#dfe5ee', wireframe: true })
  }
  if (shading === 'normals') return new THREE.MeshNormalMaterial()
  return null
}

function Model({ gltf, box }: { gltf: GLTF; box: THREE.Box3 }) {
  const invalidate = useThree((s) => s.invalidate)
  const shading = useSettings((s) => s.view.shading)
  const backfaces = useSettings((s) => s.view.backfaces)
  const showBounds = useSettings((s) => s.view.bounds)
  const showBones = useSettings((s) => s.view.bones)
  const showMarks = useSettings((s) => s.view.marks)
  const sceneLights = useSettings((s) => s.view.sceneLights)
  const hidden = useApp((s) => s.hidden)
  const selectedNode = useApp((s) => s.selectedNode)
  const clip = useApp((s) => s.clip)
  const playing = useApp((s) => s.playing)
  const loop = useApp((s) => s.loop)

  const { nodes, objects } = useMemo(() => collectNodes(gltf), [gltf])
  const extras = extrasOf(gltf)
  const ids = useMemo(() => new Map([...objects].map(([id, object]) => [object, id])), [objects])
  const mixer = useMemo(() => new THREE.AnimationMixer(gltf.scene), [gltf])
  const originals = useMemo(() => {
    const map = new Map<THREE.Mesh, { material: THREE.Material | THREE.Material[]; sides: THREE.Side[] }>()
    gltf.scene.traverse((o) => {
      const mesh = o as THREE.Mesh
      if (!mesh.isMesh) return
      const list = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
      map.set(mesh, { material: mesh.material, sides: list.map((m) => m.side) })
    })
    return map
  }, [gltf])
  const selection = useMemo(() => new THREE.BoxHelper(new THREE.Object3D(), MARK), [])
  const boundsHelper = useMemo(() => new THREE.Box3Helper(box, new THREE.Color('#8fa0b5')), [box])
  // Helpers are sized to the model: a twentieth of its diagonal reads at any scale.
  const unit = box.isEmpty() ? 1 : box.getSize(new THREE.Vector3()).length() / 20
  const skeleton = useMemo(() => {
    const helper = new JointsHelper(gltf.scene)
    return helper.count ? helper : null
  }, [gltf])
  // A bone or a marker has no shape of its own: a small set of axes stands for it.
  const pin = useMemo(() => {
    const helper = new THREE.AxesHelper(unit * 1.6)
    helper.matrixAutoUpdate = false
    helper.renderOrder = 10
    const material = helper.material as THREE.LineBasicMaterial
    material.depthTest = false
    material.transparent = true
    return helper
  }, [unit])
  const pinned = useRef<THREE.Object3D | null>(null)
  /** Bring the helpers that sit on moving objects up to date with the pose. */
  const follow = useCallback(() => {
    if (pinned.current) placePin(pin, pinned.current)
    skeleton?.refresh()
    extras.drivers.forEach(applyUv)
  }, [pin, skeleton, extras])
  const marks = useMemo(() => sceneMarks(gltf.scene, unit * 1.4), [gltf, unit])
  const markers = useMemo(() => {
    const group = new THREE.Group()
    gltf.scene.updateMatrixWorld(true)
    gltf.scene.traverse((o) => {
      if (!o.userData.marker) return
      const helper = new THREE.AxesHelper(unit)
      helper.matrixAutoUpdate = false
      helper.matrix.copy(o.matrixWorld)
      // The model's own scale must not shrink or stretch the helper.
      helper.matrix.decompose(helper.position, helper.quaternion, helper.scale)
      helper.matrix.compose(helper.position, helper.quaternion, new THREE.Vector3(1, 1, 1))
      group.add(helper)
    })
    return group.children.length ? group : null
  }, [gltf, unit])
  useEffect(
    () => () => {
      skeleton?.dispose()
      pin.dispose()
      markers?.children.forEach((helper) => (helper as THREE.AxesHelper).dispose())
      disposeMarks(marks)
    },
    [skeleton, pin, markers, marks],
  )
  const active = useRef<THREE.AnimationAction[]>([])

  // Tell the panels what is in the scene.
  useEffect(() => {
    const names = [...new Set(gltf.animations.map((a) => a.name))]
    const clips = names.map((name) => ({
      name,
      duration: Math.max(...gltf.animations.filter((a) => a.name === name).map((a) => a.duration)),
    }))
    const size = box.isEmpty() ? null : box.getSize(new THREE.Vector3()).toArray()
    // A rebuilt model keeps the clip that was showing.
    const shown = useApp.getState().clip
    const clip = clips.some((c) => c.name === shown) ? shown : (clips[0]?.name ?? null)
    useApp.getState().patch({ nodes, clips, clip, size, model: 'ready', sky: Boolean(extras.sky) })
    sceneObjects = objects
    return () => {
      mixer.stopAllAction()
    }
  }, [gltf, nodes, objects, extras, box, mixer])

  // The file's own lights, or the viewer's.
  useEffect(() => {
    for (const light of extras.lights) light.intensity = sceneLights ? (light.userData.strength as number) : 0
    invalidate()
  }, [extras, sceneLights, invalidate])

  // Shading mode and back faces.
  useEffect(() => {
    const override = overrideMaterial(shading)
    if (override) override.side = backfaces ? THREE.DoubleSide : THREE.FrontSide
    for (const [mesh, original] of originals) {
      const list = Array.isArray(original.material) ? original.material : [original.material]
      list.forEach((m, i) => {
        m.side = backfaces ? THREE.DoubleSide : original.sides[i]
      })
      mesh.material = override ?? original.material
    }
    invalidate()
    return () => override?.dispose()
  }, [shading, backfaces, originals, invalidate])

  useEffect(() => {
    for (const [id, object] of objects) object.visible = !hidden[id]
    for (const mark of marks?.children ?? []) mark.visible = isShown(mark.userData.of as THREE.Object3D)
    invalidate()
  }, [hidden, objects, marks, invalidate])

  useEffect(() => {
    const object = selectedNode ? objects.get(selectedNode) : undefined
    const shapeless = Boolean(object) && new THREE.Box3().setFromObject(object!).isEmpty()
    selection.visible = Boolean(object) && !shapeless
    if (object && !shapeless) selection.setFromObject(object)
    pinned.current = shapeless ? object! : null
    pin.visible = shapeless
    if (shapeless) placePin(pin, object!)
    invalidate()
  }, [selectedNode, objects, selection, pin, invalidate])

  // The chosen clip: every glTF animation with that name plays together.
  useEffect(() => {
    mixer.stopAllAction()
    active.current = gltf.animations
      .filter((a) => a.name === clip)
      .map((a) => mixer.clipAction(a).reset().play())
    mixer.update(0)
    follow()
    useApp.getState().patch({ time: 0 })
    invalidate()
  }, [clip, gltf, mixer, follow, invalidate])

  useEffect(() => {
    for (const action of active.current) {
      action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity)
      action.clampWhenFinished = true
    }
    const finished = () => useApp.getState().patch({ playing: false })
    mixer.addEventListener('finished', finished)
    return () => mixer.removeEventListener('finished', finished)
  }, [loop, clip, mixer])

  useEffect(() => {
    // Seeking is driven from the timeline through the viewer API.
    const seek = (time: number) => {
      for (const action of active.current) {
        action.paused = false
        action.enabled = true
        action.time = time
      }
      mixer.update(0)
      follow()
      useApp.getState().patch({ time })
      invalidate()
    }
    seekers.add(seek)
    return () => void seekers.delete(seek)
  }, [mixer, follow, invalidate])

  useFrame((_, delta) => {
    if (!playing || !active.current.length) return
    const state = useApp.getState()
    if (active.current[0].paused && !loop) {
      // Play again after a clip that ran once has ended.
      for (const action of active.current) action.reset().play()
    }
    mixer.update(delta * state.speed)
    state.patch({ time: active.current[0].time })
    if (selection.visible) selection.update()
    follow()
  })

  return (
    <>
      <primitive
        object={gltf.scene}
        onClick={(event: { stopPropagation: () => void; object: THREE.Object3D }) => {
          event.stopPropagation()
          let object: THREE.Object3D | null = event.object
          while (object && !ids.has(object)) object = object.parent
          useApp.getState().patch({ selectedNode: (object && ids.get(object)) ?? null })
        }}
      />
      <group name="helpers">
        <primitive object={selection} />
        <primitive object={pin} />
        {showBounds && !box.isEmpty() && <primitive object={boundsHelper} />}
        {showBones && skeleton && <primitive object={skeleton} />}
        {markers && <primitive object={markers} />}
        {showMarks && marks && <primitive object={marks} />}
      </group>
    </>
  )
}

/**
 * The joints of a rigged model: a dot on each, and a line from a joint to the
 * joint it hangs from. Files often keep every joint at the top level, so the
 * dots are what always shows.
 */
class JointsHelper extends THREE.Group {
  private bones: THREE.Object3D[] = []
  private links: number[] = []
  private dots: THREE.BufferAttribute
  private lines: THREE.BufferAttribute

  constructor(root: THREE.Object3D) {
    super()
    root.traverse((o) => void ((o as THREE.Bone).isBone && this.bones.push(o)))
    this.bones.forEach((bone, i) => {
      const parent = bone.parent ? this.bones.indexOf(bone.parent) : -1
      if (parent >= 0) this.links.push(parent, i)
    })
    this.dots = new THREE.BufferAttribute(new Float32Array(this.bones.length * 3), 3)
    this.lines = new THREE.BufferAttribute(new Float32Array(this.links.length * 3), 3)
    const overlay = { depthTest: false, depthWrite: false, transparent: true }
    const segments = new THREE.LineSegments(
      new THREE.BufferGeometry().setAttribute('position', this.lines),
      new THREE.LineBasicMaterial({ color: '#ffd76a', ...overlay }),
    )
    const points = new THREE.Points(
      new THREE.BufferGeometry().setAttribute('position', this.dots),
      new THREE.PointsMaterial({ map: dotTexture(), size: 9, sizeAttenuation: false, alphaTest: 0.1, ...overlay }),
    )
    for (const part of [segments, points]) {
      part.frustumCulled = false
      part.renderOrder = 9
      part.raycast = () => {}
      this.add(part)
    }
    this.refresh()
  }

  get count() {
    return this.bones.length
  }

  refresh() {
    const at = new THREE.Vector3()
    this.bones.forEach((bone, i) => {
      bone.updateWorldMatrix(true, false)
      at.setFromMatrixPosition(bone.matrixWorld).toArray(this.dots.array, i * 3)
    })
    this.links.forEach((bone, i) => {
      this.lines.array.set(this.dots.array.subarray(bone * 3, bone * 3 + 3), i * 3)
    })
    this.dots.needsUpdate = true
    this.lines.needsUpdate = true
  }

  dispose() {
    for (const part of this.children as (THREE.Points | THREE.LineSegments)[]) {
      part.geometry.dispose()
      const material = part.material as THREE.PointsMaterial
      material.map?.dispose()
      material.dispose()
    }
  }
}

/** A round dot with a dark rim, so a joint reads on light and dark surfaces. */
function dotTexture(): THREE.Texture {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 32
  const pen = canvas.getContext('2d')!
  pen.beginPath()
  pen.arc(16, 16, 11, 0, Math.PI * 2)
  pen.fillStyle = '#ffb02e'
  pen.fill()
  pen.lineWidth = 4
  pen.strokeStyle = '#1b1d22'
  pen.stroke()
  const texture = new THREE.CanvasTexture(canvas)
  texture.colorSpace = THREE.SRGBColorSpace
  return texture
}

function isShown(object: THREE.Object3D | null): boolean {
  for (; object; object = object.parent) if (!object.visible) return false
  return true
}

/** Put the axes that stand for a shapeless object where the object is now. */
function placePin(pin: THREE.AxesHelper, object: THREE.Object3D) {
  object.updateWorldMatrix(true, false)
  object.matrixWorld.decompose(pin.position, pin.quaternion, pin.scale)
  pin.matrix.compose(pin.position, pin.quaternion, pin.scale.set(1, 1, 1))
  pin.matrixWorld.copy(pin.matrix)
}

const seekers = new Set<(time: number) => void>()

function Lighting({ lit }: { lit: boolean }) {
  const gl = useThree((s) => s.gl)
  const scene = useThree((s) => s.scene)
  const invalidate = useThree((s) => s.invalidate)
  const light = useSettings((s) => s.view.light)
  const angle = useSettings((s) => s.view.lightAngle)
  // A scene that brings its own lights is lit by them; the room only fills the shadows.
  const own = useSettings((s) => s.view.sceneLights) && lit

  useEffect(() => {
    const pmrem = new THREE.PMREMGenerator(gl)
    const room = new RoomEnvironment()
    const texture = pmrem.fromScene(room, 0.04).texture
    scene.environment = texture
    invalidate()
    return () => {
      scene.environment = null
      texture.dispose()
      pmrem.dispose()
    }
  }, [gl, scene, invalidate])

  useEffect(() => {
    scene.environmentIntensity = light * (own ? 0.25 : 0.9)
    scene.environmentRotation.set(0, angle / DEG, 0)
    invalidate()
  }, [scene, light, angle, own, invalidate])

  const a = angle / DEG
  return own ? null : <directionalLight position={[Math.sin(a) * 4, 5, Math.cos(a) * 4]} intensity={light * 1.4} />
}

/** The scene's sky box, behind everything. */
function Sky({ texture }: { texture: THREE.CubeTexture | null }) {
  const scene = useThree((s) => s.scene)
  const invalidate = useThree((s) => s.invalidate)
  const show = useSettings((s) => s.view.sky)
  useEffect(() => {
    scene.background = show ? texture : null
    invalidate()
    return () => {
      scene.background = null
    }
  }, [scene, texture, show, invalidate])
  return null
}

/** Camera placement: framing, the six axis views, and the eased moves between them. */
function Rig({ box, path }: { box: THREE.Box3 | null; path: string }) {
  const camera = useThree((s) => s.camera)
  const gl = useThree((s) => s.gl)
  const scene = useThree((s) => s.scene)
  const size = useThree((s) => s.size)
  const set = useThree((s) => s.set)
  const invalidate = useThree((s) => s.invalidate)
  const controls = useThree((s) => s.controls) as unknown as Controls | null
  const fov = useSettings((s) => s.view.fov)
  const ortho = useSettings((s) => s.view.ortho)
  const turntable = useSettings((s) => s.view.turntable)
  const turntableSpeed = useSettings((s) => s.view.turntableSpeed)
  const shot = useRef<Shot | null>(null)
  const keptTarget = useRef<THREE.Vector3 | null>(null)
  /** A place to stand that is waiting for the right kind of camera. */
  const stand = useRef<{ ortho: boolean; position: THREE.Vector3; target: THREE.Vector3; height: number } | null>(null)
  const radius = useMemo(
    () => (box && !box.isEmpty() ? Math.max(box.getSize(new THREE.Vector3()).length() / 2, 1e-4) : 1),
    [box],
  )
  const cameras = useMemo(
    () => ({
      perspective: new THREE.PerspectiveCamera(40, 1, 0.01, 1000),
      orthographic: new THREE.OrthographicCamera(-1, 1, 1, -1, -1000, 1000),
    }),
    [],
  )

  // Both cameras follow the size of the view; the canvas only looks after
  // the camera it made itself.
  useLayoutEffect(() => {
    cameras.perspective.aspect = size.width / Math.max(size.height, 1)
    cameras.perspective.updateProjectionMatrix()
    const flat = cameras.orthographic
    flat.left = -size.width / 2
    flat.right = size.width / 2
    flat.top = size.height / 2
    flat.bottom = -size.height / 2
    flat.updateProjectionMatrix()
    invalidate()
  }, [size, cameras, invalidate])

  const fitDistance = (radius / Math.sin((fov / DEG) / 2)) * 1.08
  const fitZoom = Math.min(size.width, size.height) / (2 * radius * 1.12)

  // Swap between perspective and orthographic, keeping the view.
  useLayoutEffect(() => {
    const next = ortho ? cameras.orthographic : cameras.perspective
    const previous = camera
    if (previous === next) return
    next.position.copy(previous.position)
    next.quaternion.copy(previous.quaternion)
    const distance = controls ? previous.position.distanceTo(controls.target) : radius * 3
    const half = Math.tan((fov / DEG) / 2)
    if (ortho) {
      next.zoom = size.height / (2 * distance * half)
    } else if ((previous as THREE.OrthographicCamera).isOrthographicCamera && controls) {
      const wanted = size.height / (2 * previous.zoom * half)
      const direction = previous.position.clone().sub(controls.target).normalize()
      next.position.copy(controls.target).addScaledVector(direction, wanted)
    }
    next.updateProjectionMatrix()
    // A move still under way ends where the new projection needs it to.
    if (shot.current) {
      shot.current.fromZoom = next.zoom
      shot.current.toZoom = ortho ? fitZoom : 1
      shot.current.toDistance = ortho ? radius * 4 : fitDistance
    }
    keptTarget.current = controls?.target.clone() ?? null
    set({ camera: next })
    // Runs only when the projection is switched.
  }, [ortho]) // eslint-disable-line

  // New controls are made for a new camera: give them the old target back.
  useEffect(() => {
    if (!controls || !keptTarget.current) return
    controls.target.copy(keptTarget.current)
    keptTarget.current = null
    controls.update()
    invalidate()
  }, [controls, invalidate])

  useEffect(() => {
    const perspective = cameras.perspective
    perspective.fov = fov
    perspective.near = radius / 200
    perspective.far = radius * 400
    perspective.updateProjectionMatrix()
    cameras.orthographic.near = -radius * 400
    cameras.orthographic.far = radius * 400
    cameras.orthographic.updateProjectionMatrix()
    invalidate()
  }, [fov, radius, cameras, invalidate])

  const move = useMemo(
    () => (direction: THREE.Vector3 | null, immediate: boolean) => {
      if (!controls) return
      const target = box && !box.isEmpty() ? box.getCenter(new THREE.Vector3()) : new THREE.Vector3()
      const cam = ortho ? cameras.orthographic : cameras.perspective
      const current = cam.position.clone().sub(controls.target)
      const fromDistance = Math.max(current.length(), 1e-6)
      const fromDir = current.clone().divideScalar(fromDistance)
      const toDir = (direction ?? fromDir).clone().normalize()
      const toDistance = ortho ? radius * 4 : fitDistance
      shot.current = {
        fromDir,
        turn: new THREE.Quaternion().setFromUnitVectors(fromDir, toDir),
        fromDistance,
        toDistance,
        fromTarget: controls.target.clone(),
        toTarget: target,
        fromZoom: cam.zoom,
        toZoom: ortho ? fitZoom : 1,
        t: immediate ? 1 : 0,
      }
      invalidate()
    },
    [box, controls, cameras, ortho, radius, fitDistance, fitZoom, invalidate],
  )

  // Frame a newly loaded model from the front right, a little above.
  // The same model rebuilt with other options keeps the view and only refits.
  const framed = useRef<{ box: THREE.Box3; path: string } | null>(null)
  useEffect(() => {
    if (!controls || !box || framed.current?.box === box) return
    const rebuilt = framed.current?.path === path
    framed.current = { box, path }
    if (rebuilt) move(null, false)
    else move(new THREE.Vector3(0.75, 0.45, 1), true)
  }, [box, path, controls, move])

  useEffect(() => {
    const api = {
      frame: () => move(null, false),
      look: (direction: ViewDirection) => move(new THREE.Vector3(...DIRECTIONS[direction]), false),
      seek: (time: number) => seekers.forEach((seek) => seek(time)),
      through: (id: string) => {
        const from = sceneObjects.get(id) as (THREE.PerspectiveCamera & THREE.OrthographicCamera) | undefined
        if (!from?.isCamera) return
        from.updateWorldMatrix(true, false)
        const position = new THREE.Vector3().setFromMatrixPosition(from.matrixWorld)
        const forward = new THREE.Vector3(0, 0, -1).transformDirection(from.matrixWorld)
        const centre = box && !box.isEmpty() ? box.getCenter(new THREE.Vector3()) : position.clone().add(forward)
        // Orbit about the point of the camera's line of sight nearest the model.
        const reach = Math.max(centre.sub(position).dot(forward), radius / 4)
        stand.current = {
          ortho: Boolean(from.isOrthographicCamera),
          position,
          target: position.clone().addScaledVector(forward, reach),
          height: from.isOrthographicCamera ? (from.top - from.bottom) * from.matrixWorld.getMaxScaleOnAxis() : 0,
        }
        const lens = from.isPerspectiveCamera ? { fov: Math.round(THREE.MathUtils.clamp(from.fov, 10, 90)) } : {}
        useSettings.getState().setView({ ortho: stand.current.ortho, turntable: false, ...lens })
        invalidate()
      },
      screenshot: () => {
        // Helpers stay out of the picture; the backdrop is transparent.
        const helpers = scene.getObjectByName('helpers')
        const floor = scene.getObjectByName('floor')
        const shown = [helpers, floor].map((o) => o?.visible)
        for (const o of [helpers, floor]) if (o) o.visible = false
        gl.render(scene, ortho ? cameras.orthographic : cameras.perspective)
        const url = gl.domElement.toDataURL('image/png')
        ;[helpers, floor].forEach((o, i) => o && (o.visible = shown[i] ?? true))
        invalidate()
        const link = document.createElement('a')
        link.href = url
        link.download = `${stem(useApp.getState().selected ?? 'model')}.png`
        link.click()
      },
    }
    useApp.getState().patch({ viewer: api })
    return () => useApp.getState().patch({ viewer: null })
  }, [move, gl, scene, cameras, ortho, box, radius, invalidate])

  useFrame((_, delta) => {
    const place = stand.current
    if (place && controls && place.ortho === ortho && !keptTarget.current) {
      const cam = ortho ? cameras.orthographic : cameras.perspective
      if (controls.object !== cam) return invalidate()
      stand.current = shot.current = null
      cam.position.copy(place.position)
      controls.target.copy(place.target)
      if (ortho && place.height > 0) {
        cam.zoom = size.height / place.height
        cam.updateProjectionMatrix()
      }
      controls.update()
      invalidate()
      return
    }
    const s = shot.current
    if (!s || !controls) return
    s.t = Math.min(1, s.t + delta / 0.32)
    const k = 1 - Math.pow(1 - s.t, 3)
    const cam = ortho ? cameras.orthographic : cameras.perspective
    const direction = s.fromDir.clone().applyQuaternion(new THREE.Quaternion().slerp(s.turn, k))
    const distance = THREE.MathUtils.lerp(s.fromDistance, s.toDistance, k)
    controls.target.lerpVectors(s.fromTarget, s.toTarget, k)
    cam.position.copy(controls.target).addScaledVector(direction, distance)
    if (ortho) {
      cam.zoom = THREE.MathUtils.lerp(s.fromZoom, s.toZoom, k)
      cam.updateProjectionMatrix()
    }
    controls.update()
    if (s.t >= 1) shot.current = null
    else invalidate()
  })

  return (
    <OrbitControls
      makeDefault
      enableDamping
      dampingFactor={0.12}
      autoRotate={turntable}
      autoRotateSpeed={turntableSpeed * 2}
      minDistance={radius / 50}
      maxDistance={radius * 60}
    />
  )
}

function Floor({ radius }: { radius: number }) {
  const grid = useSettings((s) => s.view.grid)
  const axes = useSettings((s) => s.view.axes)
  const light = useLightBackdrop()
  const cell = Math.pow(10, Math.round(Math.log10(radius))) / 10
  const reach = radius * 60
  return (
    <group name="floor">
      {grid && (
        <Grid
          infiniteGrid
          cellSize={cell}
          sectionSize={cell * 10}
          cellThickness={0.6}
          sectionThickness={1}
          cellColor={light ? '#7b8594' : '#5a6370'}
          sectionColor={light ? '#566070' : '#7c8798'}
          fadeDistance={radius * 28}
          fadeStrength={1.6}
          position={[0, -radius * 0.0005, 0]}
        />
      )}
      {axes && (
        <>
          <Line points={[[-reach, 0, 0], [reach, 0, 0]]} color={AXIS.x} lineWidth={1.2} transparent opacity={0.8} />
          <Line points={[[0, 0, -reach], [0, 0, reach]]} color={AXIS.z} lineWidth={1.2} transparent opacity={0.8} />
        </>
      )}
    </group>
  )
}

export function Scene({ gltf, path }: { gltf: GLTF | null; path: string }) {
  const gizmo = useSettings((s) => s.view.gizmo)
  const box = useMemo(() => (gltf ? new THREE.Box3().setFromObject(gltf.scene) : null), [gltf])
  const radius = box && !box.isEmpty() ? box.getSize(new THREE.Vector3()).length() / 2 : 1
  return (
    <>
      <Lighting lit={Boolean(gltf && extrasOf(gltf).lights.length)} />
      <Sky texture={gltf ? extrasOf(gltf).sky : null} />
      <Floor radius={Math.max(radius, 1e-4)} />
      {gltf && box && <Model gltf={gltf} box={box} />}
      <Rig box={box} path={path} />
      {gizmo && (
        <GizmoHelper alignment="top-right" margin={[58, 62]}>
          <GizmoViewport axisColors={[AXIS.x, AXIS.y, AXIS.z]} labelColor="#16181c" />
        </GizmoHelper>
      )}
    </>
  )
}
