bl_info = {
    "name": "CS2 Workshop Exporter",
    "author": "CS2 Tools",
    "version": (1, 2, 0),
    "blender": (3, 6, 0),
    "location": "File > Export > CS2 Workshop (.fbx + .vmat)",
    "description": "Exports scene as FBX and generates .vmat files for CS2 Workshop",
    "category": "Import-Export",
}

import bpy
import os
import re
from bpy.props import StringProperty, BoolProperty, EnumProperty
from bpy_extras.io_utils import ExportHelper


# ─────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────

def sanitize_name(name: str) -> str:
    """Replace spaces / special chars that CS2 tools dislike."""
    return re.sub(r"[^\w\-]", "_", name).lower()


def find_texture_node(mat, socket_name: str):
    """Walk a node tree and return the first Image Texture node connected
    (directly or via a Normal Map node) to *socket_name* of the Principled BSDF."""
    if not mat or not mat.use_nodes:
        return None
    tree = mat.node_tree
    bsdf = next(
        (n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None
    )
    if not bsdf:
        return None
    socket = bsdf.inputs.get(socket_name)
    if not socket or not socket.links:
        return None
    from_node = socket.links[0].from_node
    if from_node.type == "TEX_IMAGE":
        return from_node
    # Handle Normal Map node in between
    if from_node.type == "NORMAL_MAP":
        color_in = from_node.inputs.get("Color")
        if color_in and color_in.links:
            candidate = color_in.links[0].from_node
            if candidate.type == "TEX_IMAGE":
                return candidate
    return None


def image_basename(img) -> str | None:
    """Return the filename of a Blender image (packed or on-disk)."""
    if img is None:
        return None
    if img.filepath:
        return os.path.basename(bpy.path.abspath(img.filepath))
    # Packed image – use the image name, guess extension
    name = img.name
    if "." not in name:
        name += ".png"
    return name


def guess_roughness_path(base_path: str) -> str | None:
    """If a roughness image isn't wired, try to find one on disk by convention."""
    if not base_path:
        return None
    d = os.path.dirname(base_path)
    stem = re.sub(
        r"(_albedo|_color|_diffuse|_basecolor|_col)$",
        "",
        os.path.splitext(os.path.basename(base_path))[0],
        flags=re.IGNORECASE,
    )
    for suffix in ("_roughness", "_rough", "_glossiness"):
        for ext in (".png", ".tga", ".jpg"):
            candidate = os.path.join(d, stem + suffix + ext)
            if os.path.isfile(candidate):
                return candidate
    return None


# ─────────────────────────────────────────────
#  .vmat writer
# ─────────────────────────────────────────────

VMAT_TEMPLATE = """\
// THIS FILE IS AUTO-GENERATED
Layer0
{{
\tshader "csgo_complex.vfx"
\t//---- Ambient Occlusion ----
\tTextureAmbientOcclusion "materials/default/default_ao.tga"
\t//---- Color ----
\tg_flModelTintAmount "1.000"
\tg_flTexCoordRotation "0.000"
\tg_nScaleTexCoordUByModelScaleAxis "0" // None
\tg_nScaleTexCoordVByModelScaleAxis "0" // None
\tg_vColorTint "[1.000000 1.000000 1.000000 0.000000]"
\tg_vTexCoordCenter "[0.500 0.500]"
\tg_vTexCoordOffset "[0.000 0.000]"
\tg_vTexCoordScale "[1.000 1.000]"
\tg_vTexCoordScrollSpeed "[0.000 0.000]"
\tTextureColor "{albedo}"
\t//---- Fog ----
\tg_bFogEnabled "1"
\t//---- Lighting ----
\tg_flMetalness "{metalness:.3f}"
\tTextureRoughness "{roughness}"
\t//---- Normal Map ----
\tTextureNormal "{normal}"
\t//---- Texture Address Mode ----
\tg_nTextureAddressModeU "0" // Wrap
\tg_nTextureAddressModeV "0" // Wrap
}}
"""

DEFAULT_COLOR    = "materials/default/default_color.tga"
DEFAULT_ROUGH = "materials/default/default_rough.tga"
DEFAULT_NORMAL    = "materials/default/default_normal.tga"


def build_vmat(mat, textures_rel_prefix: str = "textures/") -> str:
    """
    Build .vmat text for a Blender material.
    textures_rel_prefix is the path prefix written into the vmat  
    (e.g. "textures/" → "textures/my_albedo.png").
    """
    def tex_path(socket: str, fallback: str):
        node = find_texture_node(mat, socket)
        if node and node.image:
            fname = image_basename(node.image)
            if fname:
                return textures_rel_prefix + fname
        return fallback

    albedo    = tex_path("Base Color", DEFAULT_COLOR)
    roughness = tex_path("Roughness",  DEFAULT_ROUGH)
    normal    = tex_path("Normal",     DEFAULT_NORMAL)

    # Metalness scalar fallback
    metalness = 0.0
    if mat and mat.use_nodes:
        bsdf = next(
            (n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None
        )
        if bsdf:
            sock = bsdf.inputs.get("Metallic")
            if sock and not sock.links:
                metalness = sock.default_value

    return VMAT_TEMPLATE.format(
        albedo=albedo,
        roughness=roughness,
        normal=normal,
        metalness=metalness,
    )


# ─────────────────────────────────────────────
#  Texture copying helper
# ─────────────────────────────────────────────

def collect_material_images(mat):
    """Return all Image Texture nodes in a material's node tree."""
    images = []
    if not mat or not mat.use_nodes:
        return images
    for node in mat.node_tree.nodes:
        if node.type == "TEX_IMAGE" and node.image:
            images.append(node.image)
    return images


def export_textures(mat, textures_dir: str):
    """Save / copy all textures used by *mat* into textures_dir."""
    os.makedirs(textures_dir, exist_ok=True)
    for img in collect_material_images(mat):
        fname = image_basename(img)
        if not fname:
            continue
        dest = os.path.join(textures_dir, fname)
        if os.path.isfile(dest):
            continue  # already there

        if img.packed_file:
            # Packed → save directly
            old_path = img.filepath_raw
            img.filepath_raw = dest
            img.save()
            img.filepath_raw = old_path
        elif img.filepath:
            src = bpy.path.abspath(img.filepath)
            if os.path.isfile(src):
                import shutil
                shutil.copy2(src, dest)


# ─────────────────────────────────────────────
#  Main export function
# ─────────────────────────────────────────────

def do_export(context, filepath: str, export_fbx: bool, copy_textures: bool):
    """
    filepath  – path to the output .fbx (vmats sit next to it).
    The layout produced:
        <filepath>.fbx
        materials/
            mat_name.vmat
            ...
        textures/
            albedo.png
            ...
    """
    base_dir   = os.path.dirname(filepath)
    mat_dir    = os.path.join(base_dir, "materials")
    tex_dir    = os.path.join(base_dir, "textures")

    os.makedirs(mat_dir, exist_ok=True)

    # ── Collect unique materials used in the scene ──────────────────────────
    used_materials = set()
    for obj in context.scene.objects:
        if obj.type == "MESH":
            for slot in obj.material_slots:
                if slot.material:
                    used_materials.add(slot.material)

    if not used_materials:
        return {"WARNING"}, "No materials found on mesh objects."

    # ── Remap material names → prepend "materials/" if needed ───────────────
    for mat in used_materials:
        if not mat.name.startswith("materials/"):
            mat.name = "materials/" + mat.name

    # ── Write .vmat files + optionally copy textures ─────────────────────────
    vmat_count = 0
    for mat in used_materials:
        # vmat filename uses only the base name (no "materials/" prefix)
        base_mat_name = mat.name[len("materials/"):] if mat.name.startswith("materials/") else mat.name
        safe_name     = sanitize_name(base_mat_name)
        vmat_path     = os.path.join(mat_dir, safe_name + ".vmat")

        vmat_text = build_vmat(mat, textures_rel_prefix="textures/")
        with open(vmat_path, "w", encoding="utf-8") as f:
            f.write(vmat_text)
        vmat_count += 1

        if copy_textures:
            export_textures(mat, tex_dir)

    # ── FBX export ───────────────────────────────────────────────────────────
    if export_fbx:
        bpy.ops.export_scene.fbx(
            filepath=filepath,
            use_selection=False,
            apply_scale_options="FBX_SCALE_ALL",
            axis_forward="-Z",
            axis_up="Y",
            bake_space_transform=True,
            use_mesh_modifiers=True,
            use_tspace=True,
            path_mode="RELATIVE",
            embed_textures=False,
            add_leaf_bones=False,
        )

    msg = f"Exported {vmat_count} .vmat file(s)"
    if export_fbx:
        msg += " + FBX"
    return {"FINISHED"}, msg


# ─────────────────────────────────────────────
#  Operator
# ─────────────────────────────────────────────

class CS2_OT_ExportWorkshop(bpy.types.Operator, ExportHelper):
    """Export scene for CS2 Workshop (FBX + .vmat files)"""
    bl_idname  = "export_scene.cs2_workshop"
    bl_label   = "CS2 Workshop (.fbx + .vmat)"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".fbx"
    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})

    export_fbx: BoolProperty(
        name="Export FBX",
        description="Write the .fbx model file alongside the vmats",
        default=True,
    )
    copy_textures: BoolProperty(
        name="Copy Textures",
        description="Copy / save all textures into a textures/ sub-folder next to the FBX",
        default=True,
    )

    def execute(self, context):
        result, msg = do_export(
            context,
            filepath=self.filepath,
            export_fbx=self.export_fbx,
            copy_textures=self.copy_textures,
        )
        self.report(result, msg)
        return result

    def draw(self, context):
        layout = self.layout
        layout.label(text="CS2 Workshop Options", icon="EXPORT")
        layout.prop(self, "export_fbx")
        layout.prop(self, "copy_textures")


# ─────────────────────────────────────────────
#  Panel (sidebar shortcut)
# ─────────────────────────────────────────────

class CS2_PT_ExportPanel(bpy.types.Panel):
    bl_label      = "CS2 Workshop Export"
    bl_idname     = "CS2_PT_export_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category   = "CS2"

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.label(text="Quick Export", icon="EXPORT")
        col.operator(
            "export_scene.cs2_workshop",
            text="Export to Workshop Folder",
            icon="WORLD",
        )
        col.separator()
        col.label(text="Materials in scene:", icon="MATERIAL")
        used = 0
        for obj in context.scene.objects:
            if obj.type == "MESH":
                for slot in obj.material_slots:
                    if slot.material:
                        used += 1
        col.label(text=f"  {used} material slot(s) found")


# ─────────────────────────────────────────────
#  Menu integration
# ─────────────────────────────────────────────

def menu_func_export(self, context):
    self.layout.operator(
        CS2_OT_ExportWorkshop.bl_idname,
        text="CS2 Workshop (.fbx + .vmat)",
        icon="WORLD",
    )


# ─────────────────────────────────────────────
#  Register / Unregister
# ─────────────────────────────────────────────

_classes = (
    CS2_OT_ExportWorkshop,
    CS2_PT_ExportPanel,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_export.append(menu_func_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()