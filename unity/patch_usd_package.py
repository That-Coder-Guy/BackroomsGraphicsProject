import glob
import os
import shutil
import sys


# Global Variables

project_directory = "unity/BackroomsHDRP"
embedded_package = f"{project_directory}/Packages/com.unity.formats.usd"

# Main Code

if not os.path.exists(embedded_package):
    # Unity keeps its downloaded copy here until an embedded copy replaces it
    cached_packages = glob.glob(f"{project_directory}/Library/PackageCache/com.unity.formats.usd@*")
    if not cached_packages:
        sys.exit("USD package not found: open the project in Unity once, then run this again.")
    shutil.copytree(cached_packages[0], embedded_package)

importer_path = f"{embedded_package}/Runtime/Scripts/IO/Materials/UrpShaderImporter.cs"
source = open(importer_path, encoding="utf-8").read()
source = source.replace("#if URP_AVAILABLE\n            UnityEditor.BaseShaderGUI",
                        "#if URP_AVAILABLE && UNITY_EDITOR\n            UnityEditor.BaseShaderGUI")
open(importer_path, "w", encoding="utf-8").write(source)
print("patched", importer_path)
