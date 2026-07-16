// ZoneCaptureRuntime.cs
//
// Loads the (header-stripped) Monsters & Memories Addressable bundles directly via
// the raw AssetBundle API in a matching Unity 6000.0.59f2 project, opens each real
// zone scene, and bakes a top-down orthographic PNG of it. Because the engine itself
// instantiates the scene, every transform / terrain / collider / material resolves
// natively -- the output is the actual zone, not a reconstruction.
//
// SETUP
//   1. Unity Hub -> install 6000.0.59f2 (must match the game build exactly).
//   2. New 3D (URP or Built-in) project in that version.
//   3. Drop this file under Assets/Scripts/. Make an empty scene, add an empty
//      GameObject, attach this component.
//   4. Set 'bundlesFolder' to your stripped-bundles dir (from strip_bundles.py) and
//      'outputFolder' to where PNGs should go.
//   5. Press Play. It loads every dependency bundle, then each scene bundle, captures
//      one PNG per scene, and logs progress. Stops itself when done.
//
// NOTES
//   - Scenes can only be loaded from a bundle at runtime (Play mode), hence a
//     MonoBehaviour rather than an Editor menu.
//   - Load ALL non-scene bundles first so materials/shaders/meshes resolve before any
//     scene loads. The shipped Windows shader variants render fine in-Editor on Windows.
//   - Increase 'settleFrames' if terrain/streaming hasn't popped in before capture.

using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using UnityEngine.SceneManagement;

public class ZoneCaptureRuntime : MonoBehaviour
{
    [Header("Paths")]
    [Tooltip("Folder of header-stripped .bundle files (from client_re/strip_bundles.py)")]
    public string bundlesFolder = @"D:\mnm_stripped";
    [Tooltip("Where to write captured PNGs")]
    public string outputFolder = @"D:\mnm_zone_maps";

    [Header("Capture")]
    public int imageSize = 2048;
    [Tooltip("Frames to wait after a scene loads before capturing (terrain/streaming)")]
    public int settleFrames = 8;
    [Tooltip("Extra world-unit padding around the scene bounds")]
    public float padding = 10f;
    [Tooltip("Also drop a perspective hero shot alongside the top-down map")]
    public bool alsoPerspective = false;
    [Tooltip("Exit the Editor when done (set by MNM_QUIT=1 for batch automation)")]
    public bool quitWhenDone = false;

    readonly List<AssetBundle> _loaded = new List<AssetBundle>();

    IEnumerator Start()
    {
        // Batch automation overrides via environment variables.
        bundlesFolder = Environment.GetEnvironmentVariable("MNM_BUNDLES") ?? bundlesFolder;
        outputFolder = Environment.GetEnvironmentVariable("MNM_OUTPUT") ?? outputFolder;
        if (Environment.GetEnvironmentVariable("MNM_QUIT") == "1") quitWhenDone = true;

        // CRITICAL: each game scene loads in Single mode, which destroys the previous
        // scene -- including this driver. Survive scene loads so the coroutine keeps
        // running across all zones (otherwise it halts after the first load).
        DontDestroyOnLoad(gameObject);

        SetupFixedExposure();

        Directory.CreateDirectory(outputFolder);

        if (!Directory.Exists(bundlesFolder))
        {
            Debug.LogError($"[ZoneCapture] bundlesFolder not found: {bundlesFolder}");
            yield break;
        }

        var allBundles = new List<string>(Directory.GetFiles(bundlesFolder, "*.bundle"));
        var sceneBundles = new List<string>();
        var depBundles = new List<string>();
        foreach (var f in allBundles)
        {
            // zone_*_scenes_all_* are the scene bundles; everything else is a dependency.
            if (Path.GetFileName(f).Contains("scenes_all")) sceneBundles.Add(f);
            else depBundles.Add(f);
        }

        Debug.Log($"[ZoneCapture] {depBundles.Count} dependency bundles, " +
                  $"{sceneBundles.Count} scene bundles");

        // 1) Load every dependency bundle so scene references resolve.
        foreach (var dep in depBundles)
        {
            var b = AssetBundle.LoadFromFile(dep);
            if (b != null) _loaded.Add(b);
            else Debug.LogWarning($"[ZoneCapture] failed to load dep {Path.GetFileName(dep)}");
            yield return null;
        }

        // 2) For each scene bundle, capture every scene it contains.
        int captured = 0;
        foreach (var sb in sceneBundles)
        {
            var bundle = AssetBundle.LoadFromFile(sb);
            if (bundle == null) { Debug.LogWarning($"[ZoneCapture] no load {sb}"); continue; }
            _loaded.Add(bundle);

            var scenePaths = bundle.GetAllScenePaths();
            Debug.Log($"[ZoneCapture] {Path.GetFileName(sb)} -> {scenePaths.Length} scenes");

            foreach (var scenePath in scenePaths)
            {
                string sceneName = Path.GetFileNameWithoutExtension(scenePath);
                Debug.Log($"[ZoneCapture] loading scene '{sceneName}' ...");
                AsyncOperation op = null;
                try { op = SceneManager.LoadSceneAsync(scenePath, LoadSceneMode.Single); }
                catch (Exception e) { Debug.LogError($"[ZoneCapture] load threw {sceneName}: {e}"); }
                if (op == null) { Debug.LogWarning($"[ZoneCapture] could not load {scenePath}"); continue; }
                while (!op.isDone) yield return null;
                for (int i = 0; i < settleFrames; i++) yield return null;

                Bounds b = new Bounds();
                bool ok = false;
                try { ok = TryComputeSceneBounds(out b); }
                catch (Exception e) { Debug.LogError($"[ZoneCapture] bounds threw {sceneName}: {e}"); }
                if (!ok) { Debug.LogWarning($"[ZoneCapture] no renderers in {sceneName}, skipping"); continue; }
                Debug.Log($"[ZoneCapture] '{sceneName}' loaded; bounds center={b.center} size={b.size}; rendering");

                yield return CaptureCo(b, Path.Combine(outputFolder, sceneName + ".png"), true);
                if (alsoPerspective)
                    yield return CaptureCo(b, Path.Combine(outputFolder, sceneName + "_persp.png"), false);
                captured++;
                Debug.Log($"[ZoneCapture] captured '{sceneName}' ({captured})");
                yield return null;
            }
        }

        Debug.Log($"[ZoneCapture] DONE -- {captured} scene(s) -> {outputFolder}");

#if UNITY_EDITOR
        if (quitWhenDone) UnityEditor.EditorApplication.Exit(0);
#endif
    }

    // Encapsulate all Renderers + Terrains in the active scene.
    static bool TryComputeSceneBounds(out Bounds bounds)
    {
        bounds = new Bounds();
        bool any = false;
        foreach (var r in FindObjectsByType<Renderer>(FindObjectsSortMode.None))
        {
            if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) continue;
            var rb = r.bounds;
            if (rb.size.sqrMagnitude <= 0f) continue;
            if (any) bounds.Encapsulate(rb);
            else { bounds = rb; any = true; }
        }
        foreach (var t in FindObjectsByType<Terrain>(FindObjectsSortMode.None))
        {
            if (t == null || t.terrainData == null) continue;
            var tb = new Bounds(t.transform.position + t.terrainData.size * 0.5f, t.terrainData.size);
            if (any) bounds.Encapsulate(tb);
            else { bounds = tb; any = true; }
        }
        return any;
    }

    // Render a configured camera by letting the (HDRP) pipeline draw it over a few
    // frames -- avoids SubmitRenderRequest hangs and the batch-mode WaitForEndOfFrame
    // deadlock (we only ever 'yield return null').
    IEnumerator CaptureCo(Bounds b, string outPath, bool topDown)
    {
        var camGO = new GameObject("CaptureCam");
        var cam = camGO.AddComponent<Camera>();
        TryAddHdrpCameraData(camGO);
        var rt = new RenderTexture(imageSize, imageSize, 24, RenderTextureFormat.ARGB32);
        cam.targetTexture = rt;
        cam.clearFlags = CameraClearFlags.SolidColor;
        cam.backgroundColor = new Color(0.07f, 0.07f, 0.09f);

        if (topDown)
        {
            cam.orthographic = true;
            cam.orthographicSize = Mathf.Max(b.size.x, b.size.z) * 0.5f + padding;
            cam.transform.position = new Vector3(b.center.x, b.max.y + 50f, b.center.z);
            cam.transform.rotation = Quaternion.Euler(90f, 0f, 0f);
            cam.nearClipPlane = 0.3f;
            cam.farClipPlane = b.size.y + 400f;
        }
        else
        {
            float d = Mathf.Max(b.size.x, b.size.z) * 0.9f;
            cam.transform.position = b.center + new Vector3(d, d * 0.8f, d);
            cam.transform.LookAt(b.center);
            cam.nearClipPlane = 0.3f;
            cam.farClipPlane = d * 8f;
        }

        // Let the pipeline render this camera a few times.
        for (int i = 0; i < 5; i++) yield return null;

        var prev = RenderTexture.active;
        RenderTexture.active = rt;
        var tex = new Texture2D(imageSize, imageSize, TextureFormat.RGBA32, false);
        tex.ReadPixels(new Rect(0, 0, imageSize, imageSize), 0, 0);
        tex.Apply();
        try
        {
            File.WriteAllBytes(outPath, tex.EncodeToPNG());
            Debug.Log($"[ZoneCapture] wrote {Path.GetFileName(outPath)}");
        }
        catch (Exception e) { Debug.LogError($"[ZoneCapture] write failed {outPath}: {e}"); }

        RenderTexture.active = prev;
        cam.targetTexture = null;
        Destroy(tex);
        Destroy(camGO);
        rt.Release();
        Destroy(rt);
    }

    // Normalize exposure across wildly different scenes (dark dungeon vs bright daylight
    // island). A single fixed EV can't serve both, so default to HDRP Automatic exposure
    // with Average metering: each scene's mean luminance is mapped to mid-grey, so dark
    // interiors brighten and bright terrain stops blowing out -- consistently.
    // Override to a fixed EV with MNM_EV if you want a specific look. Parented to this
    // DontDestroyOnLoad driver so it persists across Single-mode scene loads.
    void SetupFixedExposure()
    {
        var go = new GameObject("CaptureExposure");
        go.transform.SetParent(transform);
        var vol = go.AddComponent<Volume>();
        vol.isGlobal = true;
        vol.priority = 10000f;
        var profile = ScriptableObject.CreateInstance<VolumeProfile>();
        vol.profile = profile;
        var exp = profile.Add<Exposure>(true);

        var s = Environment.GetEnvironmentVariable("MNM_EV");
        if (!string.IsNullOrEmpty(s) && float.TryParse(s, out var ev))
        {
            exp.mode.Override(ExposureMode.Fixed);
            exp.fixedExposure.Override(ev);
            Debug.Log($"[ZoneCapture] fixed exposure EV={ev}");
        }
        else
        {
            exp.mode.Override(ExposureMode.Automatic);
            exp.meteringMode.Override(MeteringMode.Average);
            exp.adaptationMode.Override(AdaptationMode.Fixed); // instant, no temporal lag
            exp.limitMin.Override(-4f);
            exp.limitMax.Override(18f);
            Debug.Log("[ZoneCapture] automatic exposure (average metering, instant)");
        }
    }

    // HDRP needs HDAdditionalCameraData for a camera to render correctly. Add via
    // reflection so this script also compiles in non-HDRP projects.
    static void TryAddHdrpCameraData(GameObject camGO)
    {
        var t = Type.GetType("UnityEngine.Rendering.HighDefinition.HDAdditionalCameraData, Unity.RenderPipelines.HighDefinition.Runtime");
        if (t != null && camGO.GetComponent(t) == null) camGO.AddComponent(t);
    }

    void OnDestroy()
    {
        foreach (var b in _loaded) if (b != null) b.Unload(true);
        _loaded.Clear();
    }
}
