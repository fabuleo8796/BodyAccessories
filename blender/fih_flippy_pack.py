bl_info = {
    "name": "FIH Flippy Pack",
    "author": "Fabuleo8796",
    "version": (0, 4, 0),
    "blender": (4, 0, 0),
    "location": "3D View > Sidebar (N) > Flippy",
    "description": "A rigged Flippy from Flipping is Hard, with every body skin, face and expression from your own game",
    "category": "Rigging",
}

"""FIH Flippy Pack, the Blender side.

The pack ships no game files. The Body Accessories mod (before 0.3.0: the FIH Blender Pack mod) copies Flippy's shapes, skins and faces out of YOUR game into
BepInEx\\config\\FIHBlenderPack (pack.json + meshes/ covers/ faces/ screens/), and this add-on builds a rigged Flippy
from that folder:
  - Rig: Root (place him), Body (move, turn, scale for squash and stretch: the volume stays), and a bendy 4-bone spine
    (Spine 1-4) for cartoon poses. Pose mode: select the rig and press Ctrl+Tab.
  - Skin / Face pickers with thumbnails, and an Expression picker: the 16 expressions of each face, a number on the
    rig's Body bone that you can keyframe.
  - Toon outline like in the game.
Axes: +Z up the phone, -Y out of the screen (Blender's Front view looks at his face), 1 unit = 1 game unit.

Body Accessories' Rigged Flippy button runs this file without installing it:
  blender [<saved .blend>] --python fih_flippy_pack.py -- --pack <pack folder> --save <.blend>
and Blender opens with a Flippy in the scene (the first time it's saved to that .blend, so he stays as you leave him).
"""

import json
import os
import sys

import bpy
import bpy.utils.previews
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty
from mathutils import Matrix, Vector

try:
    import numpy as np
except ImportError:  # Blender always has numpy; just in case
    np = None

GAME_PACK = r"C:\Program Files (x86)\Steam\steamapps\common\Flipping is Hard\BepInEx\config\FIHBlenderPack"
HEIGHT_BONES = 4
_pack = {"folder": None, "mtime": 0, "data": None}
_previews = {"col": None}
_items = {"covers": [], "faces": [], "expr": {}, "backs": [], "hats": []}  # Blender needs the enum item strings kept alive


# ---------------------------------------------------------------- the pack folder

def pack_folder(context=None):
    sc = (context or bpy.context).scene
    f = bpy.path.abspath(getattr(sc, "fih_pack_folder", "") or "")
    if f and os.path.isfile(os.path.join(f, "pack.json")):
        return f
    if os.path.isfile(os.path.join(GAME_PACK, "pack.json")):
        return GAME_PACK
    return f or None


def pack(context=None):
    f = pack_folder(context)
    if not f or not os.path.isfile(os.path.join(f, "pack.json")):
        return None
    mt = os.path.getmtime(os.path.join(f, "pack.json"))
    if _pack["folder"] != f or _pack["mtime"] != mt:
        with open(os.path.join(f, "pack.json"), encoding="utf-8") as fh:
            _pack["data"] = json.load(fh)
        _pack["folder"], _pack["mtime"] = f, mt
        _items["covers"].clear()
        _items["faces"].clear()
        _items["expr"].clear()
        _items["backs"].clear()
        _items["hats"].clear()
    return _pack["data"]


def cover(cid):
    p = pack()
    return next((c for c in (p or {}).get("covers", []) if c["id"] == cid), None)


SLOTS = {
    # slot: pack list, object name, rig key, bone prefix, which end is held (the rest swings), thumbnail view
    "back": {"list": "backs", "obj": "Flippy Back", "key": "fih_back", "bones": "Cape", "pin": "top", "view": "back"},
    "hat": {"list": "hats", "obj": "Flippy Hat", "key": "fih_hat", "bones": "Hat", "pin": "bottom", "view": "front"},
}


def item(slot, iid):
    p = pack()
    return next((b for b in (p or {}).get(SLOTS[slot]["list"], []) if b["id"] == iid), None)


def back(bid):
    return item("back", bid)


def moves(slot, it):
    return bool(it) and (it.get("moves") or it.get("kind") == "cape")


def face(fid):
    p = pack()
    return next((f for f in (p or {}).get("faces", []) if f["id"] == fid), None)


def path_in_pack(rel):
    return os.path.join(pack_folder(), *rel.replace("\\", "/").split("/"))


def load_image(rel, srgb=True):
    path = path_in_pack(rel)
    img = bpy.data.images.load(path, check_existing=True)
    img.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
    return img


# ---------------------------------------------------------------- thumbnails

def thumbs_dir():
    d = os.path.join(pack_folder(), "thumbs")
    os.makedirs(d, exist_ok=True)
    return d


def _pixels(img):
    a = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
    img.pixels.foreach_get(a)
    return a.reshape(img.size[1], img.size[0], 4)


def _write_png(px, path):
    """px: rows bottom-up like Blender's pixels, floats 0-1, RGBA."""
    import struct, zlib
    h, w = px.shape[:2]
    rgba = (np.clip(px[::-1], 0, 1) * 255 + 0.5).astype(np.uint8)
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(data)


def _save_png(px, path):
    h, w = px.shape[:2]
    tmp = bpy.data.images.new("fih_thumb_tmp", w, h, alpha=True)
    tmp.pixels.foreach_set(px.astype(np.float32).ravel())
    tmp.filepath_raw = path
    tmp.file_format = "PNG"
    tmp.save()
    bpy.data.images.remove(tmp)


def _shrink(px, size):
    h, w = px.shape[:2]
    sy, sx = max(1, h // size), max(1, w // size)
    return px[::sy, ::sx][:size, :size]


def face_cell(fdata, expression, size=128):
    """One expression of a face, on its screen colour: what the screen shows (rows bottom-up like Blender's pixels)."""
    atlas = _pixels(load_image(fdata["atlas"]))
    base = _pixels(load_image(fdata["screen"]))
    n = atlas.shape[0] // 4
    col, row_top = (expression - 1) % 4, (expression - 1) // 4
    row = 3 - row_top  # Blender pixel rows start at the bottom
    cell = atlas[row * n:(row + 1) * n, col * n:(col + 1) * n]
    k = max(1, base.shape[0] // n)
    if base.shape[0] != n:
        cell = cell.repeat(k, 0).repeat(k, 1)[:base.shape[0], :base.shape[1]] if k > 1 else cell
        if cell.shape[:2] != base.shape[:2]:
            base = base[:cell.shape[0], :cell.shape[1]]
    a = cell[..., 3:4]
    out = base.copy()
    out[..., :3] = base[..., :3] * (1 - a + cell[..., :3] * a)
    g = [float(x) for x in (fdata.get("glow") or [0, 0, 0])][:3]
    if max(g) > 0:  # dark screens: the lines glow in the face's colour
        mask = a * (1 - cell[..., :3])
        out[..., :3] = np.clip(out[..., :3] + mask * (np.array(g) / max(g)), 0, 1)
    out[..., 3] = 1
    return _shrink(out, size)


def preview(key, path_fn):
    col = _previews["col"]
    if key in col:
        return col[key].icon_id
    path = path_fn()
    if not path or not os.path.exists(path):
        return 0
    return col.load(key, path, "IMAGE").icon_id


def cover_thumb(c):
    t = os.path.join(thumbs_dir(), "cover_" + c["id"] + ".png")
    if os.path.exists(t):
        return t
    return path_in_pack(c["texture"])  # until thumbnails are rendered: the texture itself


def face_thumb(f, expression=1):
    t = os.path.join(thumbs_dir(), f"face2_{f['id']}_{expression}.png")
    if not os.path.exists(t) and np is not None:
        try:
            _write_png(face_cell(f, expression), t)
        except Exception as e:  # a broken file: no icon
            print("[FIH Flippy] thumbnail:", e)
            return None
    return t


# ---------------------------------------------------------------- enum items

def cover_items(self, context):
    p = pack(context)
    if not p:
        return [("NONE", "No pack", "")]
    if not _items["covers"]:
        for i, c in enumerate(p["covers"]):
            _items["covers"].append((c["id"], c["name"], c.get("mesh", "standard") + " shape", preview("c:" + c["id"], lambda c=c: cover_thumb(c)), i))
    return _items["covers"]


def face_thumb_path(f, expression):
    return os.path.join(thumbs_dir(), f"face2_{f['id']}_{expression}.png")


def ensure_face_thumbs(f, all16=False):
    """Makes the face's thumbnails (expression 1, or all 16) if they're missing; drops stale icons."""
    made = False
    for i in (range(1, 17) if all16 else (1,)):
        if not os.path.exists(face_thumb_path(f, i)):
            face_thumb(f, i)
            made = True
            col = _previews["col"]
            key = f"e:{f['id']}:{i}" if i > 1 or all16 else "f:" + f["id"]
            for k in (key, f"e:{f['id']}:{i}"):
                if k in col:
                    del col[k]
    if made:
        _items["expr"].pop(f["id"], None)


def ensure_all_face_thumbs():
    p = pack()
    for f in (p or {}).get("faces", []):
        ensure_face_thumbs(f)
    _items["faces"].clear()


def item_thumb(slot, b):
    t = os.path.join(thumbs_dir(), slot + "_" + b["id"] + ".png")
    if os.path.exists(t):
        return t
    tex = next((x["texture"] for x in b.get("parts", []) if x.get("texture")), "")
    return path_in_pack(tex) if tex else None


def slot_items(slot, context):
    p = pack(context)
    lst = SLOTS[slot]["list"]
    if not p:
        return [("NONE", "Nothing", "")]
    if not _items[lst]:
        _items[lst].append(("NONE", "Nothing", "Nothing worn", "X", 0))
        for i, b in enumerate(p.get(lst, [])):
            tip = ("moves: has bones and cloth physics" if moves(slot, b) else b.get("kind", "item"))
            _items[lst].append((b["id"], b["name"], tip, preview(slot[0] + ":" + b["id"], lambda b=b: item_thumb(slot, b)), i + 1))
    return _items[lst]


def back_items(self, context):
    return slot_items("back", context)


def hat_items(self, context):
    return slot_items("hat", context)


def face_items(self, context):
    p = pack(context)
    if not p:
        return [("NONE", "No pack", "")]
    if not _items["faces"]:
        for i, f in enumerate(p["faces"]):
            _items["faces"].append((f["id"], f["name"], "", preview("f:" + f["id"], lambda f=f: face_thumb_path(f, 1)), i))
    return _items["faces"]


def expr_items(self, context):
    f = face(self.face)
    if not f:
        return [(str(i), str(i), "") for i in range(1, 17)]
    if f["id"] not in _items["expr"]:
        _items["expr"][f["id"]] = [(str(i), f"Expression {i}", "", preview(f"e:{f['id']}:{i}", lambda i=i: face_thumb_path(f, i)), i) for i in range(1, 17)]
    return _items["expr"][f["id"]]


# ---------------------------------------------------------------- applying skins

def rig_of(obj):
    while obj is not None:
        if obj.type == "ARMATURE" and obj.get("fih_flippy"):
            return obj
        obj = obj.parent
    return None


def linked(rig, key):
    """An object the rig points to. Stored as a real object reference, so it survives renames (with several Flippys
    in a scene, Blender renames "Flippy Hat" to "Flippy Hat.001" and so on); older files stored the name."""
    v = rig.get(key)
    if isinstance(v, bpy.types.Object):
        return v
    if isinstance(v, str) and v:
        return bpy.data.objects.get(v)
    return None


def parts(rig):
    return linked(rig, "fih_body"), linked(rig, "fih_screen")


def on_cover(self, context):
    rig = self.id_data
    c = cover(self.cover)
    body, _ = parts(rig)
    if not c or not body:
        return
    want = c.get("mesh", "standard")
    if body.get("fih_mesh") != want:
        swap_body_mesh(rig, body, want)
    mat = body.data.materials[0] if body.data.materials else None
    if mat and mat.use_nodes and "skin" in mat.node_tree.nodes:
        mat.node_tree.nodes["skin"].image = load_image(c["texture"])


def on_face(self, context):
    rig = self.id_data
    f = face(self.face)
    _, screen = parts(rig)
    if not f or not screen:
        return
    try:
        ensure_face_thumbs(f, all16=True)  # the expression picker's 16 pictures
    except Exception as e:
        print("[FIH Flippy] expression thumbnails:", e)
    nt = screen.data.materials[0].node_tree
    nt.nodes["atlas"].image = load_image(f["atlas"])
    nt.nodes["base"].image = load_image(f["screen"])
    nt.nodes["hue"].inputs["Hue"].default_value = (0.5 + float(f.get("hue", 0))) % 1.0
    g = [float(x) for x in (f.get("glow") or [0, 0, 0])][:3]
    peak = max(g) if g else 0.0
    if "glow" in nt.nodes:
        nt.nodes["glow"].outputs[0].default_value = (*(c / peak for c in g), 1) if peak > 0 else (0, 0, 0, 1)
    if "bsdf" in nt.nodes:
        # the game's glow colours are HDR (up to about 8): the brightest part goes into the emission strength
        nt.nodes["bsdf"].inputs["Emission Strength"].default_value = 0.8 if peak <= 0 else min(6.0, 0.8 + peak * 0.6)


def on_back(self, context):
    try:
        apply_item(self.id_data, "back", self.back)
    except Exception as e:  # never leave the UI half-done
        print("[FIH Flippy] back item:", e)


def on_hat(self, context):
    try:
        apply_item(self.id_data, "hat", self.hat)
    except Exception as e:
        print("[FIH Flippy] hat:", e)


def on_back_cloth(self, context):
    set_cloth(self.id_data, "back", self.back_cloth)


def on_hat_cloth(self, context):
    set_cloth(self.id_data, "hat", self.hat_cloth)


def on_expr(self, context):
    rig = self.id_data
    pb = rig.pose.bones.get("Body")
    if pb is not None:
        pb["expression"] = int(self.expression)
        rig.update_tag()


def on_outline(self, context):
    rig = self.id_data
    for o in parts_all(rig):
        if o is None:
            continue
        m = o.modifiers.get("Toon outline")
        if m:
            m.show_viewport = m.show_render = self.outline
            m.thickness = -abs(self.outline_size)


class FIH_FlippyProps(bpy.types.PropertyGroup):
    cover: EnumProperty(name="Skin", items=cover_items, update=on_cover)
    face: EnumProperty(name="Face", items=face_items, update=on_face)
    expression: EnumProperty(name="Expression", items=expr_items, update=on_expr)
    back: EnumProperty(name="Back", items=back_items, update=on_back)
    hat: EnumProperty(name="Hat", items=hat_items, update=on_hat)
    back_cloth: BoolProperty(name="Cloth physics", default=False, update=on_back_cloth, description="Real cloth simulation for the cape (press Play to see it move; it collides with Flippy)")
    hat_cloth: BoolProperty(name="Cloth physics", default=False, update=on_hat_cloth, description="Real cloth simulation for hats that move in the game (press Play)")
    outline: BoolProperty(name="Toon outline", default=True, update=on_outline)
    outline_size: FloatProperty(name="Outline", default=0.012, min=0.0, max=0.08, step=0.1, update=on_outline)


# ---------------------------------------------------------------- building Flippy

def import_obj(rel):
    """The pack's .obj files are already in Blender axes."""
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=path_in_pack(rel), forward_axis="Y", up_axis="Z")
    return [o for o in bpy.data.objects if o not in before]


def join(objs, name):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    o.name = name
    o.data.name = name
    o.data.materials.clear()
    for p in o.data.polygons:
        p.use_smooth = True
    return o


def weights(obj, z0, height):
    """Smooth weights up the phone, one group per spine bone (tents between the bone centres)."""
    seg = height / HEIGHT_BONES
    names = [f"Spine {i + 1}" for i in range(HEIGHT_BONES)]
    for n in names:
        g = obj.vertex_groups.get(n)
        if g:
            obj.vertex_groups.remove(g)
    groups = [obj.vertex_groups.new(name=n) for n in names]
    centres = [z0 + seg * (i + 0.5) for i in range(HEIGHT_BONES)]
    per = [[[], []] for _ in names]
    for v in obj.data.vertices:
        z = v.co.z
        if z <= centres[0]:
            per[0][0].append(v.index); per[0][1].append(1.0); continue
        if z >= centres[-1]:
            per[-1][0].append(v.index); per[-1][1].append(1.0); continue
        i = min(HEIGHT_BONES - 2, int((z - centres[0]) // seg))
        t = (z - centres[i]) / seg
        t = t * t * (3 - 2 * t)  # smooth step: soft bends
        per[i][0].append(v.index); per[i][1].append(1 - t)
        per[i + 1][0].append(v.index); per[i + 1][1].append(t)
    for g, (idx, ws) in zip(groups, per):
        for i, w in zip(idx, ws):
            g.add([i], w, "REPLACE")


def widget(name, radius, plane="XZ", segments=32):
    o = bpy.data.objects.get(name)
    if o:
        return o
    import math
    vs = []
    for k in range(segments):
        a = 2 * math.pi * k / segments
        x, y = math.cos(a) * radius, math.sin(a) * radius
        vs.append((x, 0, y) if plane == "XZ" else (x, y, 0))
    me = bpy.data.meshes.new(name)
    me.from_pydata(vs, [(k, (k + 1) % segments) for k in range(segments)], [])
    o = bpy.data.objects.new(name, me)
    return o


def body_material(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    t = nt.nodes.new("ShaderNodeTexImage")
    t.name = "skin"
    t.location = (-420, 260)
    nt.links.new(t.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.42
    nt.nodes.active = t
    return m


def screen_material(name, rig):
    """Screen = screen colour x one cell of the face atlas (the cell is picked by the Body bone's 'expression')."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    uv = nt.nodes.new("ShaderNodeTexCoord")
    uv.location = (-1200, 0)
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.name = "cell"
    mp.location = (-1000, 200)
    mp.inputs["Scale"].default_value = (0.25, 0.25, 1)
    atlas = nt.nodes.new("ShaderNodeTexImage")
    atlas.name = "atlas"
    atlas.extension = "CLIP"
    atlas.interpolation = "Closest"  # keep the screen's pixel grid crisp
    atlas.location = (-780, 220)
    base = nt.nodes.new("ShaderNodeTexImage")
    base.name = "base"
    base.location = (-780, -120)
    white = nt.nodes.new("ShaderNodeMix")
    white.data_type = "RGBA"
    white.location = (-480, 200)
    white.inputs["A"].default_value = (1, 1, 1, 1)
    mul = nt.nodes.new("ShaderNodeMix")
    mul.data_type = "RGBA"
    mul.blend_type = "MULTIPLY"
    mul.location = (-280, 60)
    mul.inputs["Factor"].default_value = 1.0
    hue = nt.nodes.new("ShaderNodeHueSaturation")
    hue.name = "hue"
    hue.location = (-90, 60)
    links = nt.links
    links.new(uv.outputs["UV"], mp.inputs["Vector"])
    links.new(mp.outputs["Vector"], atlas.inputs["Vector"])
    links.new(uv.outputs["UV"], base.inputs["Vector"])
    links.new(atlas.outputs["Alpha"], white.inputs["Factor"])
    links.new(atlas.outputs["Color"], white.inputs["B"])
    links.new(base.outputs["Color"], mul.inputs["A"])
    links.new(white.outputs["Result"], mul.inputs["B"])
    links.new(mul.outputs["Result"], hue.inputs["Color"])
    # dark screens (Demon, Midas, Saucy...): the face's lines glow in the face's own colour instead
    inv = nt.nodes.new("ShaderNodeInvert")
    inv.location = (-480, -260)
    mask = nt.nodes.new("ShaderNodeMix")  # (1 - face colour) where the face sheet has ink: black -> 0, lines -> 1
    mask.data_type = "RGBA"
    mask.blend_type = "MIX"
    mask.location = (-280, -260)
    glow = nt.nodes.new("ShaderNodeRGB")
    glow.name = "glow"
    glow.location = (-480, -440)
    glow.outputs[0].default_value = (0, 0, 0, 1)
    tint = nt.nodes.new("ShaderNodeMix")
    tint.data_type = "RGBA"
    tint.blend_type = "MULTIPLY"
    tint.location = (-90, -260)
    tint.inputs["Factor"].default_value = 1.0
    add = nt.nodes.new("ShaderNodeMix")
    add.data_type = "RGBA"
    add.blend_type = "ADD"
    add.location = (110, 0)
    add.inputs["Factor"].default_value = 1.0
    links.new(atlas.outputs["Color"], inv.inputs["Color"])
    links.new(atlas.outputs["Alpha"], mask.inputs["Factor"])
    mask.inputs["A"].default_value = (0, 0, 0, 1)
    links.new(inv.outputs["Color"], mask.inputs["B"])
    links.new(mask.outputs["Result"], tint.inputs["A"])
    links.new(glow.outputs[0], tint.inputs["B"])
    links.new(hue.outputs["Color"], add.inputs["A"])
    links.new(tint.outputs["Result"], add.inputs["B"])
    links.new(add.outputs["Result"], b.inputs["Base Color"])
    links.new(add.outputs["Result"], b.inputs["Emission Color"])
    b.inputs["Emission Strength"].default_value = 0.8
    b.name = "bsdf"
    b.inputs["Roughness"].default_value = 0.2
    nt.nodes.active = base
    # expression -> cell: 1 is top left, then left to right, top to bottom (Unity's Row 4 / Column 1 is number 1)
    for axis, expr in ((0, "(e - 1 - 4 * floor((e - 1) / 4)) * 0.25"), (1, "(3 - floor((e - 1) / 4)) * 0.25")):
        fc = mp.inputs["Location"].driver_add("default_value", axis)
        d = fc.driver
        d.type = "SCRIPTED"
        v = d.variables.new()
        v.name = "e"
        v.type = "SINGLE_PROP"
        v.targets[0].id = rig
        v.targets[0].data_path = 'pose.bones["Body"]["expression"]'
        d.expression = expr
    return m


def outline_material():
    m = bpy.data.materials.get("Flippy Outline")
    if m:
        return m
    m = bpy.data.materials.new("Flippy Outline")
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != "OUTPUT_MATERIAL":
            nt.nodes.remove(n)
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs["Color"].default_value = (0.01, 0.01, 0.02, 1)
    nt.links.new(e.outputs[0], nt.nodes["Material Output"].inputs[0])
    m.use_backface_culling = True
    m.diffuse_color = (0.02, 0.02, 0.03, 1)
    return m


def add_outline(obj):
    mat = outline_material()
    if mat.name not in [m.name for m in obj.data.materials if m]:
        obj.data.materials.append(mat)
    m = obj.modifiers.new("Toon outline", "SOLIDIFY")
    m.thickness = -0.012
    m.use_flip_normals = True
    m.use_rim = False
    m.material_offset = [x.name if x else "" for x in obj.data.materials].index(mat.name)
    m.offset = 1.0


def swap_body_mesh(rig, body, variant):
    p = pack()
    rel = (p.get("meshes") or {}).get(variant)
    if not rel or not os.path.exists(path_in_pack(rel)):
        print(f"[FIH Flippy] the '{variant}' shape isn't in the pack: keeping the current one")
        return
    new = join(import_obj(rel), "tmp")
    for v in new.data.vertices:
        v.co.z += rig["fih_lift"]
    old = body.data
    mats = list(old.materials)
    body.data = new.data
    for m in mats:
        body.data.materials.append(m)
    bpy.data.objects.remove(new)
    bpy.data.meshes.remove(old)
    body.data.name = "Flippy Body"
    for p_ in body.data.polygons:
        p_.material_index = 0
    weights(body, 0.0, rig["fih_height"])
    body["fih_mesh"] = variant


CAPE_BONES = 3


def _bone_for_height(rig, z):
    h = rig["fih_height"]
    i = max(0, min(HEIGHT_BONES - 1, int(z / (h / HEIGHT_BONES))))
    return f"Spine {i + 1}"


def _edit(rig):
    """Edit mode on the rig, wherever this is called from (a button, a picker)."""
    ctx = bpy.context
    if ctx.object is not None and ctx.object.mode != "OBJECT" and ctx.object is not rig:
        bpy.ops.object.mode_set(mode="OBJECT")
    ctx.view_layer.objects.active = rig
    with ctx.temp_override(active_object=rig, object=rig, selected_objects=[rig], selected_editable_objects=[rig]):
        bpy.ops.object.mode_set(mode="EDIT")


def _object_mode(rig):
    with bpy.context.temp_override(active_object=rig, object=rig, selected_objects=[rig], selected_editable_objects=[rig]):
        bpy.ops.object.mode_set(mode="OBJECT")


def apply_item(rig, slot, iid):
    """Puts a worn item from the game on Flippy. One that moves in the game (capes, the wizard hat...) gets its own
    bone chain from the end it's held by (Cape 1-3 hang down, Hat 1-3 go up), under the spine bone it's attached to;
    anything else moves with the spine bone at its middle."""
    cfg = SLOTS[slot]
    prefix = cfg["bones"] + " "
    old = linked(rig, cfg["key"])
    if old is not None:
        mesh = old.data
        bpy.data.objects.remove(old)
        if mesh and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    rig[cfg["key"]] = ""
    keep_mode = rig.mode
    arm = rig.data
    if any(b.name.startswith(prefix) for b in arm.bones):
        _edit(rig)
        for eb in [eb for eb in arm.edit_bones if eb.name.startswith(prefix)]:
            arm.edit_bones.remove(eb)
        _object_mode(rig)
    it = item(slot, iid)
    if not it:
        return
    objs = import_obj(it["mesh"])
    if not objs:
        return
    textures = {x["object"]: x.get("texture", "") for x in it.get("parts", [])}
    for o in objs:
        o.data.materials.clear()
        tex = textures.get(o.name.split(".")[0], "")
        m = body_material(cfg["obj"] + " " + o.name)
        if tex:
            m.node_tree.nodes["skin"].image = load_image(tex)
            # see-through edges (the game alpha-tests capes, wings, hair...)
            nt = m.node_tree
            nt.links.new(nt.nodes["skin"].outputs["Alpha"], nt.nodes["Principled BSDF"].inputs["Alpha"])
            m.blend_method = "CLIP"
            m.shadow_method = "CLIP"
        m.use_backface_culling = False
        o.data.materials.append(m)
    obj = join_keep_materials(objs, cfg["obj"])
    # the game splits a mesh wherever its texture has a seam: weld those back, so cloth doesn't come apart there
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.0008)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    rig.users_collection[0].objects.link(obj)
    lift = rig["fih_lift"]
    for v in obj.data.vertices:
        v.co.z += lift
    obj.parent = rig
    obj["fih_slot"] = slot
    zs = [v.co.z for v in obj.data.vertices]
    top, bottom = max(zs), min(zs)
    if moves(slot, it) and top - bottom > 0.08:
        # what touches Flippy is what's held (the band round his head, a cape's collar); the rest swings
        near = touching(rig, obj)
        held = [v for v in obj.data.vertices if near[v.index] < 0.04]
        if len(held) < 3:  # nothing touching: hold the end on the attached side
            cut = top - (top - bottom) * 0.15 if cfg["pin"] == "top" else bottom + (top - bottom) * 0.15
            held = [v for v in obj.data.vertices if (v.co.z >= cut if cfg["pin"] == "top" else v.co.z <= cut)]
        a = sum((v.co for v in held), Vector()) / len(held)
        tip = max(obj.data.vertices, key=lambda v: (v.co - a).length).co.copy()
        axis = tip - a
        length = max(1e-4, axis.length)
        axis.normalize()
        parent = _bone_for_height(rig, max(0.01, min(a.z, rig["fih_height"] - 0.01)))
        _edit(rig)
        prev = None
        for i in range(CAPE_BONES):
            eb = arm.edit_bones.new(f"{prefix}{i + 1}")
            eb.head = a + axis * (length * i / CAPE_BONES)
            eb.tail = a + axis * (length * (i + 1) / CAPE_BONES)
            eb.parent = prev or arm.edit_bones[parent]
            eb.use_connect = prev is not None
            prev = eb
        _object_mode(rig)
        names = [f"{prefix}{i + 1}" for i in range(CAPE_BONES)]
        groups = [obj.vertex_groups.new(name=n) for n in names]
        step = length / CAPE_BONES
        held_ids = {v.index for v in held}
        for v in obj.data.vertices:
            d = max(0.0, (v.co - a).dot(axis))  # how far along, from the held part to the tip
            c0 = step * 0.5
            if v.index in held_ids or d <= c0:
                groups[0].add([v.index], 1.0, "REPLACE"); continue
            if d >= length - c0:
                groups[-1].add([v.index], 1.0, "REPLACE"); continue
            i = min(CAPE_BONES - 2, int((d - c0) // step))
            t = (d - c0 - step * i) / step
            t = t * t * (3 - 2 * t)
            groups[i].add([v.index], 1 - t, "REPLACE")
            groups[i + 1].add([v.index], t, "REPLACE")
        pin = obj.vertex_groups.new(name="Pin")  # for the cloth button: fully held where it touches him, fading out
        for v in obj.data.vertices:
            dist = near[v.index]
            along = max(0.0, (v.co - a).dot(axis)) / length
            w = max(1.0 if dist < 0.04 else max(0.0, 1.0 - (dist - 0.04) / 0.08), 1.0 if along < 0.06 else 0.0)
            if w > 0:
                pin.add([v.index], w, "REPLACE")
        w = bpy.data.objects.get("WGT Flippy Spine")
        for n in names:
            pb = rig.pose.bones[n]
            pb.custom_shape = w
            try:
                pb.color.palette = "THEME01" if slot == "back" else "THEME06"
                bc = arm.collections.get(cfg["bones"]) or arm.collections.new(cfg["bones"])
                bc.assign(arm.bones[n])
            except Exception:
                pass
            arm.bones[n].use_deform = True
    else:
        g = obj.vertex_groups.new(name=_bone_for_height(rig, min((top + bottom) / 2, rig["fih_height"] - 0.01)))
        g.add([v.index for v in obj.data.vertices], 1.0, "REPLACE")
    mod = obj.modifiers.new("Rig", "ARMATURE")
    mod.object = rig
    add_outline(obj)
    on_outline(rig.fih, bpy.context)
    rig[cfg["key"]] = obj
    if getattr(rig.fih, slot + "_cloth", False) and moves(slot, it):
        set_cloth(rig, slot, True)
    if keep_mode == "POSE":
        with bpy.context.temp_override(active_object=rig, object=rig):
            bpy.ops.object.mode_set(mode="POSE")


def touching(rig, obj):
    """How far each vertex of an item is from Flippy's body and screen (in the rest pose)."""
    from mathutils.bvhtree import BVHTree
    verts, polys = [], []
    for o in parts(rig):
        if o is None:
            continue
        base = len(verts)
        verts += [v.co.copy() for v in o.data.vertices]
        polys += [[base + i for i in p.vertices] for p in o.data.polygons]
    if not polys:
        return [1.0] * len(obj.data.vertices)
    tree = BVHTree.FromPolygons(verts, polys)
    out = []
    for v in obj.data.vertices:
        hit = tree.find_nearest(v.co)
        out.append(hit[3] if hit and hit[3] is not None else 1.0)
    # separate pieces (a trim, a ribbon...): measured from each piece's own closest point, so none is left loose
    parent = list(range(len(obj.data.vertices)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for e in obj.data.edges:
        a, b = find(e.vertices[0]), find(e.vertices[1])
        if a != b:
            parent[a] = b
    closest = {}
    for i, d in enumerate(out):
        r = find(i)
        closest[r] = min(closest.get(r, 9e9), d)
    return [max(0.0, d - closest[find(i)]) for i, d in enumerate(out)]


def apply_back(rig, bid):
    apply_item(rig, "back", bid)


def set_cloth(rig, slot, on):
    """The cloth button: a Cloth modifier after the rig (the Pin group holds the attached end), Flippy's body as a
    collider, the outline after the cloth so it follows. Press Play to simulate."""
    cfg = SLOTS[slot]
    obj = linked(rig, cfg["key"])
    if obj is None:
        return
    for m in [m for m in obj.modifiers if m.type == "CLOTH"]:
        obj.modifiers.remove(m)
    if not on or "Pin" not in obj.vertex_groups:
        return
    outline = obj.modifiers.get("Toon outline")
    keep = (outline.show_viewport, outline.thickness) if outline else None
    if outline:
        obj.modifiers.remove(outline)
    cl = obj.modifiers.new("Cloth", "CLOTH")
    st = cl.settings
    st.quality = 8
    hat = slot == "hat"
    st.mass = 0.25 if hat else 0.15
    st.air_damping = 1.5
    st.tension_stiffness = st.compression_stiffness = 40.0 if hat else 15.0
    st.shear_stiffness = 8.0 if hat else 4.0
    st.bending_stiffness = 12.0 if hat else 0.5
    st.use_internal_springs = False
    st.vertex_group_mass = "Pin"
    st.pin_stiffness = 5.0
    st.use_sewing_springs = False
    try:
        st.vertex_group_shrink = ""
    except Exception:
        pass
    cs = cl.collision_settings
    cs.use_collision = not hat  # a hat sits around his head: colliding with it would only throw the hat around
    cs.distance_min = 0.004
    cs.use_self_collision = False
    sc = bpy.context.scene
    cl.point_cache.frame_start = sc.frame_start
    cl.point_cache.frame_end = sc.frame_end
    if outline is not None:
        add_outline(obj)
        o = obj.modifiers.get("Toon outline")
        if o and keep:
            o.show_viewport = o.show_render = keep[0]
            o.thickness = keep[1]
    body, _ = parts(rig)
    if body is not None and not hat and not any(m.type == "COLLISION" for m in body.modifiers):
        # the collider goes before the outline shell, so the cape slides on the real body
        out = body.modifiers.get("Toon outline")
        keep_b = (out.show_viewport, out.thickness) if out else None
        if out:
            body.modifiers.remove(out)
        body.modifiers.new("Collision", "COLLISION")
        body.collision.thickness_outer = 0.004
        body.collision.cloth_friction = 2.0
        if keep_b:
            add_outline(body)
            o = body.modifiers.get("Toon outline")
            o.show_viewport = o.show_render = keep_b[0]
            o.thickness = keep_b[1]


def join_keep_materials(objs, name):
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    if len(objs) > 1:
        with bpy.context.temp_override(active_object=objs[0], selected_editable_objects=objs, selected_objects=objs):
            bpy.ops.object.join()
    o = objs[0]
    o.name = name
    o.data.name = name
    for poly in o.data.polygons:
        poly.use_smooth = True
    return o


def parts_all(rig):
    out = list(parts(rig))
    for cfg in SLOTS.values():
        b = linked(rig, cfg["key"])
        if b is not None:
            out.append(b)
    return out


class FIH_OT_add_flippy(bpy.types.Operator):
    bl_idname = "fih.add_flippy"
    bl_label = "Add rigged Flippy"
    bl_description = "Builds a rigged Flippy from your pack (Root, Body, a bendy spine, skins, faces and expressions)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        p = pack(context)
        if not p:
            self.report({"ERROR"}, "No pack found: start the game once with Body Accessories, or pick the folder")
            return {"CANCELLED"}
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        col = bpy.data.collections.new("Flippy")
        context.scene.collection.children.link(col)
        meshes = p.get("meshes", {})
        body = join(import_obj(meshes["standard"]), "Flippy Body")
        screen = join(import_obj(meshes["screen"]), "Flippy Screen")
        for o in (body, screen):
            for c in list(o.users_collection):
                c.objects.unlink(o)
            col.objects.link(o)
        # stand him on the ground
        zmin = min(min(v.co.z for v in o.data.vertices) for o in (body, screen))
        zmax = max(max(v.co.z for v in o.data.vertices) for o in (body, screen))
        for o in (body, screen):
            for v in o.data.vertices:
                v.co.z -= zmin
        height = zmax - zmin
        body["fih_mesh"] = "standard"

        # the rig
        arm = bpy.data.armatures.new("Flippy Rig")
        rig = bpy.data.objects.new("Flippy Rig", arm)
        col.objects.link(rig)
        rig["fih_flippy"] = 1
        rig["fih_body"], rig["fih_screen"] = body, screen
        rig["fih_lift"], rig["fih_height"] = -zmin, height
        arm.display_type = "STICK"
        rig.show_in_front = True
        context.view_layer.objects.active = rig
        for o in context.view_layer.objects:
            o.select_set(o is rig)
        bpy.ops.object.mode_set(mode="EDIT")
        eb = arm.edit_bones
        root = eb.new("Root")
        root.head, root.tail = (0, 0, 0), (0, 0.7, 0)
        bodyb = eb.new("Body")
        bodyb.head, bodyb.tail = (0, 0, height * 0.5), (0, 0, height * 0.5 + 0.35)
        bodyb.parent = root
        seg = height / HEIGHT_BONES
        prev = None
        for i in range(HEIGHT_BONES):
            b = eb.new(f"Spine {i + 1}")
            b.head, b.tail = (0, 0, seg * i), (0, 0, seg * (i + 1))
            b.parent = prev or bodyb
            b.use_connect = prev is not None
            prev = b
        for b in eb:
            b.roll = 0
        bpy.ops.object.mode_set(mode="POSE")
        # Body: squash and stretch keeps the volume
        pbody = rig.pose.bones["Body"]
        mv = pbody.constraints.new("MAINTAIN_VOLUME")
        mv.free_axis = "SAMEVOL_Y"
        mv.owner_space = "LOCAL"
        pbody["expression"] = 1
        ui = pbody.id_properties_ui("expression")
        ui.update(min=1, max=16, soft_min=1, soft_max=16, description="Which of the face's 16 expressions (keyframe it to animate the face)")
        # widgets
        wcol = bpy.data.collections.new("Flippy widgets")
        col.children.link(wcol)
        wcol.hide_viewport = True
        wcol.hide_render = True
        w_root = widget("WGT Flippy Root", 1.0, "XY")
        w_body = widget("WGT Flippy Body", 2.2)
        w_spine = widget("WGT Flippy Spine", 1.4)
        for w in (w_root, w_body, w_spine):
            if w.name not in wcol.objects:
                wcol.objects.link(w)
        rig.pose.bones["Root"].custom_shape = w_root
        pbody.custom_shape = w_body
        for i in range(HEIGHT_BONES):
            rig.pose.bones[f"Spine {i + 1}"].custom_shape = w_spine
        bpy.ops.object.mode_set(mode="OBJECT")
        for b in arm.bones:
            b.use_deform = b.name.startswith("Spine")
        # colours (bone collections show up nicely in the rig's data tab)
        try:
            cols = {"Controls": ["Root", "Body"], "Spine": [f"Spine {i + 1}" for i in range(HEIGHT_BONES)]}
            for cname, names in cols.items():
                bc = arm.collections.new(cname)
                for n in names:
                    bc.assign(arm.bones[n])
            for n, theme in (("Root", "THEME09"), ("Body", "THEME03"), *[(f"Spine {i + 1}", "THEME04") for i in range(HEIGHT_BONES)]):
                rig.pose.bones[n].color.palette = theme
        except Exception:  # older/newer API: colours are optional
            pass

        # skin the meshes
        for o in (body, screen):
            weights(o, 0.0, height)
            o.parent = rig
            mod = o.modifiers.new("Rig", "ARMATURE")
            mod.object = rig
        body.data.materials.append(body_material("Flippy Skin"))
        screen.data.materials.append(screen_material("Flippy Face", rig))
        add_outline(body)
        add_outline(screen)

        try:
            ensure_all_face_thumbs()
        except Exception as e:
            print("[FIH Flippy] face thumbnails:", e)
        # pickers: start on the game's defaults when there
        props = rig.fih
        covers = [c["id"] for c in p["covers"]]
        faces = [f["id"] for f in p["faces"]]
        props.cover = "Default" if "Default" in covers else covers[0]
        props.face = "Default" if "Default" in faces else faces[0]
        on_cover(props, context)
        on_face(props, context)
        on_outline(props, context)
        context.view_layer.objects.active = rig
        rig.select_set(True)
        self.report({"INFO"}, f"Flippy is here: {len(covers)} skins, {len(faces)} faces")
        return {"FINISHED"}


class FIH_OT_thumbnails(bpy.types.Operator):
    bl_idname = "fih.thumbnails"
    bl_label = "Make skin thumbnails"
    bl_description = "Renders a small picture of Flippy in every skin for the picker (takes a few seconds)"

    def execute(self, context):
        rig = rig_of(context.object)
        if not rig:
            self.report({"ERROR"}, "Select a Flippy first")
            return {"CANCELLED"}
        n = render_thumbnails(context, rig)
        ensure_all_face_thumbs()
        self.report({"INFO"}, f"{n} skin thumbnails made")
        return {"FINISHED"}


def render_thumbnails(context, rig):
    """A front three-quarter picture of Flippy in every skin, with Workbench (fast), cached in the pack's thumbs/."""
    sc = context.scene
    keep = (sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.filepath, sc.render.film_transparent, rig.fih.cover)
    cam_data = bpy.data.cameras.new("FIH thumb cam")
    cam = bpy.data.objects.new("FIH thumb cam", cam_data)
    sc.collection.objects.link(cam)
    h = rig["fih_height"]
    target = rig.matrix_world @ Vector((0, 0, h * 0.5))
    cam.location = target + Vector((1.3, -3.2, 0.5)) * (h / 2.05)
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam_data.lens = 50
    sc.camera = cam
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.color_type = "TEXTURE"
    sc.display.shading.light = "STUDIO"
    sc.render.resolution_x = sc.render.resolution_y = 160
    sc.render.film_transparent = True
    outlines = [o.modifiers.get("Toon outline") for o in parts(rig) if o is not None]
    outlines = [m for m in outlines if m is not None]
    keep_outline = [m.show_render for m in outlines]
    for m in outlines:
        m.show_render = False  # the outline shell would hide the skin in Workbench
    n = 0
    keep_back, keep_hat = rig.fih.back, rig.fih.hat
    try:
        for c in pack()["covers"]:
            rig.fih.cover = c["id"]
            sc.render.filepath = os.path.join(thumbs_dir(), "cover_" + c["id"] + ".png")
            bpy.ops.render.render(write_still=True)
            n += 1
        rig.fih.cover = keep[6]
        cam.location = target + Vector((1.6, 3.4, 0.6)) * (h / 2.05)  # back items: from behind
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        for b in pack().get("backs", []):
            rig.fih.back = b["id"]
            bo = linked(rig, "fih_back")
            m = bo.modifiers.get("Toon outline") if bo else None
            if m:
                m.show_render = False
            sc.render.filepath = os.path.join(thumbs_dir(), "back_" + b["id"] + ".png")
            bpy.ops.render.render(write_still=True)
            n += 1
        rig.fih.back = "NONE"
        top = rig.matrix_world @ Vector((0, 0, h * 0.85))  # hats: closer, from the front
        cam.location = top + Vector((1.1, -2.4, 0.7)) * (h / 2.05)
        cam.rotation_euler = (top - cam.location).to_track_quat("-Z", "Y").to_euler()
        for b in pack().get("hats", []):
            rig.fih.hat = b["id"]
            ho = linked(rig, "fih_hat")
            m = ho.modifiers.get("Toon outline") if ho else None
            if m:
                m.show_render = False
            sc.render.filepath = os.path.join(thumbs_dir(), "hat_" + b["id"] + ".png")
            bpy.ops.render.render(write_still=True)
            n += 1
    finally:
        try:
            rig.fih.back = keep_back
            rig.fih.hat = keep_hat
        except Exception:
            pass
        for m, k in zip(outlines, keep_outline):
            m.show_render = k
        bpy.data.objects.remove(cam)
        bpy.data.cameras.remove(cam_data)
        sc.camera, sc.render.engine, sc.render.resolution_x, sc.render.resolution_y, sc.render.filepath, sc.render.film_transparent, cover_id = keep
        rig.fih.cover = cover_id
    col = _previews["col"]
    for k in [k for k in col.keys() if k.startswith(("c:", "b:", "h:"))]:
        del col[k]
    _items["hats"].clear()
    _items["covers"].clear()
    _items["backs"].clear()
    return n


class FIH_OT_reload(bpy.types.Operator):
    bl_idname = "fih.reload_pack"
    bl_label = "Reload pack"
    bl_description = "Reads the pack folder again (after the game copied new skins)"

    def execute(self, context):
        _pack["folder"] = None
        _previews["col"].clear()
        pack(context)
        return {"FINISHED"}


# ---------------------------------------------------------------- the panel

class FIH_PT_flippy(bpy.types.Panel):
    bl_label = "Flippy"
    bl_idname = "FIH_PT_flippy"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Flippy"

    def draw(self, context):
        lay = self.layout
        p = pack(context)
        box = lay.box()
        box.prop(context.scene, "fih_pack_folder", text="Pack")
        if p:
            box.label(text=f"{len(p['covers'])} skins · {len(p['faces'])} faces", icon="CHECKMARK")
        else:
            box.label(text="No pack yet: start the game once with", icon="ERROR")
            box.label(text="Body Accessories installed (main menu)")
        row = box.row()
        row.operator("fih.reload_pack", icon="FILE_REFRESH")
        lay.operator("fih.add_flippy", icon="ARMATURE_DATA")
        rig = rig_of(context.object)
        if not rig or not p:
            return
        props = rig.fih
        lay.separator()
        lay.label(text="Skin")
        lay.template_icon_view(props, "cover", show_labels=True, scale=7.0, scale_popup=5.0)
        lay.prop(props, "cover", text="")
        lay.operator("fih.thumbnails", icon="RENDER_STILL")
        lay.separator()
        lay.label(text="Back (capes, wings...)")
        lay.template_icon_view(props, "back", show_labels=True, scale=6.0, scale_popup=5.0)
        lay.prop(props, "back", text="")
        if moves("back", item("back", props.back)):
            lay.prop(props, "back_cloth", icon="MOD_CLOTH")
        lay.separator()
        lay.label(text="Hat")
        lay.template_icon_view(props, "hat", show_labels=True, scale=6.0, scale_popup=5.0)
        lay.prop(props, "hat", text="")
        if moves("hat", item("hat", props.hat)):
            lay.prop(props, "hat_cloth", icon="MOD_CLOTH")
        lay.separator()
        lay.label(text="Face")
        lay.template_icon_view(props, "face", show_labels=True, scale=6.0, scale_popup=4.0)
        lay.prop(props, "face", text="")
        lay.label(text="Expression")
        lay.template_icon_view(props, "expression", show_labels=True, scale=5.0, scale_popup=4.0)
        pb = rig.pose.bones.get("Body")
        if pb is not None:
            lay.prop(pb, '["expression"]', text="Expression (keyframe me)")
        lay.separator()
        row = lay.row(align=True)
        row.prop(props, "outline")
        sub = row.row(align=True)
        sub.active = props.outline
        sub.prop(props, "outline_size", text="")
        lay.label(text="Pose: select the rig, Ctrl+Tab", icon="INFO")
        lay.label(text="Scale Body for squash & stretch")
        lay.label(text="Capes and moving hats: rotate their bones")
        lay.label(text="or tick Cloth physics and press Play")


classes = (FIH_FlippyProps, FIH_OT_add_flippy, FIH_OT_thumbnails, FIH_OT_reload, FIH_PT_flippy)


def register():
    _previews["col"] = bpy.utils.previews.new()
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Object.fih = PointerProperty(type=FIH_FlippyProps)
    bpy.types.Scene.fih_pack_folder = StringProperty(name="Pack folder", subtype="DIR_PATH", description="The FIHBlenderPack folder the game made (BepInEx\\config\\FIHBlenderPack)")


def unregister():
    del bpy.types.Scene.fih_pack_folder
    del bpy.types.Object.fih
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    bpy.utils.previews.remove(_previews["col"])


# ---------------------------------------------------------------- opened from the game

def _game_args():
    a = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return {k: a[a.index(k) + 1] for k in ("--pack", "--save") if k in a and a.index(k) + 1 < len(a)}


def _start_from_game(args):
    """Body Accessories' Rigged Flippy button: the pack is picked and a Flippy is put in the scene (only when there's none
    yet), then saved to --save, so the next time opens him as he was left. The sidebar opens on the Flippy tab."""
    sc = bpy.context.scene
    if args.get("--pack"):
        sc.fih_pack_folder = args["--pack"]
    if not any(o.get("fih_flippy") for o in bpy.data.objects):
        if not bpy.data.filepath:  # Blender's new-file scene: the default cube goes
            cube = bpy.data.objects.get("Cube")
            if cube is not None and cube.type == "MESH":
                bpy.data.objects.remove(cube)
        print("[FIH Flippy] add:", bpy.ops.fih.add_flippy())
        save = args.get("--save")
        if save and any(o.get("fih_flippy") for o in bpy.data.objects):
            os.makedirs(os.path.dirname(save), exist_ok=True)
            bpy.ops.wm.save_as_mainfile(filepath=save)
            print("[FIH Flippy] saved", save)
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type != "VIEW_3D":
                continue
            area.spaces.active.show_region_ui = True
            for region in area.regions:
                if region.type == "UI":
                    try:
                        region.active_panel_category = "Flippy"  # Blender 4.2+
                    except Exception:
                        pass


def _run_from_game():
    args = _game_args()
    if hasattr(bpy.types, "FIH_PT_flippy"):
        print("[FIH Flippy] the add-on is installed and on: using it")
    else:
        register()
    if not args:
        return
    if bpy.app.background:
        _start_from_game(args)
        return

    def later():
        # after Blender's window is up, with a 3D view as the context (the operators want one)
        try:
            win = bpy.context.window_manager.windows[0]
            area = next((a for a in win.screen.areas if a.type == "VIEW_3D"), None)
            with bpy.context.temp_override(window=win, area=area, screen=win.screen):
                _start_from_game(args)
        except Exception as e:
            print("[FIH Flippy] couldn't add Flippy:", e)
        return None

    bpy.app.timers.register(later, first_interval=0.3)


if __name__ == "__main__":
    _run_from_game()
