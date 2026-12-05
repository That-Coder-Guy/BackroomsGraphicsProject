using System.IO;
using System.Linq;
using Unity.Formats.USD;
using UnityEditor;
using UnityEditor.Rendering.HighDefinition;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using USD.NET;

/// <summary>
/// The Unity steps of the pipeline, which src/run_unity_benchmark.py runs in batch mode one method
/// at a time. They import each composed map.usda as prefabs, put back what the USD import loses,
/// build one scene per map and build the player.
/// </summary>
public static class MapBuilder
{
    public const string MapsDir = "Assets/Maps";
    const float EmissiveNits = 1500f;
    const float PaletteNits = 8f;

    /// <summary>
    /// Lists the maps copied into the project.
    /// </summary>
    /// <returns>The name of every folder in Assets/Maps that holds a map.usda, sorted.</returns>
    public static string[] MapTags()
    {
        // Map folders only, because Assets/Maps also holds palette/ and texture_effects/
        return Directory.GetDirectories(MapsDir)
            .Where(d => File.Exists(Path.Combine(d, "map.usda")))
            .Select(Path.GetFileName).OrderBy(t => t).ToArray();
    }

    // The display variants of map.usda, which are the scene as built and the material view, where every
    // material has its own color and every face is outlined
    public static readonly string[] Displays = { "textured", "materials" };

    /// <summary>
    /// Where the prefab of one display of a map is saved.
    /// </summary>
    /// <param name="tag">The map's name, such as markov_121_101.</param>
    /// <param name="display">The display variant, textured or materials.</param>
    /// <returns>&lt;tag&gt;.prefab for the textured display, &lt;tag&gt;_&lt;display&gt;.prefab for the others, in the map's folder.</returns>
    public static string PrefabPath(string tag, string display)
    {
        return display == "textured" ? $"{MapsDir}/{tag}/{tag}.prefab" : $"{MapsDir}/{tag}/{tag}_{display}.prefab";
    }

    /// <summary>
    /// Imports both displays of every map as prefabs. Displays that already have a prefab are skipped.
    /// </summary>
    public static void ImportAll()
    {
        InitUsd.Initialize();
        foreach (var tag in MapTags())
            foreach (var display in Displays)
                ImportDisplay(tag, display);
        AssetDatabase.SaveAssets();
    }

    /// <summary>
    /// Imports one display variant of a map's map.usda with its materials and saves it as a prefab.
    /// Does nothing when the prefab already exists.
    /// </summary>
    /// <param name="tag">The map's name, such as markov_121_101.</param>
    /// <param name="display">The display variant to import, textured or materials.</param>
    static void ImportDisplay(string tag, string display)
    {
        var prefabPath = PrefabPath(tag, display);
        if (File.Exists(prefabPath)) return;

        var scene = USD.NET.Scene.Open($"{MapsDir}/{tag}/map.usda");
        // Pick the display variant on the session layer, so map.usda itself is not changed
        var stage = scene.Stage;
        stage.SetEditTarget(new pxr.UsdEditTarget(stage.GetSessionLayer()));
        stage.GetPrimAtPath(new pxr.SdfPath("/Map/Interior")).GetVariantSet("display").SetVariantSelection(display);
        // Full material import so the PreviewSurface textures become HDRP Lit materials
        var options = new SceneImportOptions
        {
            projectAssetPath = $"{MapsDir}/{tag}/",
            materialImportMode = MaterialImportMode.ImportPreviewSurface,
            changeHandedness = BasisTransformation.SlowAndSafe,
        };
        scene.Time = 1.0;
        var root = ImportHelpers.ImportSceneAsGameObject(scene, null, options);
        root.name = display == "textured" ? tag : $"{tag}_{display}";
        SceneImporter.SavePrefab(root, prefabPath, root.name, options);
        Object.DestroyImmediate(root);
        scene.Close();
    }

    /// <summary>
    /// Material fixes after the import. The Light material becomes a glowing panel lens, the broken
    /// imported mask map and clear coat are cleared, the texture effects are put back, and the
    /// material view's colors get their glow back.
    /// </summary>
    public static void FixMaterials()
    {
        foreach (var tag in MapTags())
        foreach (var display in Displays)
        {
            var path = PrefabPath(tag, display);
            if (!File.Exists(path)) continue;
            foreach (var mat in AssetDatabase.LoadAllAssetsAtPath(path).OfType<Material>())
            {
                switch (mat.name)
                {
                    case "Light":
                        var warm = new Color(1f, 0.95f, 0.8f);
                        mat.SetFloat("_UseEmissiveIntensity", 1f);
                        // Emissive intensity unit 0 is nits
                        mat.SetFloat("_EmissiveIntensityUnit", 0f);
                        mat.SetColor("_EmissiveColorLDR", warm);
                        mat.SetFloat("_EmissiveIntensity", EmissiveNits);
                        mat.SetColor("_EmissiveColor", warm * EmissiveNits);
                        mat.SetColor("_BaseColor", new Color(1f, 0.97f, 0.88f));
                        mat.globalIlluminationFlags = MaterialGlobalIlluminationFlags.RealtimeEmissive;
                        mat.SetFloat("_Smoothness", 0.1f);
                        break;
                    case "LightFrame": mat.SetFloat("_Smoothness", 0.2f); break;
                    default: mat.SetFloat("_Smoothness", 0.08f); break;
                }
                // The USD importer builds a mask map with smoothness in its alpha from the roughness texture.
                // When a mask map is present HDRP ignores the value above, and everything looked glossy.
                // Clearing it makes the per-material smoothness values apply.
                if (mat.HasProperty("_MaskMap")) mat.SetTexture("_MaskMap", null);
                // The importer also writes clear coat roughness into the clear coat mask, which switches on
                // a faint mirror-like lacquer layer on every surface, with panel reflections on walls and
                // glints on the carpet
                if (mat.HasProperty("_CoatMask")) mat.SetFloat("_CoatMask", 0f);
                if (mat.name != "Light" && mat.name != "LightFrame") { mat.SetFloat("_SmoothnessRemapMin", 0f); mat.SetFloat("_SmoothnessRemapMax", 1f); }
                AddTextureEffects(mat);
                if (mat.name.StartsWith("id_"))
                {
                    mat.SetTexture("_EmissiveColorMap", mat.GetTexture("_BaseColorMap"));
                    mat.SetFloat("_UseEmissiveIntensity", 1f);
                    mat.SetFloat("_EmissiveIntensityUnit", 0f);
                    mat.SetColor("_EmissiveColorLDR", Color.white);
                    mat.SetFloat("_EmissiveIntensity", PaletteNits);
                    mat.SetColor("_EmissiveColor", Color.white * PaletteNits);
                }
                HDMaterial.ValidateMaterial(mat);
                EditorUtility.SetDirty(mat);
            }
        }
        AssetDatabase.SaveAssets();
    }

    const string EffectsDir = MapsDir + "/texture_effects";
    // Concrete has no height map
    static readonly System.Collections.Generic.Dictionary<string, string> TexturePacks = new()
    {
        { "Carpet", "dirty_carpet" },
        { "Ceiling", "ceiling_interior" },
        { "Plaster", "plastered_wall" },
        { "Concrete", "concrete_wall_007" },
        { "Trim", "coated_pine" },
    };

    /// <summary>
    /// Puts a material's roughness and bump back as an HDRP mask map and detail map, made from its
    /// texture pack. Materials without a texture pack, such as Light, are left alone.
    /// </summary>
    /// <param name="mat">An imported material, named after its Blender material such as Carpet.</param>
    static void AddTextureEffects(Material mat)
    {
        if (!TexturePacks.TryGetValue(mat.name, out var pack)) return;
        var mask = AssetDatabase.LoadAssetAtPath<Texture2D>($"{EffectsDir}/{pack}_mask.png");
        if (mask == null) Debug.LogWarning($"[MapBuilder] no roughness mask for {mat.name}: run src/run_unity_benchmark.py");
        else
        {
            mat.SetTexture("_MaskMap", mask);
            // Use the mask's values as they are, so metallic 0, occlusion 1 and smoothness from the map
            mat.SetFloat("_MetallicRemapMin", 0f); mat.SetFloat("_MetallicRemapMax", 1f);
            mat.SetFloat("_AORemapMin", 0f); mat.SetFloat("_AORemapMax", 1f);
        }
        var bump = AssetDatabase.LoadAssetAtPath<Texture2D>($"{EffectsDir}/{pack}_bump.png");
        if (bump != null)
        {
            mat.SetTexture("_DetailMap", bump);
            mat.SetTextureScale("_DetailMap", Vector2.one);
            mat.SetFloat("_DetailNormalScale", 1f);
            mat.SetFloat("_DetailAlbedoScale", 0f);
            mat.SetFloat("_DetailSmoothnessScale", 0f);
        }
    }

    /// <summary>
    /// Makes the Boot scene and one scene per map. Each map scene holds both displays with only the
    /// textured one active, a camera with the benchmark script and HDRP ray tracing, and the global volume.
    /// </summary>
    public static void BuildScenes()
    {
        Directory.CreateDirectory("Assets/Scenes");
        // The Boot scene loads the map named by -map on the command line
        var boot = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        new GameObject("Bootstrap").AddComponent<Bootstrap>();
        EditorSceneManager.SaveScene(boot, "Assets/Scenes/Boot.unity");
        foreach (var tag in MapTags())
        {
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            // All display variants go in the scene, and only the textured one starts active. The
            // benchmark measures that one, and walk mode switches between them with V.
            foreach (var display in Displays)
            {
                var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(PrefabPath(tag, display));
                if (prefab == null) continue;
                var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
                instance.SetActive(display == "textured");
            }

            // Camera with the benchmark script, which also places the ceiling lights at run time
            var cam = new GameObject("Main Camera") { tag = "MainCamera" };
            var c = cam.AddComponent<Camera>();
            c.nearClipPlane = 0.1f; c.farClipPlane = 400f; c.fieldOfView = 70f;
            var hd = cam.AddComponent<HDAdditionalCameraData>();
            hd.clearColorMode = HDAdditionalCameraData.ClearColorMode.Color;
            hd.backgroundColorHDR = Color.black;
            // Temporal anti-aliasing smooths specular shimmer on the bumpy textures
            hd.antialiasing = HDAdditionalCameraData.AntialiasingMode.TemporalAntialiasing;
            // Camera frame settings that turn on ray tracing and global illumination for this camera
            hd.customRenderingSettings = true;
            foreach (var field in new[] { FrameSettingsField.RayTracing, FrameSettingsField.SSGI, FrameSettingsField.SSAO })
            {
                hd.renderingPathCustomFrameSettings.SetEnabled(field, true);
                hd.renderingPathCustomFrameSettingsOverrideMask.mask[(uint)field] = true;
            }
            cam.AddComponent<BenchmarkRunner>().mapTag = tag;

            // Global volume with the ray-traced GI and AO profile. It has no sky, so no ambient light.
            var vol = new GameObject("Global Volume").AddComponent<Volume>();
            vol.isGlobal = true;
            vol.sharedProfile = AssetDatabase.LoadAssetAtPath<VolumeProfile>(HdrpSetup.VolumePath);

            EditorSceneManager.SaveScene(scene, $"Assets/Scenes/{tag}.unity");
        }
    }

    /// <summary>
    /// Builds the Windows development player into unity/BuildHDRP with every scene in Assets/Scenes,
    /// Boot first. Exits Unity with code 1 when the build fails.
    /// </summary>
    public static void BuildPlayer()
    {
        PlayerSettings.runInBackground = true;
        // Boot must be first so it runs at launch
        var scenes = Directory.GetFiles("Assets/Scenes", "*.unity").Select(s => s.Replace('\\', '/'))
                              .OrderBy(s => s.EndsWith("Boot.unity") ? 0 : 1).ThenBy(s => s).ToArray();
        var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = scenes,
            locationPathName = "../BuildHDRP/Backrooms.exe",
            target = BuildTarget.StandaloneWindows64,
            // A development build is needed for the render-stat counters
            options = BuildOptions.Development,
        });
        Debug.Log("[MapBuilder] build " + report.summary.result + " size " + report.summary.totalSize);
        if (report.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded) EditorApplication.Exit(1);
    }
}
