import numpy
from scipy import ndimage

# Global Variables

walkable_codes = [ord(symbol) for symbol in "HRD"]
room_codes = [ord(symbol) for symbol in "RP"]


# Functions

def region_sizes(mask):
    """Cell counts of the connected True regions of `mask`."""
    labels, _ = ndimage.label(mask)
    return numpy.bincount(labels.ravel())[1:].tolist()   # label 0 is the background


def door_pairs(grid):
    """Map each pair of features that a door joins to the list of door cells joining them."""
    # Number every feature
    room_labels, room_count = ndimage.label(numpy.isin(grid, room_codes))
    hallway_labels, _ = ndimage.label(grid == ord("H"))
    feature_numbers = numpy.where(hallway_labels > 0, hallway_labels + room_count, room_labels)

    pairs = {}
    for y, x in zip(*numpy.nonzero(grid == ord("D"))):
        for side_a, side_b in (((y, x - 1), (y, x + 1)), ((y - 1, x), (y + 1, x))):
            feature_a, feature_b = feature_numbers[side_a], feature_numbers[side_b]
            if feature_a and feature_b and feature_a != feature_b:
                pairs.setdefault(frozenset((feature_a, feature_b)), []).append((y, x))
    return pairs


def measure(grid):
    """Return connectivity, room and door statistics for one grid."""
    walkable = numpy.isin(grid, walkable_codes)
    walkable_cells = int(walkable.sum())
    largest_region = max(region_sizes(walkable), default=0)

    # Rooms are separate regions of room floor; doors are not part of them
    room_areas = region_sizes(numpy.isin(grid, room_codes))
    pillars = int((grid == ord("P")).sum())
    hall_cells = int(numpy.isin(grid, [ord("H"), ord("D")]).sum())
    door_lists = door_pairs(grid).values()

    return {
        "doors": sum(len(doors) for doors in door_lists),
        "pairs_3plus": sum(len(doors) >= 3 for doors in door_lists),
        "walkable_cells": walkable_cells,
        "connected_percent": round(100 * largest_region / walkable_cells, 2) if walkable_cells else 0.0,
        "rooms": len(room_areas),
        "room_sizes": len(set(room_areas)),
        "pillars": pillars,
        # Hallway share of the floor (pillars count as room floor)
        "hall_percent": round(100 * hall_cells / max(1, walkable_cells + pillars), 1),
    }


def passes_connectivity(statistics):
    """Threshold 1: at least 95% of walkable cells are connected."""
    return statistics["connected_percent"] >= 95.0


def passes_rooms(statistics):
    """Threshold 2 (per map): at least 5 rooms with at least 3 different sizes."""
    return statistics["rooms"] >= 5 and statistics["room_sizes"] >= 3
