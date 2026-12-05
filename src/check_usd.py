import os
import sys

from pxr import Gf, Usd, UsdGeom, UsdShade, UsdUtils


# Folder path of the current script
currentDirectory: str = os.path.dirname(os.path.abspath(__file__))
# Path to the top level backrooms USD stage file
rootPath: str = os.path.join(currentDirectory, "..", "output", "usd", "backrooms.usda")
# Expected 0 to 1 UV texture coordinates for a four corner quad face
unitSquare: list[Gf.Vec2f] = [Gf.Vec2f(0, 0), Gf.Vec2f(1, 0), Gf.Vec2f(1, 1), Gf.Vec2f(0, 1)]
# Stores any validation errors or mesh faults found during checks
problems: list[tuple[str, str, list[str], list[str]]] = []


# Returns the final composed material name assigned to a USD primitive
def boundMaterial(primitive: Usd.Prim) -> str:
    bindingApi: UsdShade.MaterialBindingAPI = UsdShade.MaterialBindingAPI(primitive)
    material: UsdShade.Material
    material, _ = bindingApi.ComputeBoundMaterial()
    if material:
        return material.GetPrim().GetName()
    return None


# Returns a list of material names for every face and how many subsets claim each face
def faceMaterials(meshPrimitive: Usd.Prim) -> tuple[list[str], list[int]]:
    mesh: UsdGeom.Mesh = UsdGeom.Mesh(meshPrimitive)
    faceCounts: list[int] = mesh.GetFaceVertexCountsAttr().Get()
    totalFaces: int = len(faceCounts)

    # Start with the mesh default material for every face and zero subset sightings
    defaultMaterial: str = boundMaterial(meshPrimitive)
    names: list[str] = [defaultMaterial] * totalFaces
    seen: list[int] = [0] * totalFaces

    # Override face materials using all active geometry subsets
    activeSubsets: list[UsdGeom.Subset] = UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(meshPrimitive))
    for subset in activeSubsets:
        subsetMaterial: str = boundMaterial(subset.GetPrim())
        faceIndices: list[int] = subset.GetIndicesAttr().Get()
        for face in faceIndices:
            names[face] = subsetMaterial
            seen[face] += 1

    return names, seen


# Validates mesh UVs subset coverage and material bindings against expected display rules
def checkMeshes(stage: Usd.Stage, display: str, originals: dict[str, list[str]]) -> list[str]:
    faults: list[str] = []

    # Loop through every primitive in the stage and inspect only meshes
    for primitive in stage.Traverse():
        if not primitive.IsA(UsdGeom.Mesh):
            continue

        key: str = primitive.GetName()
        names: list[str]
        seen: list[int]
        names, seen = faceMaterials(primitive)

        # Record baseline material names when viewing the textured variant
        if display == "textured":
            originals[key] = names
            continue

        # Check that every face has 4 UV coordinates matching the 0 to 1 unit square
        primvarApi: UsdGeom.PrimvarsAPI = UsdGeom.PrimvarsAPI(primitive)
        textureCoordinates: list[Gf.Vec2f] = primvarApi.GetPrimvar("st").ComputeFlattened()

        invalidUvs: bool = (len(textureCoordinates) != 4 * len(names))
        if not invalidUvs:
            for index in range(0, len(textureCoordinates), 4):
                faceSquare: list[Gf.Vec2f] = list(textureCoordinates[index:index + 4])
                if faceSquare != unitSquare:
                    invalidUvs = True
                    break

        if invalidUvs:
            faults.append(f"{key}: texture coordinates")

        # Count how many faces are missing from subsets or claimed by multiple subsets
        badSubsetCount: int = 0
        for count in seen:
            if count != 1:
                badSubsetCount += 1

        if badSubsetCount > 0:
            faults.append(f"{key}: {badSubsetCount} faces not in exactly one subset")

        # Verify each face material matches its original textured material prefix
        wrongColorCount: int = 0
        for index in range(len(names)):
            currentName: str = names[index] or ""
            originalName: str = originals[key][index]
            expectedPrefix: str = f"id_{originalName}_"
            if not currentName.startswith(expectedPrefix):
                wrongColorCount += 1

        if wrongColorCount > 0:
            faults.append(f"{key}: {wrongColorCount} faces in the wrong color")

        # Ensure the mesh itself is bound to a material view color for Unity compatibility
        meshBinding: str = boundMaterial(primitive) or ""
        if not meshBinding.startswith("id_"):
            faults.append(f"{key}: mesh still bound to {boundMaterial(primitive)}")

    return faults


# Opens the root USD stage and validates every map and display variant combination
def main() -> None:
    diagnostics: UsdUtils.CoalescingDiagnosticDelegate = UsdUtils.CoalescingDiagnosticDelegate()
    stage: Usd.Stage = Usd.Stage.Open(rootPath, Usd.Stage.LoadAll)
    mapVariants: Usd.VariantSet = stage.GetPrimAtPath("/Backrooms").GetVariantSet("map")

    # Test each map variant in memory without saving changes to disk
    for tag in mapVariants.GetVariantNames():
        mapVariants.SetVariantSelection(tag)
        display: Usd.VariantSet = stage.GetPrimAtPath("/Backrooms/Map/Interior").GetVariantSet("display")
        originals: dict[str, list[str]] = {}

        # Switch between textured and materials views and check for errors or faults
        for name in ("textured", "materials"):
            display.SetVariantSelection(name)

            rawDiagnostics: list = diagnostics.TakeUncoalescedDiagnostics()
            errors: list[str] = []
            for diagnostic in rawDiagnostics:
                errors.append(diagnostic.commentary)

            faults: list[str] = checkMeshes(stage, name, originals)
            if len(errors) > 0 or len(faults) > 0:
                problems.append((tag, name, errors[:3], faults[:3]))

            # Collect unique material names found during the textured pass for logging
            materialSummary: str = ""
            if name == "textured":
                uniqueMaterials: set[str] = set()
                for faceNameList in originals.values():
                    for materialName in faceNameList:
                        if materialName:
                            uniqueMaterials.add(materialName)
                sortedMaterials: list[str] = sorted(uniqueMaterials)
                if len(sortedMaterials) > 0:
                    materialSummary = "materials " + ", ".join(sortedMaterials)

            statusLabel: str = "OK" if (len(errors) == 0 and len(faults) == 0) else "PROBLEM"
            print(
                f"{tag:15s} {name:9s} composition errors {len(errors)}  faults {len(faults)}  "
                f"{materialSummary}  {statusLabel}",
                flush=True
            )

            for fault in faults[:3]:
                print("    ", fault)

        display.SetVariantSelection("textured")

    # Run USD built in compliance checks across the root stage and referenced files
    checker: UsdUtils.ComplianceChecker = UsdUtils.ComplianceChecker(rootPackageOnly=False, skipVariants=False)
    checker.CheckCompliance(rootPath)

    complianceChecks: list[tuple[str, list[str]]] = [
        ("error", checker.GetErrors()),
        ("failed check", checker.GetFailedChecks())
    ]
    for kind, messages in complianceChecks:
        for message in messages:
            print(f"compliance {kind}: {message}")
            problems.append(("compliance", kind, [message], []))

    # Print up to 5 compliance warnings and exit with an error code if problems exist
    warnings: list[str] = checker.GetWarnings()
    print(f"compliance warnings: {len(warnings)}")
    for message in warnings[:5]:
        print("  ", message)

    resultText: str = "clean" if len(problems) == 0 else f"{len(problems)} problem(s)"
    print("RESULT:", resultText)
    sys.exit(1 if len(problems) > 0 else 0)


# Main code
if __name__ == "__main__":
    main()