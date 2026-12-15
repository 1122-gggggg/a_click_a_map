"""Camera calibration and conservative CPU/RAM planning for the native workbench."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

import psutil
import pycolmap as colmap

from acam.calibration import load_calibration


@dataclass(frozen=True)
class Calibration:
    label: str = "自動估算"
    values: tuple = ()

    def camera(self, width, height, camera_id=1):
        if not self.values:
            return colmap.Camera.create_from_model_name(
                camera_id, "SIMPLE_PINHOLE", 0.8 * max(width, height), width, height
            )
        w, h, fx, fy, cx, cy = self.values
        if abs(width * h / (height * w) - 1) > 0.005:
            raise ValueError(
                f"相機設定為 {w}×{h}，與影片畫面比例不同。請確認裁切與錄影模式，或改用自動估算。"
            )
        return colmap.Camera(
            model="PINHOLE",
            width=width,
            height=height,
            camera_id=camera_id,
            params=[fx * width / w, fy * height / h, cx * width / w, cy * height / h],
            has_prior_focal_length=True,
        )


def manual(values, label="自行輸入"):
    try:
        w, h, fx, fy, cx, cy = map(float, values)
        if not (
            all(math.isfinite(x) for x in (w, h, fx, fy, cx, cy))
            and w.is_integer()
            and h.is_integer()
            and 0 < cx < w
            and 0 < cy < h
            and fx > 0
            and fy > 0
        ):
            raise ValueError
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(
            "請填寫原始畫面寬高、正數焦距 fx／fy，以及畫面內的中心點 cx／cy，單位為像素。"
        ) from exc
    return Calibration(label, (int(w), int(h), fx, fy, cx, cy))


def profile(value):
    if value == "auto":
        return Calibration()
    builtin = value == "anafi"
    path = (
        Path(__file__).resolve().parents[1]
        / "configs/river_intrinsics_undistorted.json"
        if builtin
        else Path(value)
    )
    try:
        config = load_calibration(path)
    except (ValueError, OSError) as exc:
        raise ValueError(
            f"無法載入「{path.name}」。請選擇已去畸變的 PINHOLE 相機 JSON。"
        ) from exc
    k = config["K"]
    return manual(
        [
            config["image_width"],
            config["image_height"],
            k[0][0],
            k[1][1],
            k[0][2],
            k[1][2],
        ],
        "ANAFI 預設" if builtin else path.name,
    )


def available_gib():
    available = psutil.virtual_memory().available
    # Respect parent cgroups on Linux, including container and WSL installations.
    if Path("/proc/self/cgroup").is_file():
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if not line.startswith("0::/"):
                continue
            root = Path("/sys/fs/cgroup")
            group = root / line[4:]
            while group.is_relative_to(root):
                try:
                    limit = int((group / "memory.max").read_text())
                    used = int((group / "memory.current").read_text())
                    available = min(available, limit - used)
                except (OSError, ValueError):
                    pass
                group = group.parent
    return max(0, available / 2**30)


@dataclass(frozen=True)
class Budget:
    workers: int
    max_frames: int
    features: int
    available_gib: float


def budget():
    ram = available_gib()
    if ram < 1.5:
        raise MemoryError(f"可用記憶體僅剩 {ram:.1f} GB，請關閉其他程式後再試。")
    cores = os.cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        cores = min(cores, len(os.sched_getaffinity(0)))
    return Budget(
        max(1, min(8, cores - 1, int(ram))),
        min(600, int((ram - 0.8) * 60)),
        1800 if ram < 5 else (6400 if ram >= 12 and cores >= 8 else 3200),
        round(ram, 2),
    )
