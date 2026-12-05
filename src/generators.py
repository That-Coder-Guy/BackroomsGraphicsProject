import os
import re
import subprocess
from xml.etree import ElementTree

import numpy as np
from PIL import Image


# Folder containing the external MarkovJunior executable and resources
markovFolder: str = "third_party/MarkovJunior/bin"
# Name of the map generation model to load and run
modelName: str = "BackroomsSingleFloor"
# Path to the XML rules file defining how the map is generated
grammarFile: str = f"src/grammars/{modelName}.xml"
# Default width and height of the map grid before any size scaling
defaultMapSize: int = 121

# Maps engine letters to simplified project letters
# H is hallway R is room D is door P is pillar and anything else becomes wall
engineToProjectSymbols: dict[str, str] = {
    "F": "H", "K": "H", "J": "H",
    "C": "R", "E": "R", "U": "R",
    "O": "D",
    "P": "P"
}


# Creates a maze in a square grid using a random depth first search
# Digs tunnels through solid walls and backtracks at dead ends
def generateDfs(size: int, seed: int) -> np.ndarray:
    randomGen: np.random.Generator = np.random.default_rng(seed)

    # Create a square grid filled with wall ASCII codes
    wallCode: int = ord("W")
    hallwayCode: int = ord("H")
    grid: np.ndarray = np.full((size, size), wallCode, dtype=np.uint8)

    # Start digging at row 1 column 1 and track the path history
    startPosition: tuple[int, int] = (1, 1)
    grid[startPosition] = hallwayCode
    pathHistory: list[tuple[int, int]] = [startPosition]

    # Jump 2 spaces at a time to leave a 1 tile thick wall between hallways
    possibleDirections: list[tuple[int, int]] = [
        (0, 2),
        (0, -2),
        (2, 0),
        (-2, 0)
    ]

    # Keep digging until the path has backtracked all the way to the start
    while len(pathHistory) > 0:
        currentRow: int
        currentCol: int
        currentRow, currentCol = pathHistory[-1]

        # Check all 4 directions for untouched wall cells inside the border
        validMoves: list[tuple[int, int]] = []
        for rowStep, colStep in possibleDirections:
            nextRow: int = currentRow + rowStep
            nextCol: int = currentCol + colStep
            isInsideMap: bool = (1 <= nextRow <= size - 2) and (1 <= nextCol <= size - 2)

            if isInsideMap and grid[nextRow, nextCol] == wallCode:
                validMoves.append((rowStep, colStep))

        # Step backward if a dead end is reached
        if len(validMoves) == 0:
            pathHistory.pop()
            continue

        # Pick a random valid direction from the available options
        randomIndex: int = randomGen.integers(len(validMoves))
        rowStep: int
        colStep: int
        rowStep, colStep = validMoves[randomIndex]

        # Carve through the middle wall separating the two spots
        middleRow: int = currentRow + (rowStep // 2)
        middleCol: int = currentCol + (colStep // 2)
        grid[middleRow, middleCol] = hallwayCode

        # Carve the destination spot and add it to the path history
        newRow: int = currentRow + rowStep
        newCol: int = currentCol + colStep
        grid[newRow, newCol] = hallwayCode
        pathHistory.append((newRow, newCol))

    return grid


# Reads the XML color guide and returns a dictionary mapping
# RGB color tuples to their matching map symbol letters
def readPalette() -> dict[tuple[int, ...], str]:
    palettePath: str = f"{markovFolder}/resources/palette.xml"
    xmlTree: ElementTree.ElementTree = ElementTree.parse(palettePath)
    root: ElementTree.Element = xmlTree.getroot()

    # Loop through each color entry in the XML file
    colorToSymbol: dict[tuple[int, ...], str] = {}
    for colorEntry in root:
        hexCode: str | None = colorEntry.get("value")
        symbol: str | None = colorEntry.get("symbol")

        # Convert the hex color string into an RGB number tuple
        if hexCode is not None and symbol is not None:
            rgbTuple: tuple[int, ...] = tuple(bytes.fromhex(hexCode))
            colorToSymbol[rgbTuple] = symbol

    return colorToSymbol


# Scales the XML rule step counts based on the total map area
# Larger maps get more steps so rooms and hallways stay evenly dense
def scaleGrammar(size: int) -> str:
    with open(grammarFile, "r", encoding="utf-8") as file:
        xmlText: str = file.read()

    # Skip the math if the requested size matches the default size
    if size == defaultMapSize:
        return xmlText

    areaMultiplier: float = (size / defaultMapSize) ** 2

    # Helper function to multiply each step count found in the XML text
    def multiplyStepCount(match: re.Match) -> str:
        tagStart: str = match.group(1)
        originalSteps: int = int(match.group(2))
        tagEnd: str = match.group(3)

        # Scale the step count while keeping at least 1 step
        newSteps: int = max(1, round(originalSteps * areaMultiplier))
        return f"{tagStart}{newSteps}{tagEnd}"

    # Find every step attribute in the XML and replace it with the scaled number
    pattern: str = r'(<one[^>]*?steps=")(\d+)(")'
    updatedXml: str = re.sub(pattern, multiplyStepCount, xmlText)
    return updatedXml


# Runs the external MarkovJunior program to generate a map image
# Converts each pixel color back into a 2D grid of symbol codes
def runMarkovEngine(size: int, seed: int) -> np.ndarray:
    # Save the size adjusted rules into the models folder
    scaledRules: str = scaleGrammar(size)
    modelOutputPath: str = f"{markovFolder}/models/{modelName}.xml"
    with open(modelOutputPath, "w", encoding="utf-8") as file:
        file.write(scaledRules)

    # Write the configuration file specifying the map size and random seed
    configText: str = (
        f'<models>'
        f'<model name="{modelName}" size="{size}" amount="1" seeds="{seed}" pixelsize="1"/>'
        f'</models>'
    )
    with open(f"{markovFolder}/models.xml", "w", encoding="utf-8") as file:
        file.write(configText)

    # Make sure the MarkovJunior program exists before running it
    exePath: str = f"{markovFolder}/MarkovJunior.exe"
    if not os.path.exists(exePath):
        raise SystemExit("MarkovJunior is not built. Follow the setup commands under Requirements in README.md.")

    # Run the external program and wait for it to finish
    fullExePath: str = os.path.abspath(exePath)
    subprocess.run([fullExePath], cwd=markovFolder, check=True, stdout=subprocess.DEVNULL)

    # Open the generated PNG image and read its pixel colors
    outputImagePath: str = f"{markovFolder}/output/{modelName}_{seed}.png"
    image: Image.Image = Image.open(outputImagePath).convert("RGB")
    pixelArray: np.ndarray = np.array(image)

    # Prepare an empty grid to hold the converted letter codes
    height: int
    width: int
    height, width, _ = pixelArray.shape
    engineGrid: np.ndarray = np.zeros((height, width), dtype=np.uint8)
    colorPalette: dict[tuple[int, ...], str] = readPalette()

    # Match each RGB color to its letter code and fill the grid
    for rgbColor, symbol in colorPalette.items():
        matchingPixels: np.ndarray = (pixelArray == rgbColor).all(axis=2)
        engineGrid[matchingPixels] = ord(symbol)

    return engineGrid


# Translates engine symbols into project symbols and figures out
# whether each ceiling lamp sits above a hallway or a room
def convertToProjectGrid(engineGrid: np.ndarray) -> np.ndarray:
    height: int
    width: int
    height, width = engineGrid.shape
    projectGrid: np.ndarray = np.full((height, width), ord("W"), dtype=np.uint8)

    # Replace engine symbols with simplified project symbols
    for engineLetter, projectLetter in engineToProjectSymbols.items():
        matchingTiles: np.ndarray = (engineGrid == ord(engineLetter))
        projectGrid[matchingTiles] = ord(projectLetter)

    # Loop through every tile to find ceiling lamps
    for row in range(height):
        for col in range(width):
            if engineGrid[row, col] == ord("L"):
                # Check the 4 neighboring tiles and treat map borders as walls
                up: int = engineGrid[row - 1, col] if row > 0 else ord("W")
                down: int = engineGrid[row + 1, col] if row < height - 1 else ord("W")
                left: int = engineGrid[row, col - 1] if col > 0 else ord("W")
                right: int = engineGrid[row, col + 1] if col < width - 1 else ord("W")

                # Check if the lamp touches a hallway or sits between two walls
                touchesHallway: bool = (ord("F") in [up, down, left, right])
                betweenTwoWalls: bool = (left == ord("W") and right == ord("W")) or (up == ord("W") and down == ord("W"))

                # Place a hallway floor under hallway lamps and a room floor under others
                if touchesHallway or betweenTwoWalls:
                    projectGrid[row, col] = ord("H")
                else:
                    projectGrid[row, col] = ord("R")

    return projectGrid


# Runs the map generator and converts the output to project symbols
# Returns the final map grid along with a list of lamp coordinates
def generateMarkov(size: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rawEngineGrid: np.ndarray = runMarkovEngine(size, seed)
    cleanMapGrid: np.ndarray = convertToProjectGrid(rawEngineGrid)
    lampCoordinates: np.ndarray = np.argwhere(rawEngineGrid == ord("L"))

    return cleanMapGrid, lampCoordinates