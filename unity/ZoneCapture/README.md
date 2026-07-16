# Zone Capture — recreate M&M zones in the real Unity engine

The Python extractor (`client_re/zone_geometry.py`) only reassembles colliders offline
and resolves ~30% of meshes. To see the **actual zones** — correct transforms, real
terrain, real shaders/materials — load the client's own Addressable bundles into a
matching Unity Editor and let the engine instantiate the scenes. This folder has the
runtime loader + top-down capture script.

## Why this is faithful

The shipped bundles target `StandaloneWindows64` and Unity **6000.0.59f2**. A Unity
Editor of that exact version on Windows loads them directly via the raw `AssetBundle`
API — meshes, terrain, materials and the compiled Windows shader variants all bind
natively. No reconstruction, no missing geometry.

**Render pipeline: HDRP.** The game uses the High Definition Render Pipeline (its shader
bundle ships `HDRP/Lit`), so the capture project MUST be an HDRP project of the matching
version — otherwise every material renders pink. Use Unity Hub's **High Definition 3D**
template (it pulls the matching HDRP package automatically).

## Steps

### 1. Strip the custom bundle header
The client prefixes each bundle with an 8-byte `\x00MnM\x01` header that Unity rejects.
Strip the whole Addressables folder (scene bundles **and** their dependency bundles) to
a working dir:

```bash
# everything (all 4 regions, ~5 GB):
python client_re/strip_bundles.py --out D:/mnm_stripped

# or just one region + shared deps to start (~2.3 GB):
python client_re/strip_bundles.py --out D:/mnm_stripped --only zone_sea
```

### 2. Install the matching Unity Editor
Unity Hub → Installs → Install Editor → **6000.0.59f2** (must match exactly; bundles are
version-locked). (Already installed via the silent installer if you ran that path.)

### 3. Make an HDRP project and add the script
- New project using the **High Definition 3D (HDRP)** template in 6000.0.59f2 (HDRP is
  required — see above; the wrong pipeline renders everything pink).
- Copy `Assets/Scripts/ZoneCaptureRuntime.cs` from here into the project's `Assets/Scripts/`.
- Create an empty scene, add an empty GameObject, attach **ZoneCaptureRuntime**.

- Also copy `Assets/Editor/ZoneCaptureBatch.cs` into the project's `Assets/Editor/` for
  the headless path below.

### 4. Run — headless (recommended) or interactive

**Headless / terminal (proven).** Close the Editor first (one Unity instance per project)
but keep **Unity Hub running** (it brokers the license for CLI). Then:

```powershell
$env:MNM_BUNDLES="C:\Users\84dan\mnm_stripped"
$env:MNM_OUTPUT="C:\Users\84dan\mnm_zone_maps"
$env:MNM_QUIT="1"                      # exit the editor when done
& "C:\Program Files\Unity\Hub\Editor\6000.0.59f2\Editor\Unity.exe" `
    -projectPath "C:\Users\84dan\MnMZoneCapture\MnMZoneCapture" `
    -batchmode -executeMethod ZoneCaptureBatch.Run -logFile "C:\Users\84dan\mnm_capture.log"
```

It enters Play mode, loads all dependency bundles + each scene, and writes one top-down
PNG per scene (`OrcIsland.png`, `ShallowShoals.png`, `GrimtideSanctum.png`, …). Watch
`mnm_capture.log` for `[ZoneCapture]` lines; it self-quits on `DONE`.

**Interactive.** Add an empty GameObject with **ZoneCaptureRuntime**, set Bundles/Output
folders, press **Play**.

### Exposure
Scenes range from dark dungeons to bright daylight islands, so a single fixed exposure
can't serve all. The script defaults to **HDRP Automatic exposure, Average metering**
(each scene's mean luminance → mid-grey) which gives consistent, readable maps. Force a
specific look with `MNM_EV=<ev>` (Fixed exposure at that EV100).

## Troubleshooting

- **"Another Unity instance is running"** → close the Editor (Hub may have auto-opened it
  on project creation); keep Hub itself open.
- **`0 entitlements` / license error** → Unity Hub must be **running and signed in** to
  broker the license for CLI launches.
- **Pink / magenta surfaces** → mostly pipeline mismatch (must be **HDRP**), but a few
  remain even correct: a custom game shader not present in the bundles (only `HDRP/Lit`
  ships; the rest come from the HDRP package). Cosmetic.
- **Scene stalls after first load** → the driver must `DontDestroyOnLoad` (Single-mode
  loads destroy the previous scene); already handled in the script.
- **Scene won't load** → Unity version mismatch. Confirm 6000.0.59f2 exactly.
- **Want it in the web viewer?** Export each scene to glTF instead of a PNG, then point
  `site/maps/geometry.js` at the glTF (in progress).
