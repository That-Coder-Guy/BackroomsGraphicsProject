import json
import math
import os

import bpy
from bpy_extras.io_utils import ImportHelper


# Categories of map elements stored in the JSON file and Blender scene
kinds: list[str] = ["floor", "ceiling", "walls", "pillars", "lights"]


# Converts a category name like walls into its Blender object name like Wall points
def sourceName(name: str) -> str:
    singularName: str = name.rstrip("s").capitalize()
    return singularName + " points"


# Builds the output file path for the exported OpenUSD map next to the JSON file
def usdPathFor(pointsPath: str) -> str:
    folderPath: str = os.path.dirname(pointsPath)
    fileNameWithExt: str = os.path.basename(pointsPath)
    mapName: str = os.path.splitext(fileNameWithExt)[0]
    return os.path.join(folderPath, "usd", mapName, "interior.usdc")


# Replaces a mesh with vertices at each coordinate and stores wall rotation angles
def fillPoints(mesh: bpy.types.Mesh, name: str, pointList: list[list[float]]) -> None:
    mesh.clear_geometry()

    # Convert 2D map coordinates into 3D vertex positions at height 0
    vertices: list[tuple[float, float, float]] = []
    for point in pointList:
        vertices.append((point[0], point[1], 0.0))

    mesh.from_pydata(vertices, [], [])

    # Walls store a facing direction in degrees while other objects stay at 0
    angles: list[float] = []
    for point in pointList:
        if name == "walls":
            angles.append(math.radians(point[2]))
        else:
            angles.append(0.0)

    # Get or create the angle attribute on the mesh points
    attribute: bpy.types.Attribute = mesh.attributes.get("angle")
    if attribute is None:
        attribute = mesh.attributes.new("angle", "FLOAT", "POINT")

    # Apply the rotation angles to the mesh points and refresh the geometry
    if len(angles) > 0:
        attribute.data.foreach_set("value", angles)
    mesh.update()


# Reads a JSON points file and updates every point cloud object in Blender
# Returns the total number of points loaded across all categories
def loadPointsFile(path: str) -> int:
    with open(path, "r") as file:
        points: dict[str, list] = json.load(file)

    # Verify that the JSON file contains all required map categories
    for name in kinds:
        if name not in points:
            raise ValueError("this is not a points file from generate_maps.py")

    # Update each Blender mesh with its matching list of coordinates
    totalPoints: int = 0
    for name in kinds:
        objectName: str = sourceName(name)
        targetMesh: bpy.types.Mesh = bpy.data.objects[objectName].data
        fillPoints(targetMesh, name, points[name])
        totalPoints += len(points[name])

    # Save the loaded file path on the scene so the exporter knows the map name
    bpy.context.scene["points_file"] = path
    return totalPoints


# Converts Geometry Nodes outputs into temporary real meshes and exports them to OpenUSD
def exportUsd(path: str) -> None:
    scene: bpy.types.Scene = bpy.context.scene
    dependencyGraph: bpy.types.Depsgraph = bpy.context.evaluated_depsgraph_get()

    # Save current object selection and deselect everything before exporting
    wasSelected: list[bpy.types.Object] = list(bpy.context.selected_objects)
    for item in wasSelected:
        item.select_set(False)

    # Create temporary baked mesh copies for each non empty point cloud
    bakedObjects: list[bpy.types.Object] = []
    for name in kinds:
        source: bpy.types.Object = bpy.data.objects[sourceName(name)]

        # Skip categories with no points such as pillars in DFS mazes
        if len(source.data.vertices) == 0:
            continue

        # Evaluate the Geometry Nodes modifier into a real mesh with materials
        evaluatedSource: bpy.types.Object = source.evaluated_get(dependencyGraph)
        mesh: bpy.types.Mesh = bpy.data.meshes.new_from_object(evaluatedSource)
        mesh.name = name + "_points"

        # Link the temporary mesh object into the scene and select it for export
        bakedObject: bpy.types.Object = bpy.data.objects.new(name.capitalize(), mesh)
        scene.collection.objects.link(bakedObject)
        bakedObject.select_set(True)
        bakedObjects.append(bakedObject)

    # Export only the selected temporary mesh objects to the OpenUSD file
    os.makedirs(os.path.dirname(path), exist_ok=True)
    bpy.ops.wm.usd_export(
        filepath=path,
        selected_objects_only=True,
        visible_objects_only=False,
        convert_orientation=True,
        export_global_forward_selection="NEGATIVE_Z",
        export_global_up_selection="Y",
        evaluation_mode="RENDER",
        overwrite_textures=True
    )

    # Delete the temporary baked objects and restore the original selection
    for bakedObject in bakedObjects:
        mesh: bpy.types.Mesh = bakedObject.data
        bpy.data.objects.remove(bakedObject)
        bpy.data.meshes.remove(mesh)
    for item in wasSelected:
        item.select_set(True)


# Blender operator that opens a file browser to load a JSON map file
class LoadPointsOperator(bpy.types.Operator, ImportHelper):
    bl_idname: str = "backrooms.load_points"
    bl_label: str = "Load Points File"
    filename_ext: str = ".json"
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    # Loads the chosen JSON file and reports errors in the Blender status bar
    def execute(self, context: bpy.types.Context) -> set[str]:
        try:
            count: int = loadPointsFile(self.filepath)
        except (ValueError, KeyError, json.JSONDecodeError) as problem:
            self.report({"ERROR"}, f"Could not load {self.filepath}: {problem}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Built {count} points from {self.filepath}")
        return {"FINISHED"}


# Blender operator that exports the current map to an OpenUSD file
class ExportUSDOperator(bpy.types.Operator):
    bl_idname: str = "backrooms.export_usd"
    bl_label: str = "Export USD"

    # Exports the map if a JSON points file has already been loaded
    def execute(self, context: bpy.types.Context) -> set[str]:
        pointsPath: str = context.scene.get("points_file", "")
        if not pointsPath:
            self.report({"ERROR"}, "Load a points file first")
            return {"CANCELLED"}

        usdPath: str = usdPathFor(pointsPath)
        exportUsd(usdPath)
        self.report({"INFO"}, f"Exported {usdPath}")
        return {"FINISHED"}


# Sidebar panel in the 3D viewport holding the load and export buttons
class BackroomsPanel(bpy.types.Panel):
    bl_idname: str = "BACKROOMS_PT_panel"
    bl_label: str = "Backrooms"
    bl_space_type: str = "VIEW_3D"
    bl_region_type: str = "UI"
    bl_category: str = "Backrooms"

    # Draws the currently loaded map name and action buttons in the sidebar
    def draw(self, context: bpy.types.Context) -> None:
        pointsPath: str = context.scene.get("points_file", "")
        loadedFileName: str = os.path.basename(pointsPath) or "none loaded"
        self.layout.label(text="Map: " + loadedFileName)
        self.layout.operator("backrooms.load_points")
        self.layout.operator("backrooms.export_usd")


# Converts a Blender operator or panel class into its internal registration name
def registeredName(blenderClass: type) -> str:
    if issubclass(blenderClass, bpy.types.Operator):
        prefix: str
        name: str
        prefix, name = blenderClass.bl_idname.split(".")
        return f"{prefix.upper()}_OT_{name}"
    return blenderClass.bl_idname


# Registers the operators and sidebar panel in Blender safely across reloads
def register() -> None:
    classesToRegister: tuple[type, ...] = (LoadPointsOperator, ExportUSDOperator, BackroomsPanel)
    for blenderClass in classesToRegister:
        internalName: str = registeredName(blenderClass)
        oldClass: type = getattr(bpy.types, internalName, None)
        if oldClass is not None:
            bpy.utils.unregister_class(oldClass)
        bpy.utils.register_class(blenderClass)


# Main code
if __name__ == "__main__":
    register()