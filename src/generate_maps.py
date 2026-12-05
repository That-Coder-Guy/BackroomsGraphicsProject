import json
import math
import os
import time

import numpy as np
from PIL import Image

import generators
import metrics


# Folder where output PNGs and JSON files are saved
outputDirectory: str = "output"
# Random seeds used to generate repeatable map variations
seeds: list[int] = [101, 102, 103, 104, 105]
# Grid dimensions tested during generation
gridSizes: list[int] = [121, 200]

# Width and length of one grid cell in meters
cellSize: float = 2.0
# Distance from floor to ceiling in meters
wallHeight: float = 3.0
# Spacing interval in cells between ceiling lights for DFS maps
lightSpacing: int = 4

# Map letters that represent open walkable spaces
walkableSymbols: str = "HRD"
# Maps cell letters to the floor category name exported to JSON
floorKinds: dict[str, str] = {"H": "hall", "R": "room", "D": "door", "P": "room"}
# RGB colors used to draw each map letter in preview PNGs
previewColors: dict[str, tuple[int, int, int]] = {
    "W": (40, 40, 40),
    "H": (220, 200, 90),
    "R": (120, 170, 220),
    "D": (230, 120, 60),
    "P": (180, 60, 60)
}


# Colors each grid cell by its symbol and saves a scaled up PNG image
def savePreview(grid: np.ndarray, path: str, scale: int = 4) -> None:
    height: int
    width: int
    height, width = grid.shape
    pixels: np.ndarray = np.zeros((height, width, 3), dtype=np.uint8)

    # Paint each symbol with its matching RGB color
    for symbol, color in previewColors.items():
        matchingCells: np.ndarray = (grid == ord(symbol))
        pixels[matchingCells] = color

    # Enlarge the pixel grid so single cells are clearly visible
    scaledPixels: np.ndarray = pixels.repeat(scale, axis=0).repeat(scale, axis=1)
    previewImage: Image.Image = Image.fromarray(scaledPixels)
    previewImage.save(path)


# Converts the map grid into 3D world coordinates for floors ceilings walls and lights
# Saves all generated object coordinates and map metadata into a JSON file
def savePoints(grid: np.ndarray, seed: int, generator: str, path: str, lampCells: np.ndarray = None) -> None:
    rows: int
    columns: int
    rows, columns = grid.shape
    points: dict[str, list] = {"floor": [], "ceiling": [], "walls": [], "pillars": [], "lights": []}

    # Checks if a grid coordinate is outside the map or contains a solid wall
    def isSolid(row: int, col: int) -> bool:
        if not (0 <= row < rows and 0 <= col < columns):
            return True
        cellLetter: str = chr(grid[row, col])
        return cellLetter not in walkableSymbols and cellLetter != "P"

    # Directions to check neighboring tiles for wall placement
    neighborDirections: list[tuple[int, int]] = [(0, 1), (1, 0), (0, -1), (-1, 0)]

    # Loop through every cell in the grid to place world objects
    for row in range(rows):
        for col in range(columns):
            if isSolid(row, col):
                continue

            # Calculate the physical center of the current cell in meters
            symbol: str = chr(grid[row, col])
            centerX: float = (col + 0.5) * cellSize
            centerY: float = (row + 0.5) * cellSize

            # Place a floor and ceiling tile on every open cell
            points["floor"].append([centerX, centerY, floorKinds[symbol]])
            points["ceiling"].append([centerX, centerY])
            if symbol == "P":
                points["pillars"].append([centerX, centerY])

            # Place a wall panel along every edge that touches a solid wall
            for rowStep, colStep in neighborDirections:
                if isSolid(row + rowStep, col + colStep):
                    angle: float = math.degrees(math.atan2(-rowStep, -colStep))
                    wallX: float = centerX + (colStep * cellSize / 2)
                    wallY: float = centerY + (rowStep * cellSize / 2)
                    points["walls"].append([wallX, wallY, angle])

            # Place lights on a regular grid pattern for DFS maps
            if lampCells is None and symbol != "P":
                if col % lightSpacing == 1 and row % lightSpacing == 1:
                    points["lights"].append([centerX, centerY])

    # Place lights at exact lamp coordinates for MarkovJunior maps
    if lampCells is not None:
        for row, col in lampCells:
            if chr(grid[row, col]) in walkableSymbols:
                lampX: float = (col + 0.5) * cellSize
                lampY: float = (row + 0.5) * cellSize
                points["lights"].append([lampX, lampY])

    # Count how many items were placed in each category
    itemCounts: dict[str, int] = {}
    for categoryName, itemList in points.items():
        itemCounts[categoryName] = len(itemList)

    # Attach map summary details and write everything to the JSON file
    points["meta"] = {
        "seed": seed,
        "generator": generator,
        "grid": [columns, rows],
        "cell_size": cellSize,
        "wall_height": wallHeight,
        "counts": itemCounts
    }
    with open(path, "w") as file:
        json.dump(points, file)


# Formats test statistics into a markdown table and writes a pass or fail report
def writeReport(results: list[dict]) -> None:
    # Returns bold PASS or FAIL text based on a boolean check
    def verdict(passed: bool) -> str:
        return "**PASS**" if passed else "**FAIL**"

    # Build the header rows for the markdown metrics table
    lines: list[str] = [
        "# Layout Results, generated by src/generate_maps.py",
        "",
        "| Gen | Size | Seed | Secs | Walkable | Connected % | Rooms | Room sizes | Hall % | Pillars | Doors | Pairs 3+ doors |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|"
    ]

    # Add one table row for each generated map result
    for row in results:
        tableRow: str = (
            f"| {row['generator']} | {row['size']} | {row['seed']} | {row['seconds']} | "
            f"{row['walkable_cells']} | {row['connected_percent']} | {row['rooms']} | "
            f"{row['room_sizes']} | {row['hall_percent']} | {row['pillars']} | {row['doors']} | {row['pairs_3plus']} |"
        )
        lines.append(tableRow)

    lines.append("")
    lines.append("## Pass / fail")
    lines.append("")

    # Check if every map for each generator passes the connectivity threshold
    for generator in ("dfs", "markov"):
        allConnected: bool = True
        for row in results:
            if row["generator"] == generator and not metrics.passes_connectivity(row):
                allConnected = False
                break
        lines.append(f"- {generator}: connectivity >= 95% on every map: {verdict(allConnected)}")

    # Check how many MarkovJunior maps meet the room count and size variety rules
    for size in gridSizes:
        passingCount: int = 0
        for row in results:
            if row["generator"] == "markov" and row["size"] == size:
                if metrics.passes_rooms(row):
                    passingCount += 1

        passedRequirement: bool = (passingCount >= 4)
        lines.append(
            f"- markov {size}x{size}: maps with 5+ rooms and 3+ sizes: {passingCount}/5 "
            f"{verdict(passedRequirement)} (need 4/5)"
        )

    lines.append("- Unity 30 FPS at 1080p: see docs/RESULTS_UNITY_HDRP.md")

    # Save the complete report to the docs folder
    os.makedirs("docs", exist_ok=True)
    with open("docs/RESULTS.md", "w") as file:
        file.write("\n".join(lines) + "\n")


# Generates maps across all configured sizes seeds and algorithms
# Saves preview images JSON coordinate files and the final markdown report
def main() -> None:
    os.makedirs(outputDirectory, exist_ok=True)
    results: list[dict] = []

    # Loop through every combination of map size random seed and generator type
    for size in gridSizes:
        for seed in seeds:
            for generator in ("dfs", "markov"):
                # Measure only the map generation time
                startTime: float = time.perf_counter()
                grid: np.ndarray
                lampCells: np.ndarray

                if generator == "dfs":
                    grid = generators.generateDfs(size, seed)
                    lampCells = None
                else:
                    grid, lampCells = generators.generateMarkov(size, seed)

                elapsedSeconds: float = time.perf_counter() - startTime

                # Measure map quality statistics and add run details
                statistics: dict = metrics.measure(grid)
                statistics["generator"] = generator
                statistics["size"] = size
                statistics["seed"] = seed
                statistics["seconds"] = round(elapsedSeconds, 2)
                results.append(statistics)

                # Save the preview image and JSON coordinate data for this map
                tag: str = f"{generator}_{size}_{seed}"
                savePreview(grid, f"{outputDirectory}/{tag}.png")
                savePoints(grid, seed, generator, f"{outputDirectory}/{tag}.json", lampCells)
                print(tag, statistics)

    writeReport(results)

# Main code
if __name__ == "__main__":
    main()