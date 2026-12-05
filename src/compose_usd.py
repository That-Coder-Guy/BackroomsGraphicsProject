import glob
import os

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


# Folder containing all exported USD map directories
usdDirectory: str = "output/usd"
# File path for the shared USD material palette
palettePath: str = "output/usd/palette.usda"
# Folder storing generated PNG textures for the palette
paletteDirectory: str = "output/usd/palette"
# File path for the main USD stage that combines all maps
rootPath: str = "output/usd/backrooms.usda"

# RGB color assigned to each Blender material name
materialColors: dict[str, tuple[int, int, int]] = {
    "Carpet": (58, 123, 213),
    "Plaster": (232, 197, 71),
    "Trim": (224, 112, 58),
    "Concrete": (142, 108, 196),
    "Ceiling": (93, 187, 99),
    "LightFrame": (208, 208, 208),
    "Light": (255, 255, 255)
}
# Dark gray RGB color drawn around the edge of every face texture
borderColor: tuple[int, int, int] = (26, 26, 26)
# Physical width of the dark border frame in meters
borderMetres: float = 0.015
# Maximum fraction of a face width that the border is allowed to cover
maximumBorderShare: float = 0.25
# Pixel width and height of each generated square texture
texturePixels: int = 512
# Paths to the mesh primitives inside each exported USD map
meshes: list[str] = [
    "Floor/floor_points",
    "Ceiling/ceiling_points",
    "Walls/walls_points",
    "Pillars/pillars_points",
    "Lights/lights_points"
]


# Builds a unique material name combining material type and face size in centimeters
def className(material: str, widthCentimetres: int, heightCentimetres: int) -> str:
    return f"id_{material}_{widthCentimetres}x{heightCentimetres}"


# Returns the name of the material directly assigned to a USD primitive
def boundName(primitive: Usd.Prim) -> str:
    bindingApi: UsdShade.MaterialBindingAPI = UsdShade.MaterialBindingAPI(primitive)
    targets: list[Sdf.Path] = bindingApi.GetDirectBindingRel().GetTargets()
    if len(targets) > 0:
        return targets[0].name
    return None


# Returns a list of all GeomSubset child primitives under a mesh
def subsets(meshPrimitive: Usd.Prim) -> list[Usd.Prim]:
    childSubsets: list[Usd.Prim] = []
    for child in meshPrimitive.GetChildren():
        if child.GetTypeName() == "GeomSubset":
            childSubsets.append(child)
    return childSubsets


# Calculates the material name and centimeter dimensions for every quad face in a mesh
def faceClasses(meshPrimitive: Usd.Prim) -> list[tuple[str, int, int]]:
    mesh: UsdGeom.Mesh = UsdGeom.Mesh(meshPrimitive)
    positions: np.ndarray = np.array(mesh.GetPointsAttr().Get())
    rawIndices: np.ndarray = np.array(mesh.GetFaceVertexIndicesAttr().Get())
    corners: np.ndarray = rawIndices.reshape(-1, 4)

    # Measure width along the first edge and height along the second edge in meters
    edgeOneVectors: np.ndarray = positions[corners[:, 1]] - positions[corners[:, 0]]
    edgeTwoVectors: np.ndarray = positions[corners[:, 2]] - positions[corners[:, 1]]
    widthMeters: np.ndarray = np.linalg.norm(edgeOneVectors, axis=1)
    heightMeters: np.ndarray = np.linalg.norm(edgeTwoVectors, axis=1)

    # Start by assigning the mesh default material to every face
    defaultMaterial: str = boundName(meshPrimitive)
    faceMaterials: np.ndarray = np.full(len(corners), defaultMaterial, dtype=object)

    # Override the material for faces belonging to specific material subsets
    for subset in subsets(meshPrimitive):
        subsetMaterial: str = boundName(subset)
        faceIndices: np.ndarray = np.array(subset.GetAttribute("indices").Get())
        faceMaterials[faceIndices] = subsetMaterial

    # Convert dimensions from meters to rounded integer centimeters and pair with materials
    widthsCm: np.ndarray = np.round(widthMeters * 100)
    heightsCm: np.ndarray = np.round(heightMeters * 100)
    results: list[tuple[str, int, int]] = []

    for index in range(len(corners)):
        faceMaterial: str = faceMaterials[index]
        faceWidth: int = int(widthsCm[index])
        faceHeight: int = int(heightsCm[index])
        results.append((faceMaterial, faceWidth, faceHeight))

    return results


# Scans every exported map and returns a sorted list of all unique material and size pairs
def allClasses() -> list[tuple[str, int, int]]:
    found: set[tuple[str, int, int]] = set()
    searchPattern: str = f"{usdDirectory}/*/interior.usdc"

    # Open each exported map stage and collect face classes from all valid meshes
    for interiorPath in glob.glob(searchPattern):
        stage: Usd.Stage = Usd.Stage.Open(interiorPath)
        for meshPath in meshes:
            primitive: Usd.Prim = stage.GetPrimAtPath(f"/root/{meshPath}")
            if primitive.IsValid():
                found.update(faceClasses(primitive))

    return sorted(found)


# Calculates how many texture pixels wide the dark border should be for a given face length
def borderPixels(sizeCentimetres: int) -> int:
    sizeMeters: float = sizeCentimetres / 100.0
    clampedBorder: float = min(borderMetres, maximumBorderShare * sizeMeters)
    pixelCount: int = round((clampedBorder / sizeMeters) * texturePixels)
    return max(1, pixelCount)


# Creates a square RGB texture filled with the material color and framed by a dark border
def borderTexture(color: tuple[int, int, int], widthCentimetres: int, heightCentimetres: int) -> Image.Image:
    pixels: np.ndarray = np.full((texturePixels, texturePixels, 3), color, dtype=np.uint8)
    acrossU: int = borderPixels(widthCentimetres)
    acrossV: int = borderPixels(heightCentimetres)

    # Paint the left right top and bottom border strips onto the pixel array
    pixels[:, :acrossU] = borderColor
    pixels[:, -acrossU:] = borderColor
    pixels[:acrossV, :] = borderColor
    pixels[-acrossV:, :] = borderColor

    return Image.fromarray(pixels)


# Generates bordered PNG textures and builds a shared USD palette stage of preview materials
def writePalette(classes: list[tuple[str, int, int]]) -> None:
    os.makedirs(paletteDirectory, exist_ok=True)

    # Delete any old texture files left over from previous runs
    for oldFile in glob.glob(f"{paletteDirectory}/id_*.png"):
        os.remove(oldFile)

    # Create a new USD stage configured with Y up and 1 meter per unit
    stage: Usd.Stage = Usd.Stage.CreateNew(palettePath)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    paletteScope: Usd.Prim = stage.DefinePrim("/Palette", "Scope")
    stage.SetDefaultPrim(paletteScope)

    # Create a PNG texture and a USD material shader network for each class
    for materialName, widthCentimetres, heightCentimetres in classes:
        name: str = className(materialName, widthCentimetres, heightCentimetres)
        baseColor: tuple[int, int, int] = materialColors[materialName]
        textureImage: Image.Image = borderTexture(baseColor, widthCentimetres, heightCentimetres)
        textureImage.save(f"{paletteDirectory}/{name}.png")

        # Define the material and UV coordinate reader shader
        material: UsdShade.Material = UsdShade.Material.Define(stage, f"/Palette/{name}")
        reader: UsdShade.Shader = UsdShade.Shader.Define(stage, f"/Palette/{name}/TextureCoordinates")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")

        # Define the texture sampler shader pointing to the saved PNG file
        texture: UsdShade.Shader = UsdShade.Shader.Define(stage, f"/Palette/{name}/Texture")
        texture.CreateIdAttr("UsdUVTexture")
        texture.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(f"./palette/{name}.png")
        texture.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(), "result")
        texture.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)

        # Define the surface shader and connect the texture RGB output to diffuse and emissive
        surface: UsdShade.Shader = UsdShade.Shader.Define(stage, f"/Palette/{name}/Surface")
        surface.CreateIdAttr("UsdPreviewSurface")
        surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(texture.ConnectableAPI(), "rgb")
        surface.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(texture.ConnectableAPI(), "rgb")
        surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(0.9)
        material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), "surface")

    stage.GetRootLayer().Save()


# Creates an overlay USD layer that maps each mesh face to a size aware palette material
def writeMaterialView(tag: str) -> dict[str, int]:
    source: Usd.Stage = Usd.Stage.Open(f"{usdDirectory}/{tag}/interior.usdc")
    view: Usd.Stage = Usd.Stage.CreateNew(f"{usdDirectory}/{tag}/materials_view.usdc")
    root: Usd.Prim = view.OverridePrim("/Interior")
    view.SetDefaultPrim(root)

    # Reference the shared palette inside this layer so material bindings stay self contained
    palettePrim: Usd.Prim = view.DefinePrim("/Interior/Palette", "Scope")
    palettePrim.GetReferences().AddReference("../palette.usda")

    counts: dict[str, int] = {}
    for meshPath in meshes:
        meshPrimitive: Usd.Prim = source.GetPrimAtPath(f"/root/{meshPath}")
        if not meshPrimitive.IsValid():
            continue

        classes: list[tuple[str, int, int]] = faceClasses(meshPrimitive)
        target: Usd.Prim = view.OverridePrim(f"/Interior/{meshPath}")

        # Assign full 0 to 1 square UV coordinates to every quad face
        faceUvs: list[Gf.Vec2f] = [Gf.Vec2f(0, 0), Gf.Vec2f(1, 0), Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)]
        unitSquare: list[Gf.Vec2f] = faceUvs * len(classes)
        primvarApi: UsdGeom.PrimvarsAPI = UsdGeom.PrimvarsAPI(target)
        stPrimvar: UsdGeom.Primvar = primvarApi.CreatePrimvar(
            "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying
        )
        stPrimvar.Set(Vt.Vec2fArray(unitSquare))

        # Deactivate original Blender material subsets without deleting them
        for subset in subsets(meshPrimitive):
            subsetOverride: Usd.Prim = view.OverridePrim(f"/Interior/{meshPath}/{subset.GetName()}")
            subsetOverride.SetActive(False)

        # Group face indices by their material and centimeter dimensions
        byClass: dict[tuple[str, int, int], list[int]] = {}
        for faceIndex, faceClass in enumerate(classes):
            if faceClass not in byClass:
                byClass[faceClass] = []
            byClass[faceClass].append(faceIndex)

        # Create a new USD GeomSubset for each material and size group
        for faceClass, faces in sorted(byClass.items()):
            name: str = className(faceClass[0], faceClass[1], faceClass[2])
            subset: UsdGeom.Subset = UsdGeom.Subset.Define(view, f"/Interior/{meshPath}/{name}")
            subset.CreateElementTypeAttr(UsdGeom.Tokens.face)
            subset.CreateFamilyNameAttr("materialBind")
            subset.CreateIndicesAttr(Vt.IntArray(faces))

            paletteMaterial: UsdShade.Material = UsdShade.Material(view.GetPrimAtPath(f"/Interior/Palette/{name}"))
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(paletteMaterial)
            counts[name] = len(faces)

        # Bind the mesh itself to its largest class so Unity imports single class meshes properly
        largestClass: tuple[str, int, int] = None
        largestFaceCount: int = -1
        for faceClass, faces in byClass.items():
            if len(faces) > largestFaceCount:
                largestFaceCount = len(faces)
                largestClass = faceClass

        largestName: str = className(largestClass[0], largestClass[1], largestClass[2])
        largestMaterial: UsdShade.Material = UsdShade.Material(view.GetPrimAtPath(f"/Interior/Palette/{largestName}"))
        UsdShade.MaterialBindingAPI.Apply(target).Bind(largestMaterial)

    view.GetRootLayer().Save()
    return counts


# Creates a map USD stage with a display variant set switching between textured and material views
def writeMap(tag: str) -> None:
    stage: Usd.Stage = Usd.Stage.CreateNew(f"{usdDirectory}/{tag}/map.usda")
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root: Usd.Prim = UsdGeom.Xform.Define(stage, "/Map").GetPrim()
    stage.SetDefaultPrim(root)
    root.SetCustomDataByKey("map", tag)

    # Set up display variants to switch between original Blender textures and debug material colors
    interior: Usd.Prim = stage.DefinePrim("/Map/Interior", "Xform")
    variants: Usd.VariantSet = interior.GetVariantSets().AddVariantSet("display")

    displayModes: list[tuple[str, list[tuple[str, str]]]] = [
        ("textured", [("./interior.usdc", None)]),
        ("materials", [("./materials_view.usdc", "/Interior"), ("./interior.usdc", None)])
    ]

    # Populate each variant with its ordered layer references
    for name, layers in displayModes:
        variants.AddVariant(name)
        variants.SetVariantSelection(name)
        with variants.GetVariantEditContext():
            for asset, primitivePath in layers:
                if primitivePath is not None:
                    interior.GetReferences().AddReference(
                        asset, primitivePath, position=Usd.ListPositionBackOfPrependList
                    )
                else:
                    interior.GetReferences().AddReference(
                        asset, position=Usd.ListPositionBackOfPrependList
                    )

    variants.SetVariantSelection("textured")
    stage.GetRootLayer().Save()


# Creates the top level backrooms USD stage with a variant set to switch between all maps
def writeRoot(tags: list[str], defaultTag: str) -> None:
    stage: Usd.Stage = Usd.Stage.CreateNew(rootPath)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    root: Usd.Prim = UsdGeom.Xform.Define(stage, "/Backrooms").GetPrim()
    stage.SetDefaultPrim(root)

    # Add one variant option per generated map tag using a payload reference
    variants: Usd.VariantSet = root.GetVariantSets().AddVariantSet("map")
    for tag in tags:
        variants.AddVariant(tag)
        variants.SetVariantSelection(tag)
        with variants.GetVariantEditContext():
            mapPrim: Usd.Prim = stage.DefinePrim("/Backrooms/Map")
            mapPrim.GetPayloads().AddPayload(f"./{tag}/map.usda")

    variants.SetVariantSelection(defaultTag)
    stage.GetRootLayer().Save()


# Builds the shared material palette and generates material view and stage files for every map
def main() -> None:
    # Find all exported map folders that contain an interior USD file
    tags: list[str] = []
    for tag in sorted(os.listdir(usdDirectory)):
        if os.path.exists(f"{usdDirectory}/{tag}/interior.usdc"):
            tags.append(tag)

    # Build the shared texture and material palette across all maps
    classes: list[tuple[str, int, int]] = allClasses()
    writePalette(classes)
    print(f"palette: {len(classes)} classes (material x face size)")

    # Generate material overlay and wrapper stage files for each map
    for tag in tags:
        counts: dict[str, int] = writeMaterialView(tag)
        writeMap(tag)
        totalFaces: int = sum(counts.values())
        print(f"{tag}: {len(counts)} subsets, {totalFaces} faces", flush=True)

    # Write the main root stage defaulting to markov_121_101 if available
    defaultTag: str = "markov_121_101" if "markov_121_101" in tags else tags[0]
    writeRoot(tags, defaultTag)
    print("wrote", rootPath)


# Main code
if __name__ == "__main__":
    main()