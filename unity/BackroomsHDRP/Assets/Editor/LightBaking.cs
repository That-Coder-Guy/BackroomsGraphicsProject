using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using UnityEngine.SceneManagement;
using Debug = UnityEngine.Debug;
using Object = UnityEngine.Object;

/// <summary>
/// Baked lighting, which stops the ceiling lights' light from passing through walls. The realtime area
/// lights cast no shadows, so their light reaches the far side of walls.
/// </summary>
public static class LightBaking
{
    // Lightmap resolution in texels per meter of world surface
    const float TexelsPerMeter = 10f;
    // Number of direct light rays traced per texel
    const int DirectSamples = 64;
    // Number of indirect bounce rays traced per texel
    const int IndirectSamples = 512;
    // Maximum number of times light bounces off surfaces
    const int Bounces = 1;

    /// <summary>
    /// Makes Assets/Scenes/&lt;tag&gt;_baked.unity from the scene of the map named by -bakeMap, and leaves
    /// the map's own scene as it is. The textured display gets lightmap UVs, the ceiling lights become
    /// baked lights with shadows, ray-traced GI is turned off for the camera, and the lightmaps are baked.
    /// Exits Unity with code 1 when -bakeMap is missing or the bake fails.
    /// </summary>
    public static void Bake()
    {
        // Read the target map tag passed through command line arguments
        string tag = Argument("-bakeMap");
        if (tag == null)
        {
            Debug.LogError("[LightBaking] no -bakeMap <tag>");
            EditorApplication.Exit(1);
            return;
        }

        Debug.Log($"[LightBaking] {tag}: {Bounces} bounce(s)");
        Stopwatch clock = Stopwatch.StartNew();

        // Open the original map scene and define the output path for the baked copy
        Scene scene = EditorSceneManager.OpenScene($"Assets/Scenes/{tag}.unity");
        string bakedPath = $"Assets/Scenes/{tag}_baked.unity";

        // Find the root map object in the scene
        GameObject textured = null;
        GameObject[] rootObjects = scene.GetRootGameObjects();
        for (int i = 0; i < rootObjects.Length; i++)
        {
            if (rootObjects[i].name == tag)
            {
                textured = rootObjects[i];
                break;
            }
        }

        // Unpack the prefab so static flags applied by script are saved properly
        PrefabUtility.UnpackPrefabInstance(textured, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);

        // Create a folder to store copied meshes with generated lightmap UVs
        string meshDir = $"Assets/Scenes/{tag}_baked_meshes";
        Directory.CreateDirectory(meshDir);

        // Loop through every mesh in the map to prepare it for lightmap baking
        MeshFilter[] meshFilters = textured.GetComponentsInChildren<MeshFilter>(true);
        for (int i = 0; i < meshFilters.Length; i++)
        {
            MeshFilter meshFilter = meshFilters[i];
            MeshRenderer renderer = meshFilter.GetComponent<MeshRenderer>();

            // Skip glowing light lenses since area lights already provide their illumination
            if (meshFilter.name.Contains("lights") || renderer == null)
            {
                continue;
            }

            // Duplicate the mesh asset so modifying UVs does not alter the original prefab
            Mesh mesh = Object.Instantiate(meshFilter.sharedMesh);
            UnwrapParam unwrap;
            UnwrapParam.SetDefaults(out unwrap);
            bool unwrapped = Unwrapping.GenerateSecondaryUVSet(mesh, unwrap);

            // Save the duplicated mesh to disk and assign it back to the object
            AssetDatabase.CreateAsset(mesh, $"{meshDir}/{meshFilter.name}.asset");
            meshFilter.sharedMesh = mesh;

            // Mark the object static so Unity includes it in global illumination baking
            GameObjectUtility.SetStaticEditorFlags(meshFilter.gameObject, StaticEditorFlags.ContributeGI);
            renderer.receiveGI = ReceiveGI.Lightmaps;

            bool hasUv2 = mesh.uv2.Length > 0;
            StaticEditorFlags currentFlags = GameObjectUtility.GetStaticEditorFlags(meshFilter.gameObject);
            Debug.Log($"[LightBaking] lightmap UVs: {meshFilter.name}, {mesh.vertexCount} vertices, " +
                      $"unwrapped {unwrapped}, has UV2 {hasUv2}, flags {currentFlags}");
        }

        AssetDatabase.SaveAssets();
        Debug.Log($"[LightBaking] UVs done after {clock.Elapsed.TotalSeconds:0} s");

        // Spawn physical ceiling lights and configure them as baked shadow casting lights
        BenchmarkRunner runner = Object.FindFirstObjectByType<BenchmarkRunner>();
        Transform lights = runner.SpawnFixtureLights();
        Light[] childLights = lights.GetComponentsInChildren<Light>();
        for (int i = 0; i < childLights.Length; i++)
        {
            childLights[i].lightmapBakeType = LightmapBakeType.Baked;
            childLights[i].shadows = LightShadows.Soft;
        }

        // Prevent the runner from spawning duplicate realtime lights at runtime
        runner.spawnFixtureLights = false;
        EditorUtility.SetDirty(runner);

        // Disable screen space global illumination on the camera since lighting is now baked
        HDAdditionalCameraData cameraData = runner.GetComponent<HDAdditionalCameraData>();
        cameraData.renderingPathCustomFrameSettings.SetEnabled(FrameSettingsField.SSGI, false);
        cameraData.renderingPathCustomFrameSettingsOverrideMask.mask[(uint)FrameSettingsField.SSGI] = true;
        EditorUtility.SetDirty(cameraData);

        // Save the modified scene under its new baked file path
        EditorSceneManager.SaveScene(scene, bakedPath);

        // Configure GPU lightmapper resolution sample counts and directional lightmap settings
        LightingSettings settings = new LightingSettings
        {
            name = tag + "_baked",
            bakedGI = true,
            realtimeGI = false,
            lightmapper = LightingSettings.Lightmapper.ProgressiveGPU,
            lightmapResolution = TexelsPerMeter,
            lightmapPadding = 4,
            lightmapMaxSize = 4096,
            directionalityMode = LightmapsMode.CombinedDirectional,
            maxBounces = Bounces,
            directSampleCount = DirectSamples,
            indirectSampleCount = IndirectSamples,
            ao = false,
            filteringMode = LightingSettings.FilterMode.Auto,
            lightmapCompression = LightmapCompression.HighQuality,
        };

        // Replace any existing lighting settings asset and assign the new configuration
        string settingsPath = $"Assets/Scenes/{tag}_baked_lighting.asset";
        AssetDatabase.DeleteAsset(settingsPath);
        AssetDatabase.CreateAsset(settings, settingsPath);
        Lightmapping.lightingSettings = settings;

        // Run the lightmap bake and measure how long it takes
        Stopwatch bakeClock = Stopwatch.StartNew();
        bool ok = Lightmapping.Bake();

        // Collect the pixel dimensions of each generated lightmap texture for logging
        LightmapData[] lightmaps = LightmapSettings.lightmaps;
        List<string> lightmapSizes = new List<string>();
        for (int i = 0; i < lightmaps.Length; i++)
        {
            Texture2D colorMap = lightmaps[i].lightmapColor;
            if (colorMap != null)
            {
                lightmapSizes.Add($"{colorMap.width}x{colorMap.height}");
            }
            else
            {
                lightmapSizes.Add("-");
            }
        }

        string statusText = ok ? "done" : "FAILED";
        string sizeSummary = string.Join(", ", lightmapSizes);
        Debug.Log($"[LightBaking] bake {statusText} in {bakeClock.Elapsed.TotalSeconds:0} s, " +
                  $"{lightmaps.Length} lightmaps {sizeSummary}");

        // Save the final baked scene and exit with an error code if baking failed
        EditorSceneManager.SaveScene(scene);
        Debug.Log($"[LightBaking] {bakedPath} saved, {clock.Elapsed.TotalSeconds:0} s in all");
        if (!ok)
        {
            EditorApplication.Exit(1);
        }
    }

    /// <summary>
    /// Reads the value that follows an option on Unity's command line.
    /// </summary>
    /// <param name="name">The option, such as -bakeMap.</param>
    /// <returns>The word after the option, or null when the option is not given.</returns>
    static string Argument(string name)
    {
        // Retrieve all command line arguments passed to the Unity executable
        string[] args = Environment.GetCommandLineArgs();

        // Search for the matching flag name and return the value immediately following it
        for (int i = 0; i + 1 < args.Length; i++)
        {
            if (args[i] == name)
            {
                return args[i + 1];
            }
        }

        return null;
    }
}
