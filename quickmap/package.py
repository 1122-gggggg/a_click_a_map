"""Make a self-contained desktop directory for the current operating system."""

import os
import shutil
import sys
from pathlib import Path

import PyInstaller.__main__


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    libraries = []
    # Some standalone Python builds place Tcl 9 outside the system linker path.
    if sys.platform.startswith("linux"):
        for library in (Path(sys.base_prefix) / "lib").glob("libtcl*.so"):
            libraries.extend(["--add-binary", f"{library}:."])
    PyInstaller.__main__.run(
        [
            *libraries,
            "--clean",
            "--noconfirm",
            "--onedir",
            "--name",
            "ACAM",
            "--windowed" if sys.platform == "win32" else "--console",
            "--add-data",
            "configs/river_intrinsics_undistorted.json:configs",
            "--collect-all",
            "pycolmap",
            "--copy-metadata",
            "pycolmap",
            "--copy-metadata",
            "numpy",
            "--copy-metadata",
            "opencv-python-headless",
            "--copy-metadata",
            "psutil",
            "quick_map.py",
        ]
    )
    for filename in ("LICENSE", "NOTICE", "README.md"):
        shutil.copyfile(root / filename, root / "dist/ACAM" / filename)


if __name__ == "__main__":
    main()
