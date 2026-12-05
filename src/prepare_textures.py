import os
import shutil

import bpy
import numpy

#NOTE: Run this script inside Blender, from the repository root.

# Global Variables

resolution = "2k"
texture_root = "assets/textures"
pack_names = ["ceiling_interior", "coated_pine", "dirty_carpet", "plastered_wall", "concrete_wall_007"]
wall_tint = numpy.array([1.0, 0.86, 0.38])


# Helper Functions

def convert_to_png(source_path, destination_path, color_space):
    """Load any image and save it as a PNG."""
    image = bpy.data.images.load(source_path)
    image.colorspace_settings.name = color_space

    image.pixels[0] # reading a pixel forces Blender to actually load the file

    image.file_format = "PNG"
    image.filepath_raw = destination_path
    image.save()


def tint_png(png_path, tint):
    """Multiply an image's color by a tint, so the color is stored in the texture itself."""
    image = bpy.data.images.load(png_path)
    pixels = numpy.empty(len(image.pixels), dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(-1, 4)
    pixels[:, :3] *= tint
    image.pixels.foreach_set(pixels.ravel())
    image.filepath_raw = png_path
    image.file_format = "PNG"
    image.save()


# Main Code
for pack_name in pack_names:
    pack_directory = os.path.abspath(f"{texture_root}/{pack_name}")
    raw_directory = f"{pack_directory}/_raw/{resolution}"

    diffuse_png = f"{pack_directory}/{pack_name}_diff.png"
    convert_to_png(f"{raw_directory}/{pack_name}_diff_{resolution}.jpg", diffuse_png, "sRGB")
    convert_to_png(f"{raw_directory}/{pack_name}_rough_{resolution}.exr", f"{pack_directory}/{pack_name}_rough.png", "Non-Color")
    convert_to_png(f"{raw_directory}/{pack_name}_nor_gl_{resolution}.exr", f"{pack_directory}/{pack_name}_nor.png", "Non-Color")
    height_path = f"{raw_directory}/{pack_name}_disp_{resolution}.png"
    if os.path.exists(height_path):
        shutil.copyfile(height_path, f"{pack_directory}/{pack_name}_disp.png")

    # A tint the wall texture to make it the iconic backrooms yellow.
    if pack_name == "plastered_wall":
        tint_png(diffuse_png, wall_tint)
    print("prepared", pack_name)
