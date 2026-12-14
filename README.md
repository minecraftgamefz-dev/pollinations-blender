# Pollinations for Blender

Generate textures, reference images and environment panoramas from a
prompt, without leaving Blender. Pick a workflow, type what you need,
hit **Generate**, and the image lands in your scene: on the active
mesh's material, as a reference empty, or as the world environment.

You sign in with your own Pollinations account and pay from your own
balance ([Pollinations Pay](https://github.com/pollinations/pollinations/blob/main/BRING_YOUR_OWN_POLLEN.md)).
The models in the panel all work on quest credit, so the default
workflow costs no paid Pollen.

[![Made with pollinations.ai](https://raw.githubusercontent.com/pollinations/pollinations/main/packages/ui/src/brand/badge-made-with.svg)](https://pollinations.ai/?ref=badge)

![Blender 4.2+](https://img.shields.io/badge/Blender-4.2%2B-orange)
![License GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)

## Install

Needs Blender 4.2 or newer (the extension format).

1. Download this repository as a ZIP (green **Code** button → **Download
   ZIP**), or clone it and zip the folder contents so
   `blender_manifest.toml` sits at the top of the archive.
2. In Blender: **Edit → Preferences → Get Extensions → ⌄ (top right) →
   Install from Disk…** and pick the ZIP.
3. Enable **Pollinations for Blender** if it is not already ticked.
4. Open the 3D Viewport sidebar (`N`) — there is a **Pollinations** tab.

Prefer building the package the official way? From a terminal with
Blender on your PATH, inside this folder:

```sh
blender --command extension build
```

That produces `pollinations_blender-1.0.0.zip`, which installs the same
way. (`blender --command extension validate` checks the manifest.)

## Sign in (once)

1. In the Pollinations tab, click **Sign in with Pollinations**.
2. Your browser opens the Pollinations approval page with a short code
   (the panel shows the same code). Sign in there, review the budget
   and expiry, and approve.
3. Back in Blender the panel shows your username. The scoped key is
   stored in the add-on preferences; you can revoke it any time at
   [enter.pollinations.ai](https://enter.pollinations.ai), and the
   **×** button in the panel forgets it locally.

No account yet? The approval page walks you through creating one.

## Workflow

Everything happens in the **Pollinations** sidebar tab. Generation runs
in the background — Blender stays responsive, and the panel shows the
status until the image is applied.

### Texture

1. Select a mesh (give it a UV map first if it has none).
2. Workflow: **Texture**. Prompt e.g. `weathered oak planks`.
3. **Generate**. The image is saved to disk, loaded, packed into the
   .blend, and wired into the active material's Principled BSDF
   **Base Color**. The prompt is automatically steered toward a
   seamless, flat-lit, tileable albedo.

### Reference image

1. Workflow: **Reference image**. Prompt e.g.
   `medieval market stall, three-quarter view`.
2. **Generate**. The picture appears in the scene as a selected image
   empty you can move, scale and model against.

### Environment (HDRI)

1. Workflow: **Environment (HDRI)**. Prompt e.g.
   `golden hour over a pine forest clearing`.
2. **Generate**. A 2048×1024 equirectangular panorama is set as the
   world environment texture, so it lights and backgrounds the scene.
   Note: image models output regular 8-bit pictures, so this is an
   LDR panorama rather than a true high-dynamic-range file — great for
   look-dev and backgrounds, with less lighting range than a captured
   HDRI.

### Models, size, seed

- **Model**: quest-credit eligible image models only (verified against
  [gen.pollinations.ai/models](https://gen.pollinations.ai/models),
  `paid_only: false`): Z-Image Turbo (default), FLUX.1 Schnell,
  FLUX.2 Klein 4B, FLUX 1.1 Pro, MAI Image 2.7 Flash, MOSS Image.
  Want something else? Put any model id in the preferences under
  **Custom model** — models outside the list may need paid Pollen.
- **Size**: 512² up to 2048², plus wide/tall. Environments are always
  2048×1024.
- **Seed**: same prompt + seed reproduces an image; `-1` is random.

Generated files are saved under `~/Pictures/PollinationsBlender`
(change it in the preferences) and also packed into the .blend, so
sharing the file keeps the textures.

## How it works

- `pollinations_api.py` — the whole Pollinations client (device-flow
  sign-in, `GET /image/{prompt}` generation), with no Blender imports,
  so it is unit-testable on its own: `python3 -m unittest discover -s tests`
- `__init__.py` — panel, operators and scene placement. Network calls
  run on worker threads; a `bpy.app.timers` callback applies results on
  the main thread, so the UI never freezes.
- No third-party dependencies: Python standard library only.

## Troubleshooting

- **"Blender online access is disabled"** — enable **Preferences →
  System → Network → Allow Online Access**.
- **Sign-in rejected / 401** — the key expired or was revoked; sign in
  again from the panel.
- **"Not enough Pollen"** — top up or earn quest credit at
  [enter.pollinations.ai/quests](https://enter.pollinations.ai/quests),
  or pick one of the panel models, which run on quest credit.
- **Texture not visible** — check the mesh has a UV map and the
  viewport shading is Material Preview or Rendered.

## License

GPL-3.0-or-later. Built for Pollinations quest
[#22484](https://github.com/pollinations/pollinations/issues/22484).
