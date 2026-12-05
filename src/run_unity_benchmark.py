import json
import os
import random
import shutil
import subprocess
import sys
from collections import deque

import numpy
from PIL import Image

# ---- Settings ----

# Set BLENDER_EXE or UNITY_EXE if the tools are installed somewhere else
blender_executable = os.environ.get("BLENDER_EXE", r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe")
unity_executable = os.environ.get("UNITY_EXE", r"C:\Program Files\Unity\Hub\Editor\6000.0.83f1\Editor\Unity.exe")
# Blender's own Python, which includes the OpenUSD library (used by src/compose_usd.py)
blender_python = os.path.join(os.path.dirname(blender_executable), "4.2", "python", "bin", "python.exe")

# Paths are relative to the repository root, where every command runs. The ones given to Blender,
# Unity and the player are made absolute, because those programs work in their own folders.
output_directory = "output"
usd_directory = "output/usd"
blender_project = "blender/map_builder.blend"   # the map generator
unity_project = os.path.abspath("unity/BackroomsHDRP")
maps_directory = "unity/BackroomsHDRP/Assets/Maps"
streaming_directory = "unity/BackroomsHDRP/Assets/StreamingAssets"
player_executable = os.path.abspath("unity/BuildHDRP/Backrooms.exe")
results_directory = os.path.abspath("output/unity_hdrp")
logs_directory = os.path.abspath("unity/logs")
report_path = "docs/RESULTS_UNITY_HDRP.md"
lighting = ("HDRP with DX12 ray-traced global illumination (1 bounce) and ambient occlusion, a rectangular "
            "area light at every ceiling panel, the nearest 1024 on 200x200 maps (no shadows), fixed exposure EV 2.5, no sky "
            "light. <map>_baked rows: the same lights baked into lightmaps with shadows (LightBaking.cs, "
            "1 bounce), ray-traced GI off")
map_tags = [f"{generator}_{size}_{seed}"
            for size in (121, 200) for generator in ("dfs", "markov") for seed in range(101, 106)]
# Maps that also get a baked lighting scene, which walk mode shows with the V key. Baking takes a few
# minutes per map, so only one map of each generator is baked.
baked_maps = ["dfs_121_101", "markov_121_101"]
route_legs = 3              # the camera walks this many legs through a map
route_leg_cells = (50, 90)  # each leg is between this many cells long


# ---- Step 1: USD export, composition and copy into Unity ----

def export_usd(tag):
    """Make sure output/usd/<tag>/interior.usdc is up to date with its points file; returns where it came from."""
    usd_path = os.path.abspath(f"{usd_directory}/{tag}/interior.usdc")
    points_path = os.path.abspath(f"{output_directory}/{tag}.json")
    # An export newer than the points file is kept, so an export made by hand in Blender stays
    if os.path.exists(usd_path) and os.path.getmtime(usd_path) >= os.path.getmtime(points_path):
        return "existing export"
    # The same Blender project and the same two steps as by hand, just without a window
    steps = (f"import sys; sys.path.append('src'); "
             f"import blender_load_points as loader; "
             f"loader.loadPointsFile({points_path!r}); loader.exportUsd({usd_path!r})")
    subprocess.run([blender_executable, "-b", blender_project, "--python-expr", steps],
                   check=True, stdout=subprocess.DEVNULL)
    return "exported by Blender in the background"


def newest_usd(folder):
    """Time of the newest of a map folder's interior.usdc and map.usda (0 if neither exists)."""
    times = [os.path.getmtime(f"{folder}/{name}") for name in ("interior.usdc", "map.usda")
             if os.path.exists(f"{folder}/{name}")]
    return max(times, default=0)


def copy_to_unity(tag):
    """Copy the map's composed USD into the Unity project if it is newer than the copy there.

    The old prefabs are removed, so ImportAll imports the new USD.
    """
    source, target = f"{usd_directory}/{tag}", f"{maps_directory}/{tag}"
    if newest_usd(source) <= newest_usd(target):
        return False
    for prefab in (f"{tag}.prefab", f"{tag}_materials.prefab"):
        for name in (prefab, prefab + ".meta"):
            if os.path.exists(f"{target}/{name}"):
                os.remove(f"{target}/{name}")
    shutil.copytree(source, target, dirs_exist_ok=True)
    return True


def copy_palette():
    """Copy the material view's palette (palette.usda and its textures) into the Unity project."""
    shutil.copyfile(f"{usd_directory}/palette.usda", f"{maps_directory}/palette.usda")
    shutil.copytree(f"{usd_directory}/palette", f"{maps_directory}/palette", dirs_exist_ok=True)
    # Unity's USD importer copies each palette texture into the map folder it imports and the
    # materials use those copies, so refresh them too (same names, so the links stay)
    for texture in os.listdir(f"{usd_directory}/palette"):
        for tag in os.listdir(maps_directory):
            copy = f"{maps_directory}/{tag}/{texture}"
            if os.path.exists(copy):
                shutil.copyfile(f"{usd_directory}/palette/{texture}", copy)


# ---- Step 2: camera route and light positions (read by the Unity player) ----

def reachable_cells(start, open_cells):
    """Breadth-first search: {cell: (distance, previous_cell)} for every cell reachable from start."""
    reached = {start: (0, None)}
    queue = deque([start])
    while queue:
        x, y = queue.popleft()
        for neighbour in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if neighbour in open_cells and neighbour not in reached:
                reached[neighbour] = (reached[(x, y)][0] + 1, (x, y))
                queue.append(neighbour)
    return reached


def save_camera_route(points, route_path):
    """Plan a walk through the map's open floor and save it for the Unity camera.

    The route is a chain of cell centres in meters, in the same x/y as the points file.
    """
    cell_size = points["meta"]["cell_size"]

    def to_cell(point):
        return (round(point[0] / cell_size - 0.5), round(point[1] / cell_size - 0.5))

    # Open cells are floor cells without a pillar
    open_cells = {to_cell(point) for point in points["floor"]} - {to_cell(point) for point in points["pillars"]}

    # Seeded by the map, so the route is the same every run
    random_generator = random.Random(points["meta"]["seed"])
    # Start in the biggest connected area: the best-connected of five random cells
    candidates = sorted(open_cells)
    position = max((random_generator.choice(candidates) for _ in range(5)),
                   key=lambda cell: len(reachable_cells(cell, open_cells)))

    route = [position]
    shortest, longest = route_leg_cells
    for _ in range(route_legs):
        reached = reachable_cells(position, open_cells)
        # Head for a cell a moderate walk away, or the farthest one if none qualifies
        in_range = [cell for cell, (distance, _) in reached.items() if shortest <= distance <= longest]
        goal = random_generator.choice(in_range) if in_range else max(reached, key=lambda cell: reached[cell][0])
        # Follow the search's back-pointers from the goal to get this leg of the walk
        leg = []
        while goal is not None:
            leg.append(goal)
            goal = reached[goal][1]
        route += leg[::-1][1:]
        position = route[-1]

    # Flat [x0, y0, x1, y1, ...] because Unity's JsonUtility cannot read nested arrays
    flat = [coordinate for x, y in route for coordinate in ((x + 0.5) * cell_size, (y + 0.5) * cell_size)]
    json.dump({"flat": flat}, open(route_path, "w"))


def save_player_files(tag):
    """The camera route and the ceiling-light positions (meters) of one map, for the player."""
    points = json.load(open(f"{output_directory}/{tag}.json"))
    os.makedirs(streaming_directory, exist_ok=True)
    save_camera_route(points, f"{streaming_directory}/{tag}_path.json")
    flat = [coordinate for point in points["lights"] for coordinate in point]
    json.dump({"flat": flat}, open(f"{streaming_directory}/{tag}_lights.json", "w"))


# ---- Step 3: texture effects the USD import loses ----


texture_packs = ["dirty_carpet", "ceiling_interior", "plastered_wall", "concrete_wall_007", "coated_pine"]
# Height range in meters per pack: the Scale of Blender's Displacement node. Concrete has none.
height_range = {
    "ceiling_interior": 0.03,
    "plastered_wall": 0.005,
    "dirty_carpet": 0.003 * 2 / 0.6,
    "coated_pine": 0.001 * 2 / 0.74,
}
tile_meters = 2.0   # one texture tile covers a 2 m cell
bump_texels = 2


def read_channel(png_path):
    """First channel of a PNG as floats from 0 to 1 (8- or 16-bit)."""
    image = numpy.asarray(Image.open(png_path))
    values = image[..., 0] if image.ndim == 3 else image
    return values.astype(numpy.float64) / (65535.0 if values.dtype == numpy.uint16 else 255.0)


def bump_normals(height, meters):
    """Blender's bump as a tangent-space normal: the slope of the height map in meters per meter."""
    span = 2 * bump_texels * tile_meters / height.shape[1]   # meters between the two samples
    # Central differences, wrapping around (the texture tiles); image rows run down, v runs up
    slope_u = (numpy.roll(height, -bump_texels, axis=1) - numpy.roll(height, bump_texels, axis=1)) / span * meters
    slope_v = -(numpy.roll(height, -bump_texels, axis=0) - numpy.roll(height, bump_texels, axis=0)) / span * meters
    normal = numpy.stack([-slope_u, -slope_v, numpy.ones_like(height)], axis=-1)
    return normal / numpy.linalg.norm(normal, axis=-1, keepdims=True)


def to_byte(values):
    return numpy.clip(numpy.round(values * 255), 0, 255).astype(numpy.uint8)


def write_texture_effects():
    """Write <pack>_mask.png and <pack>_bump.png into Assets/Maps/texture_effects/."""
    effects_directory = f"{maps_directory}/texture_effects"
    os.makedirs(effects_directory, exist_ok=True)
    for pack in texture_packs:
        jobs = [("rough", "mask")] + ([("disp", "bump")] if pack in height_range else [])
        for source_kind, kind in jobs:
            source = f"assets/textures/{pack}/{pack}_{source_kind}.png"
            target = f"{effects_directory}/{pack}_{kind}.png"
            if os.path.exists(target) and os.path.getmtime(target) >= os.path.getmtime(source):
                continue   # already made from this source
            values = read_channel(source)
            if kind == "mask":
                zero, one = numpy.zeros_like(values), numpy.ones_like(values)
                pixels = numpy.stack([zero, one, one, 1.0 - values], axis=-1)
            else:
                normal = bump_normals(values, height_range[pack])
                half = numpy.full_like(values, 0.5)
                pixels = numpy.stack([half, normal[..., 1] * 0.5 + 0.5, half, normal[..., 0] * 0.5 + 0.5], axis=-1)
            Image.fromarray(to_byte(pixels), "RGBA").save(target)
            print(f"texture effects: {pack}_{kind}.png written", flush=True)


# ---- Step 4: Unity import, scenes, baking and player build ----

def run_unity(method, extra_arguments=(), graphics=False):
    """Run one editor method (e.g. MapBuilder.ImportAll) in Unity without a window.

    graphics=True keeps the GPU available, which the lightmapper needs.
    """
    log_name = method.split(".")[-1] + "".join("_" + argument for argument in extra_arguments if not argument.startswith("-"))
    log_path = f"{logs_directory}/{log_name}.log"
    os.makedirs(logs_directory, exist_ok=True)
    command = [unity_executable, "-batchmode", "-quit", "-projectPath", unity_project,
               "-executeMethod", method, *extra_arguments, "-logFile", log_path]
    if not graphics:
        command.insert(2, "-nographics")
    subprocess.run(command, check=True)


def patch_usd_package():
    """Embed the patched USD package if the project does not have it yet (a fresh clone)."""
    if not os.path.exists(f"{unity_project}/Packages/com.unity.formats.usd"):
        subprocess.run([sys.executable, "unity/patch_usd_package.py"], check=True)


# ---- Step 5: benchmark ----

def run_player(scene):
    """Run the built player on one map scene at 1920x1080 and return its result dictionary.

    The player also saves a screenshot next to the result, <scene>.png.
    """
    os.makedirs(results_directory, exist_ok=True)
    result_path = f"{results_directory}/{scene}.json"
    command = [player_executable, "-screen-width", "1920", "-screen-height", "1080",
               "-screen-fullscreen", "0", "-popupwindow", "-map", scene,
               "-out", result_path,
               "-logFile", f"{results_directory}/{scene}.log"]
    # Detached, so the player is not killed if the parent shell's job is cleaned up
    detached = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    for attempt in range(2):   # the player occasionally dies at start-up, so allow one retry
        if os.path.exists(result_path):
            os.remove(result_path)
        player = subprocess.Popen(command, creationflags=detached)
        try:
            player.wait(timeout=600)   # 10 minute safety limit
        except subprocess.TimeoutExpired:
            player.kill()
        if os.path.exists(result_path):
            return json.load(open(result_path))
    raise RuntimeError(f"no result for {scene}")


def write_report():
    """Write the table of every result in output/unity_hdrp/ and the 30 FPS pass/fail lines."""
    results = {}
    for tag in map_tags:
        for scene in [tag] + ([tag + "_baked"] if tag in baked_maps else []):
            result_path = f"{results_directory}/{scene}.json"
            if os.path.exists(result_path):
                results[scene] = json.load(open(result_path))
    lines = ["# Unity Benchmark Results (auto-generated by src/run_unity_benchmark.py)", "",
             "Development player, 1920x1080 windowed, vsync off, frame cap 120 FPS (uncapped runs "
             "reached ~1,400 FPS and made the GPU coil-whine), " + lighting + ". The camera walks a "
             "fixed route at 8 m/s. GPU: RTX 4070 Ti. Frames within 2 s of start and around the "
             "screenshot are excluded.", "",
             "| Map | Median FPS | 1% low | 0.1% low | Hitches >100ms | GPU ms | Est. GPU-limited FPS | Draw calls | SetPass | Triangles | Unity gfx driver (MB) |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    # The result keys are camelCase because Unity's player writes them
    for scene, result in results.items():
        lines.append(f"| {scene} | {result['medianFps']:.0f} | {result['lowFps1pct']:.0f} | {result['lowFps01pct']:.0f} | "
                     f"{result['hitchesOver100ms']} | {result['gpuFrameMs']:.2f} | {result['estGpuLimitedFps']:.0f} | "
                     f"{result['drawCalls']} | {result['setPassCalls']} | {result['triangles']} | {result['gfxDriverMemoryMB']:.0f} |")
    lines += ["", "## Pass / fail", ""]
    for label, key in (("Median FPS", "medianFps"), ("1% low FPS", "lowFps1pct")):
        lowest = min(result[key] for result in results.values())
        lines.append(f"- {label} >= 30 on every map: lowest {lowest:.0f} **{'PASS' if lowest >= 30 else 'FAIL'}**")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    with open(report_path, "w") as file:
        file.write("\n".join(lines) + "\n")


# ---- Main ----

if __name__ == "__main__":
    # Stop early, with the fix, if a tool is not where the settings say
    for variable, tool_path in (("BLENDER_EXE", blender_executable), ("UNITY_EXE", unity_executable)):
        if not os.path.exists(tool_path):
            sys.exit(f"{tool_path} not found: set the {variable} environment variable to its path")

    for tag in map_tags:
        print(f"{tag}: USD {export_usd(tag)}", flush=True)
    subprocess.run([blender_python, "src/compose_usd.py"], check=True)
    os.makedirs(maps_directory, exist_ok=True)
    for tag in map_tags:
        if copy_to_unity(tag):
            print(f"{tag}: copied into Unity", flush=True)
        save_player_files(tag)
    copy_palette()
    write_texture_effects()

    for method in ("ImportAll", "FixMaterials", "BuildScenes"):
        run_unity("MapBuilder." + method)
        print("unity", method, "done", flush=True)
        # The first import fills Unity's package cache, which the USD patch copies from
        if method == "ImportAll":
            patch_usd_package()
    # Baked after BuildScenes, because each bake starts from the map's freshly built scene
    for tag in baked_maps:
        run_unity("LightBaking.Bake", ("-bakeMap", tag), graphics=True)
        print("unity LightBaking", tag, "done", flush=True)
    run_unity("MapBuilder.BuildPlayer")
    print("unity BuildPlayer done", flush=True)

    scenes = map_tags + [tag + "_baked" for tag in baked_maps]
    for scene in scenes:
        result = run_player(scene)
        summary_keys = ("medianFps", "lowFps1pct", "gpuFrameMs", "drawCalls", "triangles")
        print(scene, {key: result[key] for key in summary_keys}, flush=True)
    write_report()
