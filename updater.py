import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile

import bpy


LATEST_URL = (
    "https://raw.githubusercontent.com/TU_USUARIO/J.A.R.V.I.S.-4-Blender/main/latest.json"
)

_PENDING_UPDATE = None
_CHECK_SCHEDULED = False


def parse_version(value):
    if isinstance(value, (tuple, list)):
        return tuple(int(x) for x in value[:3])
    if isinstance(value, str):
        parts = [p.strip() for p in value.strip().lstrip("vV").split(".")]
        nums = [int(p) for p in parts if p.isdigit()]
        return tuple((nums + [0, 0, 0])[:3])
    return (0, 0, 0)


def get_addon_folder():
    return os.path.dirname(os.path.abspath(__file__))


def _fetch_latest_json(timeout=5.0):
    req = urllib.request.Request(
        LATEST_URL,
        headers={"User-Agent": "JARVIS-Blender-Updater/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        return None
    version = parse_version(data.get("version"))
    zip_url = (data.get("zip_url") or "").strip()
    notes = (data.get("notes") or "").strip()
    if not zip_url:
        return None
    return {"version": version, "zip_url": zip_url, "notes": notes}


def _get_skipped_version(context):
    prefs = context.preferences.addons.get(__package__)
    if prefs and prefs.preferences and hasattr(prefs.preferences, "skipped_version"):
        return parse_version(prefs.preferences.skipped_version)
    return parse_version(getattr(context.window_manager, "jarvis_skipped_version", ""))


def _set_skipped_version(context, version_str):
    prefs = context.preferences.addons.get(__package__)
    if prefs and prefs.preferences and hasattr(prefs.preferences, "skipped_version"):
        prefs.preferences.skipped_version = version_str
        context.preferences.is_dirty = True
    if hasattr(context.window_manager, "jarvis_skipped_version"):
        context.window_manager.jarvis_skipped_version = version_str


def check_for_updates(current_version, context=None, silent=True):
    global _PENDING_UPDATE
    try:
        info = _fetch_latest_json()
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        if not silent and context is not None:
            return False, f"No se pudo comprobar actualizaciones: {exc}"
        return False, ""

    if not info:
        return False, "Respuesta inválida en latest.json"

    remote_ver = info["version"]
    local_ver = parse_version(current_version)
    if remote_ver <= local_ver:
        return False, "Ya tienes la última versión de JARVIS."

    if silent and context is not None:
        skipped = _get_skipped_version(context)
        if skipped == remote_ver:
            return False, ""

    _PENDING_UPDATE = info
    return True, f"Nueva versión disponible: {'.'.join(map(str, remote_ver))}"


def get_pending_update():
    return _PENDING_UPDATE


def _install_zip_from_url(zip_url, target_folder):
    parent_addons_dir = os.path.dirname(target_folder)
    folder_name = os.path.basename(target_folder)

    with tempfile.TemporaryDirectory() as tmp_dir:
        zip_path = os.path.join(tmp_dir, "jarvis_update.zip")
        req = urllib.request.Request(
            zip_url,
            headers={"User-Agent": "JARVIS-Blender-Updater/1.0"},
        )
        with urllib.request.urlopen(req, timeout=30.0) as resp, open(zip_path, "wb") as out:
            shutil.copyfileobj(resp, out)

        extract_dir = os.path.join(tmp_dir, "extracted")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        # Buscar la carpeta que contenga __init__.py
        source_dir = None
        if os.path.isfile(os.path.join(extract_dir, "__init__.py")):
            source_dir = extract_dir
        else:
            for entry in os.listdir(extract_dir):
                candidate = os.path.join(extract_dir, entry)
                if os.path.isdir(candidate) and os.path.isfile(
                    os.path.join(candidate, "__init__.py")
                ):
                    source_dir = candidate
                    break

        if not source_dir:
            raise RuntimeError("El ZIP no contiene una carpeta válida con __init__.py")

        backup_dir = os.path.join(tmp_dir, "backup_old")
        if os.path.exists(target_folder):
            shutil.copytree(target_folder, backup_dir)
            shutil.rmtree(target_folder)

        try:
            shutil.copytree(source_dir, os.path.join(parent_addons_dir, folder_name))
        except Exception:
            if os.path.exists(backup_dir) and not os.path.exists(target_folder):
                shutil.copytree(backup_dir, target_folder)
            raise


class JARVIS_OT_update_prompt(bpy.types.Operator):
    bl_idname = "jarvis.update_prompt"
    bl_label = "Actualizar JARVIS"
    bl_description = "Pregunta si deseas instalar la nueva versión de JARVIS"

    def invoke(self, context, event):
        if not _PENDING_UPDATE:
            return {'CANCELLED'}
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        layout = self.layout
        info = _PENDING_UPDATE or {}
        ver_str = ".".join(map(str, info.get("version", (0, 0, 0))))
        layout.label(text=f"¿Deseas actualizar JARVIS a la v{ver_str}?", icon='IMPORT')
        notes = info.get("notes")
        if notes:
            col = layout.column(align=True)
            col.scale_y = 0.85
            col.label(text="Notas:")
            col.label(text=notes[:110])
        layout.label(text="Al aceptar se descargará e instalará el ZIP.", icon='INFO')

    def execute(self, context):
        info = _PENDING_UPDATE
        if not info:
            return {'CANCELLED'}

        target_folder = get_addon_folder()
        try:
            _install_zip_from_url(info["zip_url"], target_folder)
        except Exception as exc:
            self.report({'ERROR'}, f"Error al actualizar JARVIS: {exc}")
            return {'CANCELLED'}

        ver_str = ".".join(map(str, info["version"]))
        self.report(
            {'INFO'},
            f"JARVIS actualizado a v{ver_str}. Reinicia Blender para aplicar los cambios.",
        )
        return {'FINISHED'}

    def cancel(self, context):
        info = _PENDING_UPDATE
        if info:
            ver_str = ".".join(map(str, info["version"]))
            _set_skipped_version(context, ver_str)


class JARVIS_OT_check_updates(bpy.types.Operator):
    bl_idname = "jarvis.check_updates"
    bl_label = "Buscar actualizaciones"
    bl_description = "Comprueba en GitHub si hay una nueva versión de JARVIS"

    def execute(self, context):
        mod = bpy.context.preferences.addons.get(__package__)
        current_ver = (1, 0, 0)
        if __package__ in globals() or True:
            from . import bl_info
            current_ver = bl_info.get("version", (1, 0, 0))

        has_update, msg = check_for_updates(current_ver, context=context, silent=False)
        if has_update:
            bpy.ops.jarvis.update_prompt('INVOKE_DEFAULT')
            return {'FINISHED'}
        self.report({'INFO'}, msg or "Sin actualizaciones.")
        return {'FINISHED'}


def _startup_check_timer():
    global _CHECK_SCHEDULED
    _CHECK_SCHEDULED = False
    try:
        from . import bl_info
        current_ver = bl_info.get("version", (1, 0, 0))
        ctx = bpy.context
        prefs = ctx.preferences.addons.get(__package__)
        if prefs and prefs.preferences and hasattr(prefs.preferences, "auto_check_updates"):
            if not prefs.preferences.auto_check_updates:
                return None

        has_update, _ = check_for_updates(current_ver, context=ctx, silent=True)
        if has_update:
            for win in ctx.window_manager.windows:
                area = next((a for a in win.screen.areas if a.type == 'VIEW_3D'), None)
                if area:
                    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                    with ctx.temp_override(window=win, area=area, region=region):
                        bpy.ops.jarvis.update_prompt('INVOKE_DEFAULT')
                    break
    except Exception:
        pass
    return None


CLASSES = (
    JARVIS_OT_update_prompt,
    JARVIS_OT_check_updates,
)


def register():
    global _CHECK_SCHEDULED
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if not hasattr(bpy.types.WindowManager, "jarvis_skipped_version"):
        bpy.types.WindowManager.jarvis_skipped_version = bpy.props.StringProperty(default="")
    if not _CHECK_SCHEDULED and not bpy.app.background:
        _CHECK_SCHEDULED = True
        bpy.app.timers.register(_startup_check_timer, first_interval=2.5, persistent=False)


def unregister():
    if bpy.app.timers.is_registered(_startup_check_timer):
        bpy.app.timers.unregister(_startup_check_timer)
    if hasattr(bpy.types.WindowManager, "jarvis_skipped_version"):
        del bpy.types.WindowManager.jarvis_skipped_version
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)