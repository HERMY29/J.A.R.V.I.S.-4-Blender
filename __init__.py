bl_info = {
    "name": "JARVIS",
    "author": "Hermy",
    "version": (1, 0, 1),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > JARVIS",
    "description": "Herramientas de nombres, edición, organización y exportación por lotes.",
    "category": "3D View",
}

import os
import re
import shutil

import bmesh
import bpy
import mathutils
from mathutils import Matrix, Vector
from bpy_extras.io_utils import ExportHelper
import io_scene_fbx
from io_scene_fbx import ExportFBX

from . import updater

# ------------------------------------------------------------------------
# FUNCIONES AUXILIARES
# ------------------------------------------------------------------------
def get_outliner_selection(context):
    items = []
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'OUTLINER':
                for region in area.regions:
                    if region.type == 'WINDOW':
                        if hasattr(context, "temp_override"):
                            with context.temp_override(window=window, area=area, region=region):
                                ids = getattr(context, "selected_ids", [])
                                if ids:
                                    for item in ids:
                                        items.append(item)
    return list(set(items))


# Prefijo -> color predeterminado de la colección
PREFIX_COLORS = {
    "BLK_": 'COLOR_01',  # rojo
    "HP_": 'COLOR_02',   # naranja
    "LP_": 'COLOR_03',   # amarillo
    "UV_": 'COLOR_03',   # verde
    "UN_": 'COLOR_08',   # café
    "TEX_": 'COLOR_05',  # azul
    "REF_": 'COLOR_07',  # rosa
}
CUSTOM_KEY = "jarvis_prefix"  # recuerda el prefijo personalizado de cada elemento


def split_prefix(name, custom=""):
    """Separa el prefijo (personalizado o fijo) del resto del nombre."""
    for prefix in (custom,) + tuple(PREFIX_COLORS):
        if prefix and name.startswith(prefix):
            return prefix, name[len(prefix):]
    return "", name


# ------------------------------------------------------------------------
# COLORES DE COLECCIÓN
# ------------------------------------------------------------------------
# Blender solo admite estos colores fijos para las colecciones
COLOR_ITEMS = [('NONE', "Sin color", "", 'OUTLINER_COLLECTION', 0)] + [
    (f'COLOR_0{i}', label, "", f'COLLECTION_COLOR_0{i}', i)
    for i, label in enumerate(("Rojo", "Naranja", "Amarillo", "Verde", "Azul",
                               "Violeta", "Rosa", "Café"), start=1)
]


def _save_settings(self, context):
    context.preferences.is_dirty = True


def _color_property(prefix):
    return bpy.props.EnumProperty(
        name=prefix, items=COLOR_ITEMS, default=PREFIX_COLORS[prefix], update=_save_settings)


class JarvisSettings:
    use_colors: bpy.props.BoolProperty(
        name="Colorear colecciones", description="Los prefijos pintan las colecciones",
        default=True, update=_save_settings)


for _prefix in PREFIX_COLORS:
    JarvisSettings.__annotations__["color_" + _prefix] = _color_property(_prefix)
JarvisSettings.__annotations__["color_custom"] = bpy.props.EnumProperty(
    name="Personalizado", items=COLOR_ITEMS, default='NONE', update=_save_settings)


class JARVIS_Preferences(JarvisSettings, bpy.types.AddonPreferences):
    bl_idname = __package__ or __name__
    __annotations__ = dict(JarvisSettings.__annotations__)

    auto_check_updates: bpy.props.BoolProperty(
        name="Comprobar actualizaciones al iniciar",
        description="Busca automáticamente si hay una nueva versión de JARVIS en GitHub",
        default=True,
        update=_save_settings,
    )
    skipped_version: bpy.props.StringProperty(
        name="Versión omitida",
        default="",
    )

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text="Actualizaciones", icon='IMPORT')
        box.prop(self, "auto_check_updates")
        box.operator("jarvis.check_updates", icon='FILE_REFRESH')
        draw_color_settings(layout, self)


class JARVIS_SessionSettings(JarvisSettings, bpy.types.PropertyGroup):
    """Respaldo para cuando el script se ejecuta desde el Text Editor."""
    __annotations__ = dict(JarvisSettings.__annotations__)


def get_settings(context):
    key = __package__ or __name__
    addon = context.preferences.addons.get(key)
    if addon and addon.preferences:
        return addon.preferences
    return context.window_manager.jarvis_settings


def draw_color_settings(layout, settings):
    layout.use_property_split = True
    layout.use_property_decorate = False
    for prefix in PREFIX_COLORS:
        layout.prop(settings, "color_" + prefix)
    layout.prop(settings, "color_custom")
    layout.operator("jarvis.reset_colors", icon='LOOP_BACK')


class JARVIS_OT_color_settings(bpy.types.Operator):
    bl_idname = "jarvis.color_settings"
    bl_label = "Colores de prefijos"
    bl_description = "Elegir el color de cada prefijo"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=260)

    def draw(self, context):
        self.layout.label(text="Colores de prefijos")
        draw_color_settings(self.layout, get_settings(context))

    def execute(self, context):
        return {'FINISHED'}


class JARVIS_OT_reset_colors(bpy.types.Operator):
    bl_idname = "jarvis.reset_colors"
    bl_label = "Restaurar colores"
    bl_description = "Vuelve a los colores predeterminados"

    def execute(self, context):
        settings = get_settings(context)
        for prefix in PREFIX_COLORS:
            settings.property_unset("color_" + prefix)
        settings.property_unset("color_custom")
        _save_settings(self, context)
        return {'FINISHED'}


# ------------------------------------------------------------------------
# OPERADORES: NOMBRES
# ------------------------------------------------------------------------
def apply_prefix(context, elementos, new_prefix, custom=False):
    """Cambia el prefijo de cada elemento y, si es una colección, su color."""
    settings = get_settings(context)
    for item in elementos:
        old_prefix, base = split_prefix(item.name, item.get(CUSTOM_KEY, ""))
        # Evita duplicar un prefijo que ya se haya escrito a mano
        if new_prefix and base.startswith(new_prefix):
            base = base[len(new_prefix):]
        item.name = new_prefix + base

        if custom:
            item[CUSTOM_KEY] = new_prefix
        elif CUSTOM_KEY in item:
            del item[CUSTOM_KEY]

        if settings.use_colors and isinstance(item, bpy.types.Collection):
            if new_prefix:
                key = "color_custom" if custom else "color_" + new_prefix
                item.color_tag = getattr(settings, key)
            elif old_prefix:
                item.color_tag = 'NONE'


class JARVIS_OT_manage_prefixes(bpy.types.Operator):
    bl_idname = "jarvis.manage_prefixes"
    bl_label = "Gestionar Prefijos"
    bl_description = "Añade, modifica o borra prefijos de los elementos seleccionados"
    bl_options = {'REGISTER', 'UNDO'}

    prefix: bpy.props.StringProperty()

    def execute(self, context):
        elementos = list(context.selected_objects)

        outliner_items = get_outliner_selection(context)
        for item in outliner_items:
            if hasattr(item, "name") and item not in elementos:
                elementos.append(item)

        if not elementos:
            self.report({'WARNING'}, "No hay objetos o colecciones seleccionadas")
            return {'CANCELLED'}

        new_prefix = "" if self.prefix == "REMOVE" else self.prefix
        apply_prefix(context, elementos, new_prefix)

        self.report({'INFO'}, f"Prefijos actualizados en {len(elementos)} elementos")
        return {'FINISHED'}


class JARVIS_OT_custom_prefix(bpy.types.Operator):
    bl_idname = "jarvis.custom_prefix"
    bl_label = "Prefijo personalizado"
    bl_description = "Escribe tu propio prefijo y aplícalo a la selección"
    bl_options = {'REGISTER', 'UNDO'}

    prefix: bpy.props.StringProperty(name="Prefijo")
    add_underscore: bpy.props.BoolProperty(name="Añadir _ al final", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def draw(self, context):
        layout = self.layout
        layout.activate_init = True
        layout.prop(self, "prefix")
        layout.prop(self, "add_underscore")
        layout.prop(get_settings(context), "color_custom", text="Color")

    def execute(self, context):
        new_prefix = self.prefix.strip()
        if not new_prefix:
            self.report({'WARNING'}, "Escribe un prefijo")
            return {'CANCELLED'}
        if self.add_underscore and not new_prefix.endswith("_"):
            new_prefix += "_"

        elementos = list(context.selected_objects)
        for item in get_outliner_selection(context):
            if hasattr(item, "name") and item not in elementos:
                elementos.append(item)
        if not elementos:
            self.report({'WARNING'}, "No hay objetos o colecciones seleccionadas")
            return {'CANCELLED'}

        apply_prefix(context, elementos, new_prefix, custom=True)
        self.report({'INFO'}, f"'{new_prefix}' aplicado en {len(elementos)} elementos")
        return {'FINISHED'}


class JARVIS_OT_format_text(bpy.types.Operator):
    bl_idname = "jarvis.format_text"
    bl_label = "Dar Formato"
    bl_description = "Quita espacios y capitaliza primera letra sin arruinar mayúsculas existentes"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        elementos = list(context.selected_objects)

        outliner_items = get_outliner_selection(context)
        for item in outliner_items:
            if hasattr(item, "name") and item not in elementos:
                elementos.append(item)

        if not elementos:
            self.report({'WARNING'}, "No hay objetos o colecciones seleccionadas")
            return {'CANCELLED'}

        for item in elementos:
            clean_name = re.sub(r'(?:\.\d+)+$', '', item.name)
            prefix, clean_name = split_prefix(clean_name, item.get(CUSTOM_KEY, ""))

            palabras = clean_name.split(" ")
            clean_name = "".join([w[0].upper() + w[1:] for w in palabras if w])

            item.name = prefix + clean_name

        self.report({'INFO'}, f"Formato aplicado a {len(elementos)} elementos")
        return {'FINISHED'}


class JARVIS_OT_strip_suffixes(bpy.types.Operator):
    bl_idname = "jarvis.strip_suffixes"
    bl_label = "Limpiar Sufijos"
    bl_description = "Borra números, puntos y espacios al final del nombre en objetos y colecciones"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        elementos = list(context.selected_objects)

        outliner_items = get_outliner_selection(context)
        for item in outliner_items:
            if hasattr(item, "name") and item not in elementos:
                elementos.append(item)

        if not elementos:
            self.report({'WARNING'}, "No hay objetos o colecciones seleccionadas")
            return {'CANCELLED'}

        for item in elementos:
            nuevo_nombre = re.sub(r'[\.\s\d]+$', '', item.name)
            if nuevo_nombre:
                item.name = nuevo_nombre

        self.report({'INFO'}, f"Sufijos borrados en {len(elementos)} elementos")
        return {'FINISHED'}


class JARVIS_OT_rename_from_active(bpy.types.Operator):
    bl_idname = "jarvis.rename_from_active"
    bl_label = "Nombrar como Activo"
    bl_description = "Renombra los objetos seleccionados tomando como base el nombre del objeto activo"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        active_obj = context.active_object
        selected_objs = context.selected_objects

        if not active_obj or active_obj not in selected_objs:
            self.report({'WARNING'}, "Debes tener un objeto activo seleccionado")
            return {'CANCELLED'}

        if len(selected_objs) < 2:
            self.report({'WARNING'}, "Selecciona al menos dos objetos")
            return {'CANCELLED'}

        base_name = active_obj.name

        for obj in selected_objs:
            if obj != active_obj:
                obj.name = base_name

        self.report({'INFO'}, f"Objetos renombrados en base a '{base_name}'")
        return {'FINISHED'}


# ------------------------------------------------------------------------
# OPERADORES: EDICIÓN
# ------------------------------------------------------------------------
class JARVIS_OT_pivot_to_bottom(bpy.types.Operator):
    bl_idname = "jarvis.pivot_to_bottom"
    bl_label = "Origen a la Base"
    bl_description = "Mueve el origen a la parte inferior del objeto (eje Z), manteniendo X e Y"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        selected_objs = context.selected_objects.copy()
        if not selected_objs:
            self.report({'WARNING'}, "Selecciona al menos un objeto")
            return {'CANCELLED'}

        saved_cursor = context.scene.cursor.location.copy()

        for obj in selected_objs:
            if obj.type not in {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}:
                continue

            bbox_corners = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
            min_z = min(corner.z for corner in bbox_corners)

            context.scene.cursor.location = (obj.location.x, obj.location.y, min_z)

            bpy.ops.object.select_all(action='DESELECT')
            obj.select_set(True)
            context.view_layer.objects.active = obj

            bpy.ops.object.origin_set(type='ORIGIN_CURSOR')

        for obj in selected_objs:
            obj.select_set(True)
        context.scene.cursor.location = saved_cursor

        self.report({'INFO'}, f"Origen ajustado a la base en {len(selected_objs)} objetos")
        return {'FINISHED'}


class JARVIS_OT_pivot_to_selection(bpy.types.Operator):
    bl_idname = "jarvis.pivot_to_selection"
    bl_label = "Origen a Selección"
    bl_description = "Coloca el origen en el centro de la geometría seleccionada en Modo Edición"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if context.mode != 'EDIT_MESH':
            self.report({'WARNING'}, "Debes estar en Modo Edición y tener una selección")
            return {'CANCELLED'}

        saved_cursor = context.scene.cursor.location.copy()

        try:
            bpy.ops.view3d.snap_cursor_to_selected()
            bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.object.origin_set(type='ORIGIN_CURSOR')
        finally:
            context.scene.cursor.location = saved_cursor
            bpy.ops.object.mode_set(mode='EDIT')

        self.report({'INFO'}, "Origen reubicado en la selección")
        return {'FINISHED'}


class JARVIS_OT_select_by_z_height(bpy.types.Operator):
    bl_idname = "jarvis.select_by_z_height"
    bl_label = "Seleccionar por Altura"
    bl_description = "Selecciona toda la geometría o puntos de curva que compartan la misma altura Z (Requiere Modo Edición)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode in {'EDIT_MESH', 'EDIT_CURVE'}

    def execute(self, context):
        obj = context.edit_object
        tolerance = 0.0001

        if obj.type == 'MESH':
            me = obj.data
            bm = bmesh.from_edit_mesh(me)
            mode = context.tool_settings.mesh_select_mode

            if mode[2]:
                selected = [f for f in bm.faces if f.select]
                if not selected:
                    self.report({'WARNING'}, "Selecciona al menos una cara")
                    return {'CANCELLED'}
                target_zs = [f.calc_center_median().z for f in selected]
                for f in bm.faces:
                    for tz in target_zs:
                        if abs(f.calc_center_median().z - tz) < tolerance:
                            f.select = True
                            break
            elif mode[1]:
                selected = [e for e in bm.edges if e.select]
                if not selected:
                    self.report({'WARNING'}, "Selecciona al menos una arista")
                    return {'CANCELLED'}
                def calc_edge_z(edge):
                    return sum((v.co.z for v in edge.verts)) / 2.0
                target_zs = [calc_edge_z(e) for e in selected]
                for e in bm.edges:
                    for tz in target_zs:
                        if abs(calc_edge_z(e) - tz) < tolerance:
                            e.select = True
                            break
            else:
                selected = [v for v in bm.verts if v.select]
                if not selected:
                    self.report({'WARNING'}, "Selecciona al menos un vértice")
                    return {'CANCELLED'}
                target_zs = [v.co.z for v in selected]
                for v in bm.verts:
                    for tz in target_zs:
                        if abs(v.co.z - tz) < tolerance:
                            v.select = True
                            break
            bmesh.update_edit_mesh(me)

        elif obj.type == 'CURVE':
            curve = obj.data
            target_zs = []

            for spline in curve.splines:
                if spline.type == 'BEZIER':
                    for bp in spline.bezier_points:
                        if bp.select_control_point:
                            target_zs.append(bp.co.z)
                else:
                    for p in spline.points:
                        if p.select:
                            target_zs.append(p.co.z)

            if not target_zs:
                self.report({'WARNING'}, "Selecciona al menos un punto de la curva")
                return {'CANCELLED'}

            for spline in curve.splines:
                if spline.type == 'BEZIER':
                    for bp in spline.bezier_points:
                        for tz in target_zs:
                            if abs(bp.co.z - tz) < tolerance:
                                bp.select_control_point = True
                                bp.select_left_handle = True
                                bp.select_right_handle = True
                                break
                else:
                    for p in spline.points:
                        for tz in target_zs:
                            if abs(p.co.z - tz) < tolerance:
                                p.select = True
                                break

        self.report({'INFO'}, "Se ha seleccionado toda la geometría/puntos a la misma altura")
        return {'FINISHED'}


class JARVIS_OT_overwrite_transform_orientation(bpy.types.Operator):
    bl_idname = "jarvis.overwrite_transform_orientation"
    bl_label = "Nueva orientación"
    bl_description = "Crea y sobrescribe una orientación personalizada basada en la selección actual"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            bpy.ops.transform.create_orientation(name="Custom Orientation", use=True, overwrite=True)
            self.report({'INFO'}, "Orientación personalizada creada/sobrescrita")
            return {'FINISHED'}
        except Exception:
            self.report({'WARNING'}, "Selecciona una arista, vértice o cara en Modo Edición")
            return {'CANCELLED'}


class JARVIS_OT_plane_to_reference_image(bpy.types.Operator):
    bl_idname = "jarvis.plane_to_reference_image"
    bl_label = "Convertir Plano a Referencia"
    bl_description = (
        "Reemplaza los planos seleccionados con textura por Reference Images del "
        "mismo tamaño y posición"
    )
    bl_options = {'REGISTER', 'UNDO'}

    use_alpha: bpy.props.BoolProperty(name="Usar Opacidad", default=True)
    alpha_value: bpy.props.FloatProperty(
        name="Opacidad", default=0.75, min=0.0, max=1.0
    )

    def _find_image_in_material(self, obj):
        for slot in obj.material_slots:
            mat = slot.material
            if not mat or not mat.use_nodes or not mat.node_tree:
                continue
            active_node = mat.node_tree.nodes.active
            if active_node and active_node.type == 'TEX_IMAGE' and active_node.image:
                return active_node.image
            for node in mat.node_tree.nodes:
                if node.type == 'TEX_IMAGE' and node.image:
                    return node.image
        return None

    def _convert_single_plane(self, context, obj):
        img = self._find_image_in_material(obj)
        if not img:
            return None

        mesh = obj.data
        if len(mesh.vertices) < 3:
            return None

        mat_w = obj.matrix_world
        original_name = obj.name
        original_collections = list(obj.users_collection)

        bb_local = [Vector(c) for c in obj.bound_box]
        min_l = Vector((
            min(v.x for v in bb_local),
            min(v.y for v in bb_local),
            min(v.z for v in bb_local),
        ))
        max_l = Vector((
            max(v.x for v in bb_local),
            max(v.y for v in bb_local),
            max(v.z for v in bb_local),
        ))
        local_center = (min_l + max_l) * 0.5
        world_center = mat_w @ local_center

        rot_only = mat_w.to_3x3().normalized()
        scale_vec = mat_w.to_scale()

        size_x = (max_l.x - min_l.x) * abs(scale_vec.x)
        size_y = (max_l.y - min_l.y) * abs(scale_vec.y)
        size_z = (max_l.z - min_l.z) * abs(scale_vec.z)

        axes = [
            ('X', size_x, Vector((1.0, 0.0, 0.0))),
            ('Y', size_y, Vector((0.0, 1.0, 0.0))),
            ('Z', size_z, Vector((0.0, 0.0, 1.0))),
        ]
        axes_by_size = sorted(axes, key=lambda item: item[1])
        normal_axis = axes_by_size[0]

        if normal_axis[0] == 'Z':
            width_world = size_x
            height_world = size_y
            rot_matrix = rot_only
        elif normal_axis[0] == 'Y':
            width_world = size_x
            height_world = size_z
            x_dir = (rot_only @ Vector((1.0, 0.0, 0.0))).normalized()
            y_dir = (rot_only @ Vector((0.0, 0.0, 1.0))).normalized()
            z_dir = x_dir.cross(y_dir).normalized()
            rot_matrix = Matrix((x_dir, y_dir, z_dir)).transposed()
        else:
            width_world = size_y
            height_world = size_z
            x_dir = (rot_only @ Vector((0.0, 1.0, 0.0))).normalized()
            y_dir = (rot_only @ Vector((0.0, 0.0, 1.0))).normalized()
            z_dir = x_dir.cross(y_dir).normalized()
            rot_matrix = Matrix((x_dir, y_dir, z_dir)).transposed()

        if width_world <= 1e-6 or height_world <= 1e-6:
            return None

        if mesh.uv_layers.active and len(mesh.polygons) > 0:
            poly = max(mesh.polygons, key=lambda p: p.area)
            uv_data = mesh.uv_layers.active.data
            if len(poly.loop_indices) >= 3:
                l0, l1 = poly.loop_indices[0], poly.loop_indices[1]
                v0 = mesh.vertices[mesh.loops[l0].vertex_index].co
                v1 = mesh.vertices[mesh.loops[l1].vertex_index].co
                uv0 = uv_data[l0].uv
                uv1 = uv_data[l1].uv
                d_local = v1 - v0
                duv = uv1 - uv0
                if abs(d_local.x) > abs(d_local.y) and abs(duv.y) > abs(duv.x):
                    width_world, height_world = height_world, width_world
                    rot_matrix = rot_matrix @ Matrix.Rotation(1.57079632679, 3, 'Z')

        empty = bpy.data.objects.new(name=f"{original_name}_REF", object_data=None)
        empty.empty_display_type = 'IMAGE'
        empty.data = img

        if original_collections:
            for col in original_collections:
                col.objects.link(empty)
        else:
            context.scene.collection.objects.link(empty)

        empty.location = world_center
        empty.rotation_euler = rot_matrix.to_euler()
        empty.empty_image_offset = (-0.5, -0.5)
        empty.empty_display_size = 1.0

        img_w, img_h = img.size
        if img_w > 0 and img_h > 0:
            if img_w >= img_h:
                base_w = 1.0
                base_h = img_h / img_w
            else:
                base_w = img_w / img_h
                base_h = 1.0
        else:
            base_w = 1.0
            base_h = 1.0

        empty.scale = (width_world / base_w, height_world / base_h, 1.0)
        empty.use_empty_image_alpha = self.use_alpha
        empty.color[3] = self.alpha_value

        bpy.data.objects.remove(obj, do_unlink=True)
        empty.name = original_name
        return empty

    def execute(self, context):
        selected_meshes = [
            o for o in context.selected_objects if o.type == 'MESH'
        ]
        if not selected_meshes:
            self.report(
                {'ERROR'},
                "Selecciona uno o más planos con textura en Object Mode.",
            )
            return {'CANCELLED'}

        created = []
        for obj in selected_meshes:
            res = self._convert_single_plane(context, obj)
            if res is not None:
                created.append(res)

        if not created:
            self.report(
                {'ERROR'},
                "Ninguno de los objetos seleccionados tenía una Image Texture válida.",
            )
            return {'CANCELLED'}

        bpy.ops.object.select_all(action='DESELECT')
        for emp in created:
            emp.select_set(True)
        context.view_layer.objects.active = created[-1]

        self.report(
            {'INFO'},
            f"Se reemplazaron {len(created)} plano(s) por Reference Image.",
        )
        return {'FINISHED'}


# ------------------------------------------------------------------------
# OPERADORES: LIMPIEZA DE MALLA
# ------------------------------------------------------------------------
class JARVIS_OT_clear_custom_normals(bpy.types.Operator):
    bl_idname = "jarvis.clear_custom_normals"
    bl_label = "Borrar Custom Normals"
    bl_description = "Ejecuta Clear Custom Split Normals Data en cada objeto seleccionado"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'WARNING'}, "Selecciona al menos una malla")
            return {'CANCELLED'}

        original = context.view_layer.objects.active
        previous_mode = original.mode if original else 'OBJECT'
        if previous_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        cleared = 0
        for obj in meshes:
            if not obj.data.has_custom_normals:
                continue
            context.view_layer.objects.active = obj
            if 'FINISHED' in bpy.ops.mesh.customdata_custom_splitnormals_clear():
                cleared += 1

        context.view_layer.objects.active = original
        if previous_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=previous_mode)

        self.report({'INFO'}, f"Custom normals borradas en {cleared} de {len(meshes)} objeto(s)")
        return {'FINISHED'}


class JARVIS_OT_select_ngons(bpy.types.Operator):
    bl_idname = "jarvis.select_ngons"
    bl_label = "Detectar Ngons"
    bl_description = "Entra en Edit Mode y selecciona las caras de más de 4 lados"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        if not meshes:
            self.report({'WARNING'}, "Selecciona al menos una malla")
            return {'CANCELLED'}

        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        context.view_layer.objects.active = meshes[0]
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.mesh.select_face_by_sides(number=4, type='GREATER', extend=True)

        total = 0
        for obj in context.objects_in_mode_unique_data:
            obj.update_from_editmode()
            total += obj.data.total_face_sel

        self.report({'INFO'}, f"Ngons encontrados: {total}")
        return {'FINISHED'}


# ------------------------------------------------------------------------
# OPERADORES: ORGANIZACIÓN
# ------------------------------------------------------------------------
class JARVIS_OT_collections_from_objects(bpy.types.Operator):
    bl_idname = "jarvis.collections_from_objects"
    bl_label = "Añadir a colección propia"
    bl_description = "Crea una colección para cada objeto con su nombre y lo mueve dentro"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        objetos = context.selected_objects
        if not objetos:
            return {'CANCELLED'}

        for obj in objetos:
            colecciones_actuales = list(obj.users_collection)
            for col_padre in colecciones_actuales:
                nueva_col = bpy.data.collections.new(obj.name)
                col_padre.children.link(nueva_col)
                nueva_col.objects.link(obj)
                col_padre.objects.unlink(obj)
        self.report({'INFO'}, f"Organizados {len(objetos)} objetos en colecciones")
        return {'FINISHED'}


class JARVIS_OT_align_in_row(bpy.types.Operator):
    bl_idname = "jarvis.align_in_row"
    bl_label = "Ordenar en Fila"
    bl_description = "Acomoda los objetos separándolos por su geometría a partir del activo"
    bl_options = {'REGISTER', 'UNDO'}

    axis: bpy.props.EnumProperty(
        name="Eje",
        description="Eje hacia el cual extender la fila",
        items=[
            ('X', "X", "Eje X positivo"),
            ('-X', "-X", "Eje X negativo"),
            ('Y', "Y", "Eje Y positivo"),
            ('-Y', "-Y", "Eje Y negativo"),
            ('Z', "Z", "Eje Z positivo"),
            ('-Z', "-Z", "Eje Z negativo"),
        ],
        default='-Y'
    )

    offset: bpy.props.FloatProperty(
        name="Separación",
        description="Distancia libre entre la geometría de los objetos",
        default=0.3,
        unit='LENGTH'
    )

    alinear_ejes: bpy.props.BoolProperty(
        name="Alinear en línea recta",
        description="Alinea los demás ejes con el objeto activo (como la versión anterior)",
        default=False
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=280)

    def execute(self, context):
        active_obj = context.active_object
        selected_objs = [obj for obj in context.selected_objects]

        if not active_obj or active_obj not in selected_objs:
            self.report({'WARNING'}, "Debes tener un objeto activo seleccionado")
            return {'CANCELLED'}

        if len(selected_objs) < 2:
            self.report({'WARNING'}, "Selecciona al menos dos objetos")
            return {'CANCELLED'}

        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        other_objs = [obj for obj in selected_objs if obj != active_obj]
        other_objs.sort(key=lambda o: o.name)
        ordered_objs = [active_obj] + other_objs

        axis_info = {
            'X':  (0,  1.0),
            '-X': (0, -1.0),
            'Y':  (1,  1.0),
            '-Y': (1, -1.0),
            'Z':  (2,  1.0),
            '-Z': (2, -1.0),
        }
        axis_idx, sign = axis_info[self.axis]

        def get_bbox_min_max(obj, idx):
            corners = [obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box]
            vals = [c[idx] for c in corners]
            return min(vals), max(vals)

        act_min, act_max = get_bbox_min_max(active_obj, axis_idx)
        current_edge = act_max if sign > 0 else act_min

        for obj in ordered_objs[1:]:
            obj_min, obj_max = get_bbox_min_max(obj, axis_idx)
            rel_min = obj_min - obj.location[axis_idx]
            rel_max = obj_max - obj.location[axis_idx]

            if self.alinear_ejes:
                for i in range(3):
                    if i != axis_idx:
                        obj.location[i] = active_obj.location[i]

            if sign > 0:
                obj.location[axis_idx] = current_edge + self.offset - rel_min
                current_edge = obj.location[axis_idx] + rel_max
            else:
                obj.location[axis_idx] = current_edge - self.offset - rel_max
                current_edge = obj.location[axis_idx] + rel_min

        self.report({'INFO'}, f"{len(ordered_objs)} objetos en fila con {self.offset}m de separación")
        return {'FINISHED'}


# ------------------------------------------------------------------------
# OPERADORES: EXPORTACIÓN
# ------------------------------------------------------------------------
class JARVIS_OT_acomodar_unreal(bpy.types.Operator):
    bl_idname = "jarvis.acomodar_unreal"
    bl_label = "Acomodar a origen"
    bl_description = "Mueve los objetos a 0 en X e Y, sin tocar Z, origen, rotación ni escala"
    bl_options = {'REGISTER', 'UNDO'}

    num_objetos: bpy.props.IntProperty(default=0)

    def invoke(self, context, event):
        self.num_objetos = len(context.selected_objects)
        if self.num_objetos == 0:
            self.report({'WARNING'}, "No hay objetos seleccionados")
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=350)

    def draw(self, context):
        layout = self.layout
        layout.label(text=f"¿Estás seguro de procesar los siguientes {self.num_objetos} objetos?", icon='QUESTION')

    def execute(self, context):
        def depth(obj):
            return 0 if obj.parent is None else 1 + depth(obj.parent)

        for obj in sorted(context.selected_objects, key=depth):
            context.view_layer.update()
            matrix = obj.matrix_world.copy()
            matrix.translation.x = 0.0
            matrix.translation.y = 0.0
            obj.matrix_world = matrix

        return {'FINISHED'}


def _copy_fbx_presets():
    """Hace disponibles en Batch Export los presets guardados del FBX normal."""
    target = bpy.utils.user_resource('SCRIPTS', path="presets/operator/jarvis.batch_export", create=True)
    for folder in bpy.utils.preset_paths("operator/export_scene.fbx/"):
        for filename in os.listdir(folder):
            source = os.path.join(folder, filename)
            copy = os.path.join(target, filename)
            if filename.endswith(".py") and (
                    not os.path.exists(copy) or os.path.getmtime(source) > os.path.getmtime(copy)):
                shutil.copyfile(source, copy)


class JARVIS_OT_batch_export(bpy.types.Operator, ExportHelper):
    bl_idname = "jarvis.batch_export"
    bl_label = "Batch Export"
    bl_description = "Exporta cada malla seleccionada en su propio FBX"
    bl_options = {'PRESET'}

    filename_ext = ".fbx"
    __annotations__ = {**ExportHelper.__annotations__, **ExportFBX.__annotations__}
    draw = ExportFBX.draw

    def invoke(self, context, event):
        if not any(o.type == 'MESH' for o in context.selected_objects):
            self.report({'WARNING'}, "Selecciona al menos una malla")
            return {'CANCELLED'}
        try:
            _copy_fbx_presets()
        except OSError as e:
            self.report({'WARNING'}, f"No se pudieron copiar los presets: {e}")
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        directory = os.path.dirname(self.filepath)
        if not meshes or not directory:
            self.report({'WARNING'}, "Falta seleccionar mallas o carpeta")
            return {'CANCELLED'}

        options = self.as_keywords(ignore=("filepath", "check_existing", "filter_glob", "ui_tab"))
        options.update(use_selection=True, use_visible=False, use_active_collection=False,
                       object_types={'MESH'}, batch_mode='OFF')

        original = context.view_layer.objects.active
        previous_mode = original.mode if original else 'OBJECT'
        if previous_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        everything = list(context.selected_objects)
        try:
            for obj in everything:
                obj.select_set(False)
            for obj in meshes:
                obj.select_set(True)
                context.view_layer.objects.active = obj
                path = os.path.join(directory, bpy.path.clean_name(obj.name) + ".fbx")
                bpy.ops.export_scene.fbx(filepath=path, **options)
                obj.select_set(False)
        finally:
            for obj in everything:
                obj.select_set(True)
            context.view_layer.objects.active = original
            if previous_mode != 'OBJECT':
                bpy.ops.object.mode_set(mode=previous_mode)

        self.report({'INFO'}, f"{len(meshes)} archivo(s) FBX exportados")
        return {'FINISHED'}


def _legacy_export_panels():
    """Blender 3.x dibuja las opciones FBX con paneles aparte; se duplican para Batch Export."""
    def poll(cls, context):
        operator = context.space_data.active_operator
        return operator.bl_idname == "JARVIS_OT_batch_export"

    panels = []
    for name in ("main", "include", "transform", "geometry", "armature", "bake_animation"):
        source = getattr(io_scene_fbx, "FBX_PT_export_" + name, None)
        if source is None:
            continue
        attrs = {k: v for k, v in source.__dict__.items()
                 if k.startswith("bl_") and k != "bl_rna" or k in ("draw", "draw_header")}
        attrs["poll"] = classmethod(poll)
        attrs.pop("bl_idname", None)
        panels.append(type("JARVIS_PT_fbx_" + name, (bpy.types.Panel,), attrs))
    return panels


_fbx_panels = []


# ------------------------------------------------------------------------
# INTERFAZ
# ------------------------------------------------------------------------
class JARVIS_Panel:
    """Ajustes comunes de todos los paneles."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "JARVIS"


class JARVIS_PT_main(JARVIS_Panel, bpy.types.Panel):
    bl_label = "JARVIS"
    bl_idname = "JARVIS_PT_main"

    def draw(self, context):
        pass


class JARVIS_PT_names(JARVIS_Panel, bpy.types.Panel):
    bl_label = "Nombres"
    bl_idname = "JARVIS_PT_names"
    bl_parent_id = "JARVIS_PT_main"
    bl_order = 0

    def draw_header(self, context):
        self.layout.label(text="", icon='SORTALPHA')

    def draw(self, context):
        layout = self.layout

        settings = get_settings(context)
        header = layout.row()
        header.label(text="Prefijos")
        tools = header.row(align=True)
        tools.alignment = 'RIGHT'
        tools.scale_x = 1.3
        tools.prop(settings, "use_colors", text="", icon='BRUSH_DATA')
        tools.operator("jarvis.color_settings", text="", icon='PREFERENCES')

        col = layout.column(align=True)
        col.scale_y = 1.25
        for group in (("BLK_", "HP_", "LP_"), ("UV_", "TEX_", "REF_")):
            row = col.row(align=True)
            for prefix in group:
                row.operator("jarvis.manage_prefixes", text=prefix).prefix = prefix

        grid = col.grid_flow(row_major=True, columns=3, even_columns=True, even_rows=True, align=True)
        grid.operator("jarvis.manage_prefixes", text="UN_").prefix = "UN_"
        grid.operator("jarvis.manage_prefixes", text="", icon='X').prefix = "REMOVE"
        grid.operator("jarvis.custom_prefix", text="", icon='GREASEPENCIL')

        col = layout.column(align=True)
        col.label(text="Limpieza")
        col.operator("jarvis.format_text", icon='OUTLINER_DATA_FONT')
        col.operator("jarvis.strip_suffixes", icon='BACK')
        col.operator("jarvis.rename_from_active", icon='COPYDOWN')


class JARVIS_PT_edit(JARVIS_Panel, bpy.types.Panel):
    bl_label = "Edición"
    bl_idname = "JARVIS_PT_edit"
    bl_parent_id = "JARVIS_PT_main"
    bl_order = 1

    def draw_header(self, context):
        self.layout.label(text="", icon='EDITMODE_HLT')

    def draw(self, context):
        layout = self.layout

        col = layout.column(align=True)
        col.label(text="Origen")
        row = col.row(align=True)
        row.scale_y = 1.3
        row.operator("jarvis.pivot_to_bottom", text="A la base", icon='TRIA_DOWN_BAR')
        sub = row.row(align=True)
        sub.enabled = context.mode == 'EDIT_MESH'
        sub.operator("jarvis.pivot_to_selection", text="A selección", icon='PIVOT_CURSOR')

        col = layout.column(align=True)
        col.label(text="Selección y orientación")
        col.operator("jarvis.select_by_z_height", text="Seleccionar altura", icon='FACESEL')
        col.operator("jarvis.overwrite_transform_orientation", icon='ORIENTATION_LOCAL')

        col = layout.column(align=True)
        col.label(text="Malla")
        col.operator("jarvis.select_ngons", icon='MESH_DATA')
        col.operator("jarvis.clear_custom_normals", icon='NORMALS_FACE')

        col = layout.column(align=True)
        col.label(text="Referencias")
        col.scale_y = 1.25
        col.operator(
            "jarvis.plane_to_reference_image",
            text="Plano a Reference Image",
            icon='IMAGE_REFERENCE',
        )


class JARVIS_PT_organize(JARVIS_Panel, bpy.types.Panel):
    bl_label = "Organización"
    bl_idname = "JARVIS_PT_organize"
    bl_parent_id = "JARVIS_PT_main"
    bl_order = 2

    def draw_header(self, context):
        self.layout.label(text="", icon='OUTLINER')

    def draw(self, context):
        col = self.layout.column(align=True)
        col.scale_y = 1.2
        col.operator("jarvis.collections_from_objects", icon='OUTLINER_COLLECTION')
        col.operator("jarvis.align_in_row", icon='ALIGN_JUSTIFY')


class JARVIS_PT_export(JARVIS_Panel, bpy.types.Panel):
    bl_label = "Exportación"
    bl_idname = "JARVIS_PT_export"
    bl_parent_id = "JARVIS_PT_main"
    bl_order = 3

    def draw_header(self, context):
        self.layout.label(text="", icon='EXPORT')

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator("jarvis.acomodar_unreal", icon='OBJECT_ORIGIN')
        col.separator()
        row = col.row()
        row.scale_y = 1.5
        row.operator("jarvis.batch_export", icon='EXPORT')


# ------------------------------------------------------------------------
# REGISTRO
# ------------------------------------------------------------------------
classes = (
    JARVIS_Preferences,
    JARVIS_SessionSettings,
    JARVIS_OT_color_settings,
    JARVIS_OT_reset_colors,
    JARVIS_OT_custom_prefix,
    JARVIS_OT_manage_prefixes,
    JARVIS_OT_format_text,
    JARVIS_OT_strip_suffixes,
    JARVIS_OT_rename_from_active,
    JARVIS_OT_pivot_to_bottom,
    JARVIS_OT_pivot_to_selection,
    JARVIS_OT_select_by_z_height,
    JARVIS_OT_overwrite_transform_orientation,
    JARVIS_OT_plane_to_reference_image,
    JARVIS_OT_collections_from_objects,
    JARVIS_OT_align_in_row,
    JARVIS_OT_acomodar_unreal,
    JARVIS_OT_batch_export,
    JARVIS_OT_clear_custom_normals,
    JARVIS_OT_select_ngons,
    JARVIS_PT_main,
    JARVIS_PT_names,
    JARVIS_PT_edit,
    JARVIS_PT_organize,
    JARVIS_PT_export,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.jarvis_settings = bpy.props.PointerProperty(type=JARVIS_SessionSettings)
    updater.register()

    if not hasattr(io_scene_fbx, "export_panel_include"):
        _fbx_panels.extend(_legacy_export_panels())
        for cls in _fbx_panels:
            bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_fbx_panels):
        bpy.utils.unregister_class(cls)
    _fbx_panels.clear()
    updater.unregister()
    del bpy.types.WindowManager.jarvis_settings
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()