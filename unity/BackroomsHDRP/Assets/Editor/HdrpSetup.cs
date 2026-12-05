using System.IO;
using System.Reflection;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;

/// <summary>
/// One-time project setup, already applied to the committed settings. Creates the HDRP asset with
/// ray tracing on, selects DirectX 12, which DXR needs, and linear color. Then builds the global
/// volume profile with ray-traced GI and AO, fixed exposure and no sky, so there is no ambient light.
/// </summary>
public static class HdrpSetup
{
    // File path where the HDRP render pipeline asset is saved
    public const string AssetPath = "Assets/Settings/HDRPAsset.asset";
    // File path where the global post processing volume asset is saved
    public const string VolumePath = "Assets/Settings/BackroomsVolume.asset";
    // Fixed brightness level where lower values produce a brighter image
    public const float FixedExposureEV = 2.5f;

    /// <summary>
    /// Sets up the HDRP pipeline asset, the Windows player settings and the global volume profile.
    /// </summary>
    public static void Configure()
    {
        // Create the Settings directory if it does not already exist
        Directory.CreateDirectory("Assets/Settings");

        // Load the existing HDRP asset or create a brand new one
        HDRenderPipelineAsset pipelineAsset = AssetDatabase.LoadAssetAtPath<HDRenderPipelineAsset>(AssetPath);
        if (pipelineAsset == null)
        {
            pipelineAsset = ScriptableObject.CreateInstance<HDRenderPipelineAsset>();
            AssetDatabase.CreateAsset(pipelineAsset, AssetPath);
        }

        // Open the asset as a SerializedObject to edit hidden internal properties
        SerializedObject serializedAsset = new SerializedObject(pipelineAsset);

        // Enable ray tracing and global illumination switches
        serializedAsset.FindProperty("m_RenderPipelineSettings.supportRayTracing").boolValue = true;
        serializedAsset.FindProperty("m_RenderPipelineSettings.supportSSGI").boolValue = true;

        // Increase the maximum visible area lights to support many ceiling panels at once
        SetInt(serializedAsset, "m_RenderPipelineSettings.lightLoopSettings.maxAreaLightsOnScreen", 1024);
        SetInt(serializedAsset, "m_RenderPipelineSettings.lightLoopSettings.maxLightsPerClusterCell", 24);

        // Disable screen space shadows because ceiling lights do not cast shadows
        serializedAsset.FindProperty("m_RenderPipelineSettings.hdShadowInitParams.supportScreenSpaceShadows").boolValue = false;

        // Save all modified properties back onto the HDRP asset
        serializedAsset.ApplyModifiedPropertiesWithoutUndo();
        EditorUtility.SetDirty(pipelineAsset);

        // Assign the configured HDRP asset as the active project render pipeline
        GraphicsSettings.defaultRenderPipeline = pipelineAsset;
        QualitySettings.renderPipeline = null;

        // Configure Windows build settings to use DirectX 12 and linear color space
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneWindows64, false);
        GraphicsDeviceType[] targetApis = new GraphicsDeviceType[] { GraphicsDeviceType.Direct3D12 };
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneWindows64, targetApis);
        PlayerSettings.colorSpace = ColorSpace.Linear;
        PlayerSettings.runInBackground = true;

        // Build the global lighting volume profile and save all project assets
        CreateVolumeProfile();
        AssetDatabase.SaveAssets();
        bool rayTracingEnabled = pipelineAsset.currentPlatformRenderPipelineSettings.supportRayTracing;
        Debug.Log("[HdrpSetup] done: RT supported = " + rayTracingEnabled);
    }

    /// <summary>
    /// Adds a volume component to a profile and saves it inside the profile asset. Volume components
    /// made by script are only kept if they are saved there.
    /// </summary>
    /// <typeparam name="T">The kind of volume component, such as Exposure.</typeparam>
    /// <param name="profile">The volume profile that gets the component.</param>
    /// <returns>The new component, ready for its settings.</returns>
    static T Add<T>(VolumeProfile profile) where T : VolumeComponent
    {
        // Create the component inside the profile without default overrides
        T component = profile.Add<T>(false);
        component.name = typeof(T).Name;

        // Embed the component as a sub asset so Unity saves it to disk
        AssetDatabase.AddObjectToAsset(component, profile);
        return component;
    }

    /// <summary>
    /// Sets a whole number setting of an asset, or logs a warning if the setting does not exist.
    /// </summary>
    /// <param name="so">The asset opened as a serialized object.</param>
    /// <param name="path">The setting's property path, such as m_RenderPipelineSettings.lightLoopSettings.maxAreaLightsOnScreen.</param>
    /// <param name="value">The new value.</param>
    static void SetInt(SerializedObject serializedAsset, string propertyPath, int newValue)
    {
        // Look up the internal property by its path string
        SerializedProperty property = serializedAsset.FindProperty(propertyPath);
        if (property == null)
        {
            Debug.LogWarning("[HdrpSetup] missing property " + propertyPath);
            return;
        }

        // Apply the new integer value
        property.intValue = newValue;
    }

    /// <summary>
    /// Overrides a volume setting that is only reachable through a private field. Two of the GI
    /// settings are read-only properties, and their writable parameter is a private field.
    /// </summary>
    /// <typeparam name="T">The type of the setting's value.</typeparam>
    /// <param name="component">The volume component that holds the setting.</param>
    /// <param name="field">The private field's name, such as m_FullResolution.</param>
    /// <param name="value">The new value.</param>
    static void SetPrivate<T>(VolumeComponent component, string fieldName, T newValue)
    {
        // Use reflection to find the hidden private field on the component class
        BindingFlags searchFlags = BindingFlags.NonPublic | BindingFlags.Instance;
        FieldInfo fieldInfo = component.GetType().GetField(fieldName, searchFlags);
        if (fieldInfo == null)
        {
            Debug.LogWarning("[HdrpSetup] missing field " + fieldName);
            return;
        }

        // Retrieve the parameter wrapper and override its value
        VolumeParameter<T> parameter = (VolumeParameter<T>)fieldInfo.GetValue(component);
        parameter.Override(newValue);
    }

    /// <summary>
    /// Makes the global volume profile from scratch. No sky, fixed exposure, ray-traced GI and AO,
    /// a wider light cluster, no motion blur, little bloom and ACES tone mapping.
    /// </summary>
    static void CreateVolumeProfile()
    {
        // Delete any old volume asset and create a fresh empty profile
        if (File.Exists(VolumePath))
        {
            AssetDatabase.DeleteAsset(VolumePath);
        }
        VolumeProfile volumeProfile = ScriptableObject.CreateInstance<VolumeProfile>();
        AssetDatabase.CreateAsset(volumeProfile, VolumePath);

        // Disable the sky completely so there is no ambient environment light
        VisualEnvironment visualEnvironment = Add<VisualEnvironment>(volumeProfile);
        visualEnvironment.skyType.Override(0);

        // Lock camera exposure to a fixed value so dark hallways stay dark
        Exposure exposure = Add<Exposure>(volumeProfile);
        exposure.mode.Override(ExposureMode.Fixed);
        exposure.fixedExposure.Override(FixedExposureEV);

        // Enable ray traced global illumination so light bounces off walls and floors
        GlobalIllumination globalIllumination = Add<GlobalIllumination>(volumeProfile);
        globalIllumination.enable.Override(true);
        globalIllumination.tracing.Override(RayCastingMode.RayTracing);
        globalIllumination.mode.Override(RayTracingMode.Quality);
        globalIllumination.bounceCount.Override(1);
        globalIllumination.sampleCount.Override(2);

        // Set hidden global illumination quality fields using reflection
        SetPrivate(globalIllumination, "m_FullResolution", true);
        SetPrivate(globalIllumination, "m_ClampValue", 100f);

        // Expand the ray tracing light cluster range from 10 meters to 40 meters
        LightCluster lightCluster = Add<LightCluster>(volumeProfile);
        lightCluster.cameraClusterRange.Override(40f);

        // Enable ray traced ambient occlusion for realistic contact shadows
        ScreenSpaceAmbientOcclusion ambientOcclusion = Add<ScreenSpaceAmbientOcclusion>(volumeProfile);
        ambientOcclusion.rayTracing.Override(true);
        ambientOcclusion.intensity.Override(1f);

        // Turn off motion blur so movement stays sharp in screenshots
        MotionBlur motionBlur = Add<MotionBlur>(volumeProfile);
        motionBlur.intensity.Override(0f);

        // Keep bloom very subtle so bright ceiling panels do not haze the screen
        Bloom bloom = Add<Bloom>(volumeProfile);
        bloom.intensity.Override(0.02f);

        // Apply ACES tone mapping for realistic highlight and shadow contrast
        Tonemapping tonemapping = Add<Tonemapping>(volumeProfile);
        tonemapping.mode.Override(TonemappingMode.ACES);

        // Mark the profile dirty and write all changes to disk
        EditorUtility.SetDirty(volumeProfile);
        AssetDatabase.SaveAssets();
    }
}