"""Drive an open Unreal Editor from Maeve: open a project in the editor and run Python in it live.

Uses Unreal's own Python remote execution (the engine's remote_execution.py client). It is local to this PC only:
discovery uses multicast bound to 127.0.0.1 with TTL 0 and the command channel is a TCP connection on 127.0.0.1.
Opening a project turns on, in that project only: the Python Editor Script Plugin, Editor Scripting Utilities,
and Python remote execution (Project Settings > Plugins > Python > Enable Remote Execution).

  python maeve_unreal.py open <project.uproject>     open it in the editor and wait until Maeve can reach it
  python maeve_unreal.py run "<python>"              run Python in the open editor and print the output
  python maeve_unreal.py status                      list the editors Maeve can reach
"""
import jaeger_brand as _jaeger_brand; _jaeger_brand.install()  # JaegerAI: her name and colors

from configparser import ConfigParser
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import time

PLUGINS = ("PythonScriptPlugin", "EditorScriptingUtilities")
SETTINGS_SECTION = "/Script/PythonScriptPlugin.PythonScriptPluginSettings"
HELPERS = Path(__file__).resolve().parent / "tools" / "unreal_helpers"
# Every command gets Maeve's helper module as `ue` (tools/unreal_helpers/maeve_ue.py), reloaded so edits apply.
HELPERS_PRELUDE = (f"import sys, importlib\nif {str(HELPERS)!r} not in sys.path: sys.path.insert(0, {str(HELPERS)!r})\n"
                   "import maeve_ue as ue\nue = importlib.reload(ue)\n")


def engine_root():
    found = sorted(Path(r"C:\Program Files\Epic Games").glob("UE_*/Engine"), reverse=True)
    if not found:
        raise RuntimeError("Unreal Engine isn't installed (no C:\\Program Files\\Epic Games\\UE_* folder).")
    return found[0]


def _client():
    path = engine_root() / "Plugins/Experimental/PythonScriptPlugin/Content/Python/remote_execution.py"
    spec = importlib.util.spec_from_file_location("unreal_remote_execution", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare_project(uproject):
    """Turn on Python, editor scripting and local-only remote execution for this project. Returns what changed."""
    uproject = Path(uproject)
    changes = []
    data = json.loads(uproject.read_text(encoding="utf-8-sig"))
    plugins = data.setdefault("Plugins", [])
    for name in PLUGINS:
        entry = next((plugin for plugin in plugins if plugin.get("Name") == name), None)
        if entry is None:
            plugins.append({"Name": name, "Enabled": True})
            changes.append(f"enabled the {name} plugin")
        elif not entry.get("Enabled"):
            entry["Enabled"] = True
            changes.append(f"enabled the {name} plugin")
    if changes:
        uproject.write_text(json.dumps(data, indent="\t") + "\n", encoding="utf-8")

    ini = uproject.parent / "Config" / "DefaultEngine.ini"
    ini.parent.mkdir(parents=True, exist_ok=True)
    text = ini.read_text(encoding="utf-8-sig") if ini.exists() else ""
    wanted = {"bRemoteExecution": "True", "RemoteExecutionMulticastBindAddress": "127.0.0.1"}
    header = f"[{SETTINGS_SECTION}]"
    if header not in text:
        text = text.rstrip("\n") + f"\n\n{header}\n" + "".join(f"{key}={value}\n" for key, value in wanted.items())
        changes.append("turned on local Python remote execution")
    else:
        start = text.index(header) + len(header)
        end = text.find("\n[", start)
        end = len(text) if end == -1 else end
        section = text[start:end]
        for key, value in wanted.items():
            line = re.search(rf"(?m)^{key}=.*$", section)
            if line is None:
                section = section.rstrip("\n") + f"\n{key}={value}\n"
                changes.append(f"set {key}={value}")
            elif line.group(0) != f"{key}={value}":
                section = section.replace(line.group(0), f"{key}={value}")
                changes.append(f"set {key}={value}")
        text = text[:start] + section + text[end:]
    if changes:
        ini.write_text(text, encoding="utf-8")
    return changes


def nodes(wait=3.0):
    """The Unreal editors on this PC that accept remote Python, as dicts (project_name, project_root, node_id...)."""
    remote = _client().RemoteExecution()
    remote.start()
    try:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline and not remote.remote_nodes:
            time.sleep(0.25)
        time.sleep(0.5)
        return list(remote.remote_nodes)
    finally:
        remote.stop()


def _pick(found, project=None):
    if not found:
        return None
    if project:
        wanted = Path(project).stem.lower()
        for node in found:
            if str(node.get("project_name", "")).lower() == wanted:
                return node
    return found[0]


def open_editor(uproject, wait=300):
    """Open the project in Unreal Editor (unless it is already open) and wait until it accepts remote Python."""
    uproject = Path(uproject).resolve()
    if uproject.suffix.lower() != ".uproject" or not uproject.is_file():
        raise ValueError("Give the path of a .uproject file that exists.")
    changes = prepare_project(uproject)
    node = _pick(nodes(2), uproject)
    if node and str(node.get("project_name", "")).lower() == uproject.stem.lower():
        return f"{uproject.stem} is already open in Unreal Editor." + (
            f" (I also {', '.join(changes)}; restart the editor for that to apply.)" if changes else "")
    editor = engine_root() / "Binaries/Win64/UnrealEditor.exe"
    subprocess.Popen([str(editor), str(uproject)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        node = _pick(nodes(3), uproject)
        if node and str(node.get("project_name", "")).lower() == uproject.stem.lower():
            note = f" First I {', '.join(changes)} in the project." if changes else ""
            return f"Opened {uproject.stem} in Unreal Editor and connected to it.{note}"
        time.sleep(5)
    raise RuntimeError("Unreal Editor didn't come up for remote Python within "
                       f"{wait // 60} minutes. It may still be loading or compiling shaders; try again shortly.")


def run(code, project=None, timeout=120):
    """Run Python in the open editor. Returns (ok, output text)."""
    client = _client()
    remote = client.RemoteExecution()
    remote.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not remote.remote_nodes:
            time.sleep(0.25)
        node = _pick(remote.remote_nodes, project)
        if node is None:
            raise RuntimeError("No Unreal Editor with remote Python is open. Open the project first (unreal_open).")
        remote.open_command_connection(node["node_id"])
        # The command channel blocks while the editor runs the code; the client has no timeout of its own.
        remote._command_connection._command_channel_socket.settimeout(timeout)
        result = remote.run_command(HELPERS_PRELUDE + code, unattended=True, exec_mode=client.MODE_EXEC_FILE)
    finally:
        remote.stop()
    lines = [str(entry.get("output", "")).rstrip() for entry in result.get("output", [])]
    if result.get("result") not in (None, "", "None"):
        lines.append(str(result["result"]))
    text = "\n".join(line for line in lines if line) or "(no output)"
    return bool(result.get("success")), text[-12000:]


MODELS = Path(__file__).resolve().parent / "outputs" / "models"
# Run after Maeve's Blender script: centre the model on Blender's origin with its lowest point at 0 (so where it
# goes in the level is set only by the placing step, not by where the script happened to build it), then export.
EXPORT = """import bpy
from mathutils import Vector
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
meshes = [o for o in bpy.context.scene.objects if o.type == 'MESH']
corners = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
if corners:
    low = Vector((min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners)))
    high = Vector((max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners)))
    shift = Vector((-(low.x + high.x) / 2, -(low.y + high.y) / 2, -low.z))
    if shift.length > 0.001:
        print(f"MAEVE: moved the model by {tuple(round(v, 2) for v in shift)} m to centre it on its base")
    for o in bpy.context.scene.objects:
        if o.parent is None:
            o.location += shift
    bpy.context.view_layer.update()
bpy.ops.export_scene.gltf(filepath={path!r}, export_format='GLB', use_selection=False)
"""


def blender():
    found = sorted(Path(r"C:\Program Files\Blender Foundation").glob("Blender */blender.exe"))
    if not found:
        raise RuntimeError("Blender isn't installed (no C:\\Program Files\\Blender Foundation\\Blender * folder).")
    return found[-1]


def glb_problems(path):
    """Things to fix in an exported .glb before it goes in a game: no meshes, or every material plain white."""
    import struct

    data = Path(path).read_bytes()
    size = struct.unpack("<I", data[12:16])[0]
    info = json.loads(data[20:20 + size])
    problems = []
    if not info.get("meshes"):
        problems.append("it has no meshes")
    materials = info.get("materials") or []
    plain = [m for m in materials if not (m.get("pbrMetallicRoughness") or {}).get("baseColorTexture")
             and [round(v, 2) for v in (m.get("pbrMetallicRoughness") or {}).get("baseColorFactor", [1, 1, 1, 1])[:3]]
             == [1, 1, 1]]
    if not materials:
        problems.append("it has no materials, so it will be plain grey")
    elif len(plain) == len(materials):
        problems.append("every material is plain white (set each material's Principled BSDF Base Color in the script)")
    return problems


def model_to_glb(source, name):
    """A .glb for this model: a .glb/.gltf/.fbx is used as it is; a Blender script (.py) is run and the scene it
    builds is exported; a .blend file is opened and exported. Exports go to outputs/models/<name>.glb.
    Returns (path, Blender output or "")."""
    source = Path(source)
    if not source.is_file():
        raise ValueError(f"{source} doesn't exist.")
    suffix = source.suffix.lower()
    if suffix in (".glb", ".gltf", ".fbx"):
        return source, ""
    if suffix not in (".py", ".blend"):
        raise ValueError("Give a Blender script (.py), a .blend file, or a .glb/.gltf/.fbx model.")
    MODELS.mkdir(parents=True, exist_ok=True)
    target = MODELS / (re.sub(r"[^A-Za-z0-9_-]+", "_", str(name)).strip("_") + ".glb")
    target.unlink(missing_ok=True)
    command = [str(blender()), "--background"]
    command += [str(source)] if suffix == ".blend" else ["--python", str(source)]
    command += ["--python-expr", EXPORT.replace("{path!r}", repr(str(target))), "--python-exit-code", "1"]
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    output = "\n".join(line for line in (done.stdout + done.stderr).splitlines()
                       if re.search(r"error|traceback|exception|warning|  File |MAEVE:", line, re.IGNORECASE))
    if done.returncode != 0 or not target.is_file():
        raise RuntimeError(f"Blender couldn't build and export the model (exit {done.returncode}).\n"
                           + (output or (done.stdout + done.stderr)[-3000:]))
    return target, output[-2000:]


def place_in_level(glb, name, location=(0, 0, 0), yaw=0.0, scale=1.0, project=None, picture=None):
    """Import a model into the open editor as one mesh, place it standing on the ground, save, point the
    camera at it, and render a picture of it to the picture path if given. Returns (ok, output)."""
    asset = re.sub(r"[^A-Za-z0-9_]+", "_", str(name)).strip("_") or "Model"
    x, y = float(location[0]), float(location[1])
    code = (f"ue.import_model({str(glb)!r}, '/Game/Models/{asset}')\n"
            f"for old in ue.find({str(name)!r}):\n"  # replace an earlier copy with this exact name
            f"    if old.get_actor_label() == {str(name)!r} or old.get_actor_label().startswith({str(name) + ' - '!r}):\n"
            "        ue.actors.destroy_actor(old)\n"
            f"actor = ue.place_model('/Game/Models/{asset}', ({x}, {y}, 0), (0, 0, {float(yaw)}), {float(scale)}, "
            f"name={str(name)!r})\n"
            "origin, extent = actor.get_actor_bounds(False)\n"
            "print(f'Size: {extent.x * 2:.0f} x {extent.y * 2:.0f} x {extent.z * 2:.0f} cm')\n"
            "ue.look_at(actor)\nue.save()\n"
            + (f"ue.picture({str(picture)!r}, actor)\n" if picture else ""))
    return run(code, project, timeout=300)


def main(argv):
    command = argv[1] if len(argv) > 1 else "status"
    if command == "open" and len(argv) > 2:
        print(open_editor(argv[2]))
    elif command == "run" and len(argv) > 2:
        ok, text = run(argv[2])
        print(("OK\n" if ok else "FAILED\n") + text)
    elif command == "status":
        for node in nodes():
            print(node.get("project_name"), node.get("project_root"), node.get("node_id"))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
