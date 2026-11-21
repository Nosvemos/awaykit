"""Original AWP quads in the model scene, with camera-facing and depth testing."""
import json
import math

import bpy
from mathutils import Matrix, Quaternion, Vector
from away_material import Graph, ensure_node_tree

AXIS = Matrix(((1, 0, 0, 0), (0, 0, 1, 0),
               (0, 1, 0, 0), (0, 0, 0, 1)))


def export_alpha():
    """Keep additive RGB outside the hull when exporting to ordinary RGBA.

    The scene itself uses additive blending. A PNG cannot encode ONE/ONE;
    use the smallest covering alpha and retain premultiplied radiance. This
    preserves the appearance over black and avoids losing zero-alpha RGB.
    """
    sc = bpy.context.scene
    sc.use_nodes = True
    nt = bpy.data.node_groups.new('Stage3D additive export', 'CompositorNodeTree')
    sc.compositing_node_group = nt
    nt.interface.new_socket(name='Image', in_out='OUTPUT', socket_type='NodeSocketColor')
    out = nt.nodes.new('NodeGroupOutput')
    render = nt.nodes.new('CompositorNodeRLayers')
    split = nt.nodes.new('CompositorNodeSeparateColor')
    nt.links.new(render.outputs['Image'], split.inputs[0])
    alpha = render.outputs['Alpha']
    for channel in ('Red', 'Green', 'Blue'):
        maximum = nt.nodes.new('ShaderNodeMath')
        maximum.operation = 'MAXIMUM'
        maximum.use_clamp = True
        nt.links.new(alpha, maximum.inputs[0])
        nt.links.new(split.outputs[channel], maximum.inputs[1])
        alpha = maximum.outputs[0]
    set_alpha = nt.nodes.new('CompositorNodeSetAlpha')
    set_alpha.inputs['Type'].default_value = 'Replace Alpha'
    nt.links.new(render.outputs['Image'], set_alpha.inputs['Image'])
    nt.links.new(alpha, set_alpha.inputs['Alpha'])
    nt.links.new(set_alpha.outputs[0], out.inputs[0])


class Scene:
    def __init__(self, path, root, camera, mesh_center=(0, 0, 0)):
        self.root, self.camera = root, camera
        self.mesh_center = Vector(mesh_center)
        export_alpha()
        self.layers = []
        # Capture the hull before creating FX meshes. Recompute its far depth
        # each frame so the mist remains behind it throughout a turntable.
        self.hull_objects = [ob for ob in root.children_recursive
                             if ob.type == 'MESH']
        with open(path, encoding='utf-8') as f:
            layers = json.load(f)
        for layer in layers:
            mesh = bpy.data.meshes.new(layer['name'])
            count = len(layer['samples'][0])
            mesh.from_pydata([(0, 0, 0)] * (count * 4), [],
                             [(i*4, i*4+1, i*4+2, i*4+3) for i in range(count)])
            uv = mesh.uv_layers.new()
            loop_verts = [0] * len(mesh.loops)
            mesh.loops.foreach_get('vertex_index', loop_verts)
            corner_uv = ((0, 0), (1, 0), (1, 1), (0, 1))
            uv.data.foreach_set('uv', [c for vi in loop_verts for c in corner_uv[vi % 4]])
            mult = mesh.color_attributes.new(name='particle_multiplier', type='FLOAT_COLOR', domain='CORNER')
            offset = mesh.color_attributes.new(name='particle_offset', type='FLOAT_COLOR', domain='CORNER')
            # Attribute references can dangle once further attributes are
            # added; keep names and look the layers up when writing.
            mult, offset = mult.name, offset.name
            ob = bpy.data.objects.new(layer['name'], mesh)
            bpy.context.scene.collection.objects.link(ob)
            ob.parent = root
            mat = bpy.data.materials.new(layer['name'])
            ensure_node_tree(mat)
            mat.surface_render_method = 'BLENDED'
            mat.use_transparency_overlap = True
            mat.use_backface_culling = False
            if hasattr(mat, 'show_transparent_back'):
                mat.show_transparent_back = True
            g = Graph(mat)
            tex = g.texture(layer['texture'])
            tex.extension = 'REPEAT' if layer.get('repeat') else 'EXTEND'
            m = g.node('VertexColor')
            m.layer_name = mult
            o = g.node('VertexColor')
            o.layer_name = offset
            texture_color = tex.outputs['Color']
            if layer.get('tint_texture'):
                separate = g.node('SeparateColor')
                g.put(texture_color, separate.inputs[0])
                peak = g.math('MAXIMUM', separate.outputs[0], g.math('MAXIMUM', separate.outputs[1], separate.outputs[2]))
                texture_color = g.vec('SCALE', (1, 1, 1), peak)
            color = g.vec('ADD', g.vec('MULTIPLY', texture_color, m.outputs['Color']), o.outputs['Color'])
            alpha = g.math('ADD', g.math('MULTIPLY', tex.outputs['Alpha'], m.outputs['Alpha']), o.outputs['Alpha'], clamp=True)
            if layer.get('distributed_cloud'):
                # Legacy glow textures already concentrate RGB and alpha in
                # the middle. Multiplying both by another radial mask makes
                # a tiny hot spot. Mist uses one smooth density field instead.
                color = g.vec('ADD', m.outputs['Color'], o.outputs['Color'])
                alpha = g.math('ADD', m.outputs['Alpha'], o.outputs['Alpha'], clamp=True)
            if layer.get('soft_edges'):
                uv = g.node('TexCoord').outputs['UV']
                centered = g.vec('SUBTRACT', uv, (.5, .5, 0))
                radius2 = g.vec('DOT_PRODUCT', centered, centered)
                # No flat bright core or sudden edge: density changes smoothly
                # across the whole disk and reaches zero before the quad border.
                t = g.math('DIVIDE', g.math('SUBTRACT', .24, radius2), .24, clamp=True)
                smooth = g.math('MULTIPLY', g.math('MULTIPLY', t, t), g.math('SUBTRACT', 3, g.math('MULTIPLY', 2, t)))
                alpha = g.math('MULTIPLY', alpha, smooth)
                if layer.get('distributed_cloud') and not layer.get('round_halo'):
                    noise = g.node('TexNoise')
                    g.put(g.vec('SCALE', uv, 3.0), noise.inputs['Vector'])
                    noise.inputs['Scale'].default_value = 1.0
                    noise.inputs['Detail'].default_value = 2.0
                    # Gentle texture variation, not a solid circular lamp.
                    density = g.math('ADD', .55, g.math('MULTIPLY', noise.outputs['Fac'], .45))
                    alpha = g.math('MULTIPLY', alpha, density)
            if layer['blend'] == 'add':
                # Transparent + emission implements ONE / ONE accumulation;
                # compositor derives an export alpha from accumulated radiance.
                emission = g.node('Emission')
                g.put(g.vec('SCALE', color, alpha), emission.inputs['Color'])
                add = g.node('AddShader')
                g.put(emission.outputs[0], add.inputs[0])
                g.put(g.node('BsdfTransparent').outputs[0], add.inputs[1])
                g.put(add.outputs[0], g.node('OutputMaterial').inputs['Surface'])
            else:
                g.output(color, alpha)
            mesh.materials.append(mat)
            # Persistent flat buffers, written with foreach_set once per frame.
            # Hidden (None) particles keep their previous colours as before.
            corners = count * 4
            mult_buf = [0.0] * (corners * 4)
            offset_buf = [0.0] * (corners * 4)
            mesh.color_attributes[mult].data.foreach_get('color', mult_buf)
            mesh.color_attributes[offset].data.foreach_get('color', offset_buf)
            self.layers.append((layer, ob, mult, offset,
                                [0.0] * (corners * 3), mult_buf, offset_buf))

    def update(self, frame):
        inverse_root = self.root.matrix_world.inverted()
        eye = self.camera.matrix_world.translation
        forward = (self.camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated_hulls = [ob.evaluated_get(depsgraph) for ob in self.hull_objects if not ob.hide_render]
        far_depth = max(((ob.matrix_world @ Vector(corner) - eye).dot(forward)
                         for ob in evaluated_hulls for corner in ob.bound_box), default=0.) + 1.

        camera_basis = self.camera.matrix_world.to_3x3()
        camera_inverse = camera_basis.transposed()
        ortho = self.camera.data.type == 'ORTHO'
        # ParticleBillboardState cancels rotation, but retains emitter scale.
        # Nonuniform ice-cloud scale acts in world axes, not directly on
        # screen width and screen height.
        rotation_inverse = (self.root.matrix_world.to_3x3() @ AXIS.to_3x3()).transposed()

        for layer, ob, mult, offset, co_buf, mult_buf, offset_buf in self.layers:
            behind_hull = layer.get('center_on_mesh') and layer['billboard']
            anchor = self.mesh_center if layer.get('center_on_mesh') else Vector((0, 0, 0))
            emitter = self.root.matrix_world @ Matrix.Translation(anchor) @ AXIS @ Matrix.Translation(Vector(layer['position'])) @ Matrix.Diagonal((*layer['scale'], 1))
            emitter_basis = emitter.to_3x3()
            if layer['billboard']:
                basis = emitter_basis @ rotation_inverse @ camera_basis
            else:
                basis = emitter_basis
            for i, p in enumerate(layer['samples'][frame]):
                base = i * 12
                if p is None:
                    co_buf[base:base + 12] = [0.0] * 12
                    continue
                center = emitter @ Vector(p['position'])
                spin = Quaternion(Vector(p['axis']), p['spin']).to_matrix()
                if layer['heading'] and Vector(p['heading']).length > 0:
                    if layer['billboard']:
                        heading = camera_inverse @ emitter_basis @ Vector(p['heading'])
                        spin = Quaternion(Vector((0, 0, 1)), math.atan2(heading.y, heading.x)).to_matrix() @ spin
                    else:
                        spin = Vector((1, 0, 0)).rotation_difference(Vector(p['heading']).normalized()).to_matrix() @ spin
                w, h = p['size']
                quad = basis @ spin
                corners = [center + quad @ Vector((u*w, v*h, 0))
                           for u, v in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))]
                if behind_hull:
                    plane_depth = max(far_depth, *((world - eye).dot(forward) for world in corners)) + .1
                multiplier, additive = p['color'][:4], p['color'][4:]
                for k, world in enumerate(corners):
                    if behind_hull:
                        ray = world - eye
                        depth = ray.dot(forward)
                        if depth > 0:
                            # All corners share one camera-facing depth plane.
                            # Conditional per-corner movement warps the quad/UVs
                            # as hull bounds cross it during a rotation.
                            if ortho:
                                world += forward * (plane_depth - depth)
                            else:
                                world = eye + ray * (plane_depth / depth)
                    corner = i * 4 + k
                    co_buf[corner * 3:corner * 3 + 3] = inverse_root @ world
                    mult_buf[corner * 4:corner * 4 + 4] = multiplier
                    offset_buf[corner * 4:corner * 4 + 4] = additive
            mesh = ob.data
            mesh.vertices.foreach_set('co', co_buf)
            mesh.color_attributes[mult].data.foreach_set('color', mult_buf)
            mesh.color_attributes[offset].data.foreach_set('color', offset_buf)
            mesh.update()
        bpy.context.view_layer.update()
