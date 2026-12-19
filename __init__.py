"""Pollinations for Blender.

Generate textures, reference images and environment panoramas from a
prompt, without leaving Blender. Users sign in with Pollinations Pay
(device flow) and pay from their own balance; the default models work
on quest credit.

Every network call runs on a worker thread. Results come back through
a queue that a bpy.app.timers callback drains on the main thread, so
Blender stays responsive while an image generates.
"""

import os
import queue
import re
import threading
import time

import bpy
from bpy.props import EnumProperty, IntProperty, PointerProperty, StringProperty
from bpy.types import AddonPreferences, Operator, Panel, PropertyGroup

from . import pollinations_api as api

# ---------------------------------------------------------------- state

_jobs = queue.Queue()          # finished work, applied on the main thread
_state = {"busy": "", "status": "", "user_code": ""}


def _prefs(context):
    return context.preferences.addons[__package__].preferences


def _redraw():
    window_manager = bpy.context.window_manager
    if window_manager is None:
        return
    for window in window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def _set_status(text, busy=""):
    _state["status"] = text
    _state["busy"] = busy
    _redraw()


def _drain_jobs():
    """Timer callback (main thread): apply whatever workers finished."""
    try:
        while True:
            kind, payload = _jobs.get_nowait()
            try:
                _apply(kind, payload)
            except Exception as exc:  # never let the timer die
                _set_status("Could not apply result: %s" % exc)
    except queue.Empty:
        pass
    return 0.25  # keep polling; cheap and keeps the panel honest


def _apply(kind, payload):
    if kind == "status":
        _set_status(payload, busy=_state["busy"])
    elif kind == "error":
        _set_status(payload)
    elif kind == "signed_in":
        prefs = _prefs(bpy.context)
        prefs.api_key = payload["token"]
        prefs.username = payload.get("username", "")
        _state["user_code"] = ""
        _set_status("Signed in as %s." % (prefs.username or "you"))
    elif kind == "open_url":
        bpy.ops.wm.url_open(url=payload)
    elif kind == "user_code":
        _state["user_code"] = payload
        _set_status("Approve the sign-in in your browser (code %s)." % payload,
                    busy="signin")
    elif kind == "image":
        image = _load_image(payload)
        _place_image(bpy.context, image, payload["mode"], payload["prompt"])
        _set_status("Done: %s" % image.name)


def _start_worker(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


# ------------------------------------------------------------- operators

class POLLINATIONS_OT_sign_in(Operator):
    bl_idname = "pollinations.sign_in"
    bl_label = "Sign in with Pollinations"
    bl_description = ("Open your browser to approve access. Generation is "
                      "charged to your own Pollinations balance")

    def execute(self, context):
        if not bpy.app.online_access:
            self.report({"ERROR"}, "Blender online access is disabled in "
                                   "Preferences > System.")
            return {"CANCELLED"}
        if _state["busy"]:
            self.report({"WARNING"}, "Already working: %s" % _state["busy"])
            return {"CANCELLED"}
        _set_status("Starting sign-in...", busy="signin")
        _start_worker(_sign_in_worker, _prefs(context).client_id.strip())
        return {"FINISHED"}


def _sign_in_worker(client_id):
    try:
        data = api.request_device_code(client_id)
        _jobs.put(("user_code", data.get("user_code", "")))
        url = data.get("verification_uri_complete") or data.get(
            "verification_uri", "https://enter.pollinations.ai/device")
        # Opening the browser must happen on the main thread.
        _jobs.put(("open_url", url))
        interval = max(2, int(data.get("interval", 5)))
        deadline = time.time() + int(data.get("expires_in", 1800))
        while time.time() < deadline:
            time.sleep(interval)
            token = api.poll_device_token(data["device_code"])
            if token:
                username = ""
                try:
                    username = api.fetch_username(token)
                except api.PollinationsError:
                    pass
                _jobs.put(("signed_in", {"token": token,
                                         "username": username}))
                return
        _jobs.put(("error", "Sign-in timed out. Try again."))
    except api.PollinationsError as exc:
        _jobs.put(("error", str(exc)))


class POLLINATIONS_OT_sign_out(Operator):
    bl_idname = "pollinations.sign_out"
    bl_label = "Sign out"
    bl_description = "Forget the stored key (revoke it any time at enter.pollinations.ai)"

    def execute(self, context):
        prefs = _prefs(context)
        prefs.api_key = ""
        prefs.username = ""
        _set_status("Signed out.")
        return {"FINISHED"}


class POLLINATIONS_OT_generate(Operator):
    bl_idname = "pollinations.generate"
    bl_label = "Generate"
    bl_description = "Generate with Pollinations and load the result into the scene"

    def execute(self, context):
        if not bpy.app.online_access:
            self.report({"ERROR"}, "Blender online access is disabled in "
                                   "Preferences > System.")
            return {"CANCELLED"}
        if _state["busy"]:
            self.report({"WARNING"}, "Already working: %s" % _state["busy"])
            return {"CANCELLED"}
        prefs = _prefs(context)
        props = context.scene.pollinations
        try:
            prompt = api.build_prompt(props.mode, props.prompt)
        except api.PollinationsError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        model = prefs.custom_model.strip() or props.model
        width, height = (int(v) for v in props.size.split("x"))
        if props.mode == "HDRI":
            width, height = 2048, 1024  # 2:1 equirectangular
        job = {
            "api_key": prefs.api_key.strip(),
            "prompt": props.prompt.strip(),
            "full_prompt": prompt,
            "model": model,
            "width": width,
            "height": height,
            "seed": props.seed,
            "mode": props.mode,
            # bpy.path.abspath keeps a leading ~, so expand it ourselves
            # or the default ~/Pictures/... fails on macOS/Windows.
            "output_dir": os.path.expanduser(bpy.path.abspath(prefs.output_dir)),
        }
        _set_status("Generating (%s)..." % model, busy="generate")
        _start_worker(_generate_worker, job)
        return {"FINISHED"}


def _generate_worker(job):
    try:
        body, _content_type = api.generate_image(
            job["api_key"], job["full_prompt"], model=job["model"],
            width=job["width"], height=job["height"], seed=job["seed"])
        os.makedirs(job["output_dir"], exist_ok=True)
        slug = re.sub(r"[^a-z0-9]+", "-", job["prompt"].lower()).strip("-")[:40]
        name = "pollinations-%s-%s-%d.png" % (
            job["mode"].lower(), slug or "image", job["seed"])
        path = os.path.join(job["output_dir"], name)
        counter = 1
        while os.path.exists(path):
            path = os.path.join(
                job["output_dir"],
                name[:-4] + "-%d.png" % counter)
            counter += 1
        with open(path, "wb") as handle:
            handle.write(body)
        _jobs.put(("image", {"path": path, "mode": job["mode"],
                             "prompt": job["prompt"]}))
    except api.PollinationsError as exc:
        _jobs.put(("error", str(exc)))
    except OSError as exc:
        _jobs.put(("error", "Could not save the image: %s" % exc))


# ------------------------------------------------------- scene placement

def _load_image(payload):
    image = bpy.data.images.load(payload["path"], check_existing=False)
    image.colorspace_settings.name = "sRGB"
    try:
        image.pack()
    except RuntimeError:
        pass  # packing is a nicety; the file on disk still works
    return image


def _place_image(context, image, mode, prompt):
    if mode == "TEXTURE":
        _apply_texture(context, image)
    elif mode == "HDRI":
        _apply_environment(context, image)
    else:
        _add_reference_empty(context, image)


def _apply_texture(context, image):
    obj = context.active_object
    if obj is None or obj.type != "MESH":
        return  # image datablock is loaded; user can assign it manually
    material = obj.active_material
    if material is None:
        material = bpy.data.materials.new(name="Pollinations Material")
        obj.data.materials.append(material)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    principled = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        principled = nodes.new("ShaderNodeBsdfPrincipled")
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (principled.location.x - 320, principled.location.y)
    material.node_tree.links.new(tex.outputs["Color"],
                                 principled.inputs["Base Color"])


def _apply_environment(context, image):
    scene = context.scene
    if scene.world is None:
        scene.world = bpy.data.worlds.new(name="Pollinations World")
    world = scene.world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    background = next((n for n in nodes if n.type == "BACKGROUND"), None)
    if background is None:
        background = nodes.new("ShaderNodeBackground")
    env = nodes.new("ShaderNodeTexEnvironment")
    env.image = image
    env.location = (background.location.x - 320, background.location.y)
    world.node_tree.links.new(env.outputs["Color"],
                              background.inputs["Color"])


def _add_reference_empty(context, image):
    empty = bpy.data.objects.new("Pollinations Reference", None)
    empty.empty_display_type = "IMAGE"
    empty.data = image
    empty.empty_display_size = 2.0
    context.collection.objects.link(empty)
    for obj in context.selected_objects:
        obj.select_set(False)
    empty.select_set(True)
    context.view_layer.objects.active = empty


# ------------------------------------------------------------ properties

class PollinationsSceneProps(PropertyGroup):
    mode: EnumProperty(
        name="Workflow",
        items=[
            ("TEXTURE", "Texture",
             "Seamless material texture, applied to the active mesh"),
            ("REFERENCE", "Reference image",
             "Reference picture, added to the scene as an image empty"),
            ("HDRI", "Environment (HDRI)",
             "360 panorama used as the world environment"),
        ],
        default="TEXTURE",
    )
    prompt: StringProperty(
        name="Prompt",
        description="What to generate",
        default="weathered oak planks",
    )
    model: EnumProperty(
        name="Model",
        description="Quest-credit eligible image models",
        items=[(mid, label, mid) for mid, label in api.QUEST_CREDIT_MODELS],
        default=api.DEFAULT_MODEL,
    )
    size: EnumProperty(
        name="Size",
        items=[("512x512", "512 x 512", ""),
               ("1024x1024", "1024 x 1024", ""),
               ("1024x576", "1024 x 576 (wide)", ""),
               ("576x1024", "576 x 1024 (tall)", ""),
               ("2048x2048", "2048 x 2048", "")],
        default="1024x1024",
    )
    seed: IntProperty(name="Seed", default=0, min=-1, max=2147483647,
                      description="Same prompt + seed gives the same image; "
                                  "-1 for random")


class PollinationsPreferences(AddonPreferences):
    bl_idname = __package__

    api_key: StringProperty(
        name="API key",
        description="Scoped key stored by the sign-in flow; revoke it any "
                    "time at enter.pollinations.ai",
        subtype="PASSWORD",
    )
    username: StringProperty(name="Signed in as", default="")
    client_id: StringProperty(
        name="App Key (optional)",
        description="Publishable pk_ key for attribution; sign-in works "
                    "without one",
        default="",
    )
    custom_model: StringProperty(
        name="Custom model (optional)",
        description="Overrides the panel model list. Models outside the "
                    "list may need paid Pollen",
        default="",
    )
    output_dir: StringProperty(
        name="Save images to",
        subtype="DIR_PATH",
        default="~/Pictures/PollinationsBlender",
    )

    def draw(self, context):
        layout = self.layout
        if self.username:
            layout.label(text="Signed in as %s" % self.username,
                         icon="CHECKMARK")
        layout.prop(self, "api_key")
        layout.prop(self, "output_dir")
        layout.prop(self, "custom_model")
        layout.prop(self, "client_id")
        layout.label(text="Generation is charged to your own Pollinations "
                          "balance. The panel models work on quest credit.")


# ------------------------------------------------------------------ panel

class POLLINATIONS_PT_panel(Panel):
    bl_label = "Pollinations"
    bl_idname = "POLLINATIONS_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Pollinations"

    def draw(self, context):
        layout = self.layout
        prefs = _prefs(context)
        props = context.scene.pollinations

        box = layout.box()
        if prefs.api_key:
            row = box.row()
            row.label(text=prefs.username or "Signed in", icon="CHECKMARK")
            row.operator("pollinations.sign_out", text="", icon="X")
        else:
            box.operator("pollinations.sign_in", icon="URL")
            box.label(text="Pays from your own balance.")

        layout.prop(props, "mode", expand=True)
        layout.prop(props, "prompt")
        layout.prop(props, "model")
        if props.mode != "HDRI":
            layout.prop(props, "size")
        layout.prop(props, "seed")

        row = layout.row()
        row.enabled = bool(prefs.api_key) and not _state["busy"]
        row.scale_y = 1.4
        row.operator("pollinations.generate", icon="IMAGE_DATA")

        if props.mode == "TEXTURE":
            layout.label(text="Applies to the active mesh material.",
                         icon="INFO")
        elif props.mode == "HDRI":
            layout.label(text="Sets the world environment (2048x1024).",
                         icon="INFO")
        if _state["status"]:
            layout.label(text=_state["status"], icon="TIME" if _state["busy"]
                         else "INFO")


CLASSES = (
    PollinationsSceneProps,
    PollinationsPreferences,
    POLLINATIONS_OT_sign_in,
    POLLINATIONS_OT_sign_out,
    POLLINATIONS_OT_generate,
    POLLINATIONS_PT_panel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.pollinations = PointerProperty(type=PollinationsSceneProps)
    if not bpy.app.timers.is_registered(_drain_jobs):
        bpy.app.timers.register(_drain_jobs, first_interval=0.5,
                                persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_drain_jobs):
        bpy.app.timers.unregister(_drain_jobs)
    del bpy.types.Scene.pollinations
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
