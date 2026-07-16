// ZoneExploreSetup.cs (Editor)
//
// One-time scaffold: creates Assets/Explore.unity containing a configured ZoneExplore
// driver, so you can just open that scene and press Play. Run headless with:
//   Unity.exe -projectPath <proj> -batchmode -quit -executeMethod ZoneExploreSetup.Create
// (env MNM_BUNDLES / MNM_SCENE override the defaults baked into the scene).

using System;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class ZoneExploreSetup
{
    public static void Create()
    {
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var go = new GameObject("ZoneExplore");
        var ze = go.AddComponent<ZoneExplore>();
        ze.bundlesFolder = Environment.GetEnvironmentVariable("MNM_BUNDLES") ?? ze.bundlesFolder;
        ze.sceneName = Environment.GetEnvironmentVariable("MNM_SCENE") ?? ze.sceneName;

        bool ok = EditorSceneManager.SaveScene(scene, "Assets/Explore.unity");
        Debug.Log($"[ZoneExploreSetup] wrote Assets/Explore.unity ({(ok ? "ok" : "FAILED")}); " +
                  $"bundles={ze.bundlesFolder} scene={ze.sceneName}");
        AssetDatabase.SaveAssets();
    }
}
