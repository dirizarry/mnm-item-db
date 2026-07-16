# Local World Explorer ("Creative Mode")

Open and walk/fly around the **Monsters & Memories** zones using assets from your own
local install. This is a **single-player, local-only viewer** — not a server, not gameplay,
not for redistribution. It reconstructs the game's real scenes (terrain, props, textures,
lighting) into a Unity project you drive with a free-fly camera.

The route is: **strip bundle headers → AssetRipper reconstructs scenes → open in Unity 6 →
add `FlyCamera` → explore.** All the heavy lifting (mesh/material/texture/scene
reconstruction) is done by AssetRipper; the only code we add is one camera script.

## Prerequisites

- **Game install** at `%LOCALAPPDATA%\Monsters & Memories\mnm` (auto-detected), or set
  `MNM_INSTALL` to the folder containing `mnm.exe`. Path logic: `client_re/paths.py`.
- **Unity `6000.0.59f2`** (Unity 6) installed via Unity Hub. This is the **exact** version
  the bundles were built with (read from the bundle headers); a mismatched editor causes
  import errors.
- **AssetRipper** — latest GUI build with Unity 6 / `6000.x` support.
- **Disk:** budget ~10–15 GB. A single region's stripped payload is already large because
  every scene depends on the shared `duplicateassetisolation` bundle (~1.5 GB). Example:
  `zone_sea` alone strips to **2.31 GB** (289 MB scene + globals + the 1.5 GB shared dedup).

## Step 1 — Strip the MnM bundle headers (existing tool)

Every Addressable bundle is prefixed with a custom `\x00MnM\x01` header before the
`UnityFS` magic, which makes AssetRipper/Unity reject it. `strip_bundles.py` copies the
folder with that header removed. It always keeps the shared/global dependency bundles
(globals, shaders, `duplicateassetisolation`, `defaultlocalgroup`, `modelparts`, …) because
scenes can't resolve without them.

```bash
# Smoke test: list what would be written for the smallest region, no writes.
python client_re/strip_bundles.py --out D:/mnm_stripped --only zone_sea --dry-run

# Strip just the sea region (smallest scene bundle, best first pass).
python client_re/strip_bundles.py --out D:/mnm_stripped --only zone_sea

# Once the full pipeline works end-to-end, do every region.
python client_re/strip_bundles.py --out D:/mnm_stripped
```

Regions: `sea` (smallest), `calafrey`, `szuur` (largest, ~1.8 GB scene), `other`.

## Step 2 — Reconstruct the project with AssetRipper

1. Launch AssetRipper; set the export Unity version to **`6000.0.59f2`**.
2. Open the **folder** `D:/mnm_stripped` (point it at the whole folder, not a single
   bundle — it needs the scene bundle *plus* its dependencies, which is why we kept them).
3. **Export → Export as Unity Project** to e.g. `D:/mnm_unity`.
4. Expect reconstructed `.unity` scenes named after the in-game scenes (e.g. `BurntShrub`,
   `Rock_001_Nodelink_Top`, `OrcIsland`), with materials/textures/props wired up.

## Step 3 — Open in Unity 6 and load a zone

1. Open `D:/mnm_unity` in Unity `6000.0.59f2`.
2. Let it import — the first pass is slow (the ~266 MB `globaltextures` set and shaders
   land here).
3. Open a zone scene from `Assets/.../Scenes/`.
4. **Shader triage:** custom shaders compiled through IL2CPP may import as stubs (objects
   show up magenta). That's expected for v1 — reassign a Standard/URP material; geometry +
   albedo textures are what matter for exploring.

## Step 4 — Add the fly camera

1. Copy [`client_re/unity/FlyCamera.cs`](unity/FlyCamera.cs) into the Unity project's
   `Assets/` folder (this repo keeps the canonical copy; the Unity project stays out of git).
2. Add the `FlyCamera` component to the scene's Main Camera (it `RequireComponent`s a
   `Camera`).
3. Press **Play**. Controls:
   - Hold **Right Mouse** to look, **WASD** to move
   - **Space / Ctrl** up / down (fly), **Shift** sprint, **Wheel** adjusts speed
   - **G** toggles Fly ↔ Walk (Walk adds gravity + ground-snap), **Esc** frees the cursor
4. **Scale tuning:** zones span tens of thousands of units (see
   `data/client/geometry/*.json` bounding boxes). If you crawl, raise `MoveSpeed`; the
   script already pushes the camera far-clip plane out to 100k.

## Verification checklist

1. Stripper prints `N stripped` with a multi-hundred-MB payload for `zone_sea`.
2. AssetRipper loads `D:/mnm_stripped` without "unsupported version" errors and exports.
3. The sea zone scene opens and renders textured terrain + props (some magenta = shader
   fallback, acceptable).
4. Play mode: `FlyCamera` flies/walks through the zone with RMB-look + WASD.
5. Repeat the no-`--only` strip and export for the remaining regions.

## Guardrails

- **Local and personal only.** This views assets from *your* install. Do not redistribute
  reconstructed assets or host the ripped world publicly.
- **Nothing ripped is committed.** `.gitignore` excludes stripped bundles and the Unity
  project. Only `FlyCamera.cs` and this doc are tracked.

## Known limitations

- **Shaders:** custom IL2CPP shaders may not fully reconstruct → manual material reassign.
- **Animated/skinned content:** NPCs and equipment (`Avatar` + `SkinnedMeshRenderer`) may
  import static or not at all — out of scope for a world walkthrough.
- **Time/disk:** full multi-region export is large; first Unity import is slow.

## How this fits the rest of the RE work

The web pipeline (`client_re/zone_geometry.py` → MNMZ → `site/maps/geometry.js`) extracts
only **walkable collider/terrain shells** (height-colored, no textures) for the in-browser
map viewer. This Unity route is the full-fidelity counterpart: same source bundles, but the
real textured scenes instead of collision geometry. Use the web viewer for lightweight
shareable maps; use this for actually walking the world.
