// ZoneExplore.cs
//
// Interactive single-zone viewer. Loads ONE real game scene from the stripped bundles in
// Play mode and drops you in with a free-fly camera so you can explore the actual zone in
// the engine. Pick the zone with the `sceneName` field (or MNM_SCENE env var).
//
// USE
//   - Open the HDRP project, open Assets/Explore.unity (created by ZoneExploreSetup), press Play.
//   - Fly: hold RIGHT MOUSE to look, WASD to move, Q/E down/up, Shift = faster, scroll = speed.
//   - Or just use the Scene view (Play mode) with Unity's normal flythrough (RMB + WASD).
//   - Change `Scene Name` in the Inspector and re-Play to load a different zone:
//     OrcIsland, ShallowShoals, GrimtideSanctum, HiddenGrotto, KingPyrotrsFortress.

using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using UnityEngine.SceneManagement;

public class ZoneExplore : MonoBehaviour
{
    [Header("What to load")]
    public string bundlesFolder = @"C:\Users\84dan\mnm_stripped";
    public string sceneName = "ShallowShoals";

    [Header("Fly controls")]
    public float moveSpeed = 200f;
    public float lookSpeed = 2.5f;

    readonly List<AssetBundle> _loaded = new List<AssetBundle>();
    Camera _cam;
    float _yaw, _pitch;
    bool _legacyInput;

    IEnumerator Start()
    {
        bundlesFolder = Environment.GetEnvironmentVariable("MNM_BUNDLES") ?? bundlesFolder;
        sceneName = Environment.GetEnvironmentVariable("MNM_SCENE") ?? sceneName;
        DontDestroyOnLoad(gameObject);

        // Detect whether the legacy Input Manager is usable (HDRP template may be set to the
        // new Input System only). If not, the Scene view is still fully navigable.
        try { Input.GetKey(KeyCode.W); _legacyInput = true; }
        catch { _legacyInput = false; Debug.LogWarning("[ZoneExplore] legacy Input off; navigate via the Scene view (RMB + WASD)."); }

        SetupExposure();
        SetupCamera();

        if (!Directory.Exists(bundlesFolder)) { Debug.LogError($"[ZoneExplore] bundlesFolder missing: {bundlesFolder}"); yield break; }

        Debug.Log("[ZoneExplore] loading dependency bundles...");
        foreach (var f in Directory.GetFiles(bundlesFolder, "*.bundle"))
        {
            if (Path.GetFileName(f).Contains("scenes_all")) continue;
            var b = AssetBundle.LoadFromFile(f);
            if (b != null) _loaded.Add(b);
            yield return null;
        }

        string scenePath = null;
        foreach (var f in Directory.GetFiles(bundlesFolder, "*scenes_all*.bundle"))
        {
            var b = AssetBundle.LoadFromFile(f);
            if (b == null) continue;
            _loaded.Add(b);
            foreach (var sp in b.GetAllScenePaths())
                if (Path.GetFileNameWithoutExtension(sp).Equals(sceneName, StringComparison.OrdinalIgnoreCase))
                    scenePath = sp;
        }
        if (scenePath == null) { Debug.LogError($"[ZoneExplore] scene '{sceneName}' not found in bundles"); yield break; }

        Debug.Log($"[ZoneExplore] loading scene '{sceneName}' ...");
        var op = SceneManager.LoadSceneAsync(scenePath, LoadSceneMode.Single);
        while (!op.isDone) yield return null;
        for (int i = 0; i < 8; i++) yield return null;

        if (TryBounds(out var b2))
        {
            _cam.transform.position = b2.center + new Vector3(0f, b2.size.y * 0.6f + 50f, -b2.size.z * 0.55f);
            _cam.transform.LookAt(b2.center);
            _yaw = _cam.transform.eulerAngles.y;
            _pitch = _cam.transform.eulerAngles.x;
            moveSpeed = Mathf.Max(b2.size.magnitude * 0.04f, 50f);
            _cam.farClipPlane = Mathf.Max(b2.size.magnitude * 3f, 5000f);
        }
        Debug.Log($"[ZoneExplore] '{sceneName}' ready. " +
                  (_legacyInput ? "Hold RMB to look, WASD move, Q/E down/up, Shift faster, scroll = speed."
                                : "Navigate via the Scene view (RMB + WASD)."));
    }

    void SetupCamera()
    {
        var go = new GameObject("ExploreCam");
        go.transform.SetParent(transform);
        _cam = go.AddComponent<Camera>();
        _cam.nearClipPlane = 0.5f;
        _cam.farClipPlane = 20000f;
        _cam.tag = "MainCamera";
        var t = Type.GetType("UnityEngine.Rendering.HighDefinition.HDAdditionalCameraData, Unity.RenderPipelines.HighDefinition.Runtime");
        if (t != null && go.GetComponent(t) == null) go.AddComponent(t);
    }

    void Update()
    {
        if (_cam == null || !_legacyInput) return;
        var t = _cam.transform;
        float spd = moveSpeed * (Input.GetKey(KeyCode.LeftShift) ? 6f : 1f) * Time.deltaTime;
        if (Input.GetKey(KeyCode.W)) t.position += t.forward * spd;
        if (Input.GetKey(KeyCode.S)) t.position -= t.forward * spd;
        if (Input.GetKey(KeyCode.A)) t.position -= t.right * spd;
        if (Input.GetKey(KeyCode.D)) t.position += t.right * spd;
        if (Input.GetKey(KeyCode.E)) t.position += Vector3.up * spd;
        if (Input.GetKey(KeyCode.Q)) t.position -= Vector3.up * spd;
        if (Input.GetMouseButton(1))
        {
            _yaw += Input.GetAxis("Mouse X") * lookSpeed;
            _pitch = Mathf.Clamp(_pitch - Input.GetAxis("Mouse Y") * lookSpeed, -89f, 89f);
            t.rotation = Quaternion.Euler(_pitch, _yaw, 0f);
        }
        float sc = Input.mouseScrollDelta.y;
        if (Mathf.Abs(sc) > 0.01f) moveSpeed = Mathf.Clamp(moveSpeed * (1f + sc * 0.1f), 10f, 100000f);
    }

    static bool TryBounds(out Bounds bounds)
    {
        bounds = new Bounds();
        bool any = false;
        foreach (var r in FindObjectsByType<Renderer>(FindObjectsSortMode.None))
        {
            if (r == null || !r.enabled || !r.gameObject.activeInHierarchy) continue;
            if (r.bounds.size.sqrMagnitude <= 0f) continue;
            if (any) bounds.Encapsulate(r.bounds); else { bounds = r.bounds; any = true; }
        }
        foreach (var ter in FindObjectsByType<Terrain>(FindObjectsSortMode.None))
        {
            if (ter == null || ter.terrainData == null) continue;
            var tb = new Bounds(ter.transform.position + ter.terrainData.size * 0.5f, ter.terrainData.size);
            if (any) bounds.Encapsulate(tb); else { bounds = tb; any = true; }
        }
        return any;
    }

    void SetupExposure()
    {
        var go = new GameObject("ExploreExposure");
        go.transform.SetParent(transform);
        var vol = go.AddComponent<Volume>();
        vol.isGlobal = true;
        vol.priority = 10000f;
        var profile = ScriptableObject.CreateInstance<VolumeProfile>();
        vol.profile = profile;
        var exp = profile.Add<Exposure>(true);
        exp.mode.Override(ExposureMode.Automatic);
        exp.meteringMode.Override(MeteringMode.Average);
        exp.adaptationMode.Override(AdaptationMode.Progressive); // smooth while flying
        exp.limitMin.Override(-4f);
        exp.limitMax.Override(18f);
    }

    void OnDestroy()
    {
        foreach (var b in _loaded) if (b != null) b.Unload(true);
        _loaded.Clear();
    }
}
