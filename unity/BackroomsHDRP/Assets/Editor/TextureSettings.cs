using UnityEditor;

/// <summary>
/// Texture import rules for the map textures, whose names come from src/prepare_textures.py
/// </summary>
public class TextureSettings : AssetPostprocessor
{
    /// <summary>
    /// The version of these import rules. Unity re-imports every texture when the number changes.
    /// </summary>
    public override uint GetVersion() { return 6; }

    /// <summary>
    /// Called by Unity before it imports a texture. Sets the import settings of the textures under
    /// Assets/Maps from the end of their file name, and leaves every other texture alone.
    /// </summary>
    void OnPreprocessTexture()
    {
        if (!assetPath.StartsWith("Assets/Maps/")) return;
        var importer = (TextureImporter)assetImporter;
        // Normal maps use the OpenGL convention, and roughness maps hold data, not color
        if (assetPath.EndsWith("_nor.png"))
            importer.textureType = TextureImporterType.NormalMap;
        else if (assetPath.EndsWith("_rough.png"))
            importer.sRGBTexture = false;
        else if (assetPath.EndsWith("_mask.png") || assetPath.EndsWith("_bump.png"))
        {
            // The HDRP mask and detail maps in texture_effects hold data too, and get high-quality
            // compression so the small bump slopes and smoothness steps survive
            importer.sRGBTexture = false;
            importer.textureCompression = TextureImporterCompression.CompressedHQ;
        }
    }
}
