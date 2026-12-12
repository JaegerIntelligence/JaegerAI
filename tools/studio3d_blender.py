"""Blender helper for Maeve's 3D studio. Run: blender --background --python studio3d_blender.py -- <args>

  --glb in.glb            the model to work on
  --clean out.glb         tidy it: one object, merged doubles, fixed normals, smooth shading, standing on the
                          ground at the origin, real-world height (--height metres), optional --faces budget
  --thumb out.png         render a 3/4 preview picture (512 px) on a dark backdrop
"""
import argparse
import math
import sys

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
parser = argparse.ArgumentParser()
parser.add_argument("--glb", required=True)
parser.add_argument("--clean")
parser.add_argument("--thumb")
parser.add_argument("--height", type=float, default=0.0)
parser.add_argument("--faces", type=int, default=0)
args = parser.parse_args(argv)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=args.glb)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if not meshes:
    raise SystemExit("MAEVE: the model has no mesh")

bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
model = bpy.context.view_layer.objects.active
# drop empties the importer made, keeping the mesh's world placement
bpy.ops.object.parent_clear(type="CLEAR_KEEP_TRANSFORM")
for o in list(bpy.context.scene.objects):
    if o.type != "MESH":
        bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

if args.clean:
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.remove_doubles(threshold=0.0001)
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    if args.faces and len(model.data.polygons) > args.faces:
        mod = model.modifiers.new("Decimate", "DECIMATE")
        mod.ratio = max(0.01, args.faces / len(model.data.polygons))
        bpy.ops.object.modifier_apply(modifier=mod.name)
    try:
        bpy.ops.object.shade_auto_smooth()
    except (AttributeError, RuntimeError):
        bpy.ops.object.shade_smooth()

# stand it on the ground at the origin
corners = [model.matrix_world @ Vector(c) for c in model.bound_box]
low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
model.location -= Vector(((low.x + high.x) / 2, (low.y + high.y) / 2, low.z))
bpy.ops.object.transform_apply(location=True)
size = high - low
if args.clean and args.height > 0 and size.z > 0:
    factor = args.height / size.z
    model.scale = (factor, factor, factor)
    bpy.ops.object.transform_apply(scale=True)
    size *= factor

if args.clean:
    bpy.ops.export_scene.gltf(filepath=args.clean, export_format="GLB", use_selection=False)
    print(f"MAEVE: cleaned {len(model.data.polygons)} faces, size {size.x:.2f} x {size.y:.2f} x {size.z:.2f} m")

if args.thumb:
    scene = bpy.context.scene
    for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
        try:
            scene.render.engine = engine
            break
        except TypeError:
            continue
    scene.render.resolution_x = scene.render.resolution_y = 512
    scene.render.film_transparent = False
    world = bpy.data.worlds.new("studio")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.02, 0.07, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
    scene.world = world
    radius = max(size.x, size.y, size.z) or 1
    centre = Vector((0, 0, size.z / 2))
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = 50
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    direction = Vector((math.sin(math.radians(35)), -math.cos(math.radians(35)), 0.45)).normalized()
    cam.location = centre + direction * radius * 2.1
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    for name, energy, rot in (("key", 4.0, (50, 0, 30)), ("rim", 2.5, (60, 0, 200)), ("fill", 1.2, (70, 0, -80))):
        light = bpy.data.lights.new(name, "SUN")
        light.energy = energy
        obj = bpy.data.objects.new(name, light)
        obj.rotation_euler = tuple(math.radians(v) for v in rot)
        scene.collection.objects.link(obj)
    scene.render.filepath = args.thumb
    bpy.ops.render.render(write_still=True)
    print("MAEVE: thumbnail", args.thumb)
