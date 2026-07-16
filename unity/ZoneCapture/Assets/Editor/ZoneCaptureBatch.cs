// ZoneCaptureBatch.cs  (Editor)
//
// Headless entry point for terminal capture. Run with:
//   Unity.exe -projectPath <proj> -batchmode -executeMethod ZoneCaptureBatch.Run -logFile -
// (NOT -quit: ZoneCaptureRuntime calls EditorApplication.Exit(0) itself when done;
//  NOT -nographics: HDRP must render.)
//
// Reads MNM_BUNDLES / MNM_OUTPUT / MNM_QUIT env vars (consumed in the runtime).

using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class ZoneCaptureBatch
{
    public static void Run()
    {
        // Fresh empty scene holding the capture driver, then enter Play mode so the
        // bundled game scenes can be loaded at runtime (only possible in play mode).
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var go = new GameObject("ZoneCapture");
        go.AddComponent<ZoneCaptureRuntime>();
        Debug.Log("[ZoneCaptureBatch] driver placed; entering play mode...");
        EditorApplication.EnterPlaymode();
    }
}
