"""CPU mapping. All native library work paths are relative to the job directory."""

from __future__ import annotations

import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import pycolmap as colmap

from .settings import available_gib

WIDTH = 1152
cv2.setNumThreads(1)
colmap.logging.minloglevel = colmap.logging.WARNING


@dataclass
class Frame:
    name: str
    xy: np.ndarray
    features: np.ndarray

    @property
    def source(self) -> str:
        return self.name.split("/")[0]


def sample(video, interval):
    """Sequentially decode. Use frame numbers so test and reference sets are disjoint."""
    capture = cv2.VideoCapture(str(video), cv2.CAP_FFMPEG)
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if not capture.isOpened() or not 0 < fps <= 1000 or not math.isfinite(count):
            raise ValueError(
                f"無法讀取「{video.name}」，請確認檔案完整，或轉成 MP4 再試。"
            )
        index = 0
        step = max(1, round(fps * interval))
        while capture.grab():
            if index % step == 0:
                ok, image = capture.retrieve()
                if not ok:
                    raise ValueError(
                        f"無法解碼「{video.name}」的第 {index + 1} 張畫面。"
                    )
                height, width = image.shape[:2]
                ratio = min(1.0, WIDTH / max(width, height))
                if ratio < 1:
                    image = cv2.resize(
                        image, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA
                    )
                yield index, index / fps, image, min(1, index / max(1, count))
            index += 1
        if index == 0 or index < count * 0.97:
            raise ValueError(f"「{video.name}」讀取中斷，請檢查影片或另存成 MP4。")
    finally:
        capture.release()


def describe(image, name="", limit=3200):
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    keys, desc = cv2.SIFT_create(nfeatures=limit).detectAndCompute(gray, None)
    if desc is None:
        return Frame(name, np.empty((0, 2), np.float32), np.empty((0, 128), np.float32))
    xy = np.array([key.pt for key in keys], np.float32) + 0.5
    # RootSIFT, kept in the same coordinate and descriptor convention at query time.
    desc /= np.maximum(desc.sum(axis=1, keepdims=True), 1)
    return Frame(name, xy, np.sqrt(desc, out=desc))


def prepare(videos, profiles, plan, progress):
    durations = []
    for video in videos:
        cap = cv2.VideoCapture(str(video), cv2.CAP_FFMPEG)
        try:
            fps = cap.get(cv2.CAP_PROP_FPS)
            if not cap.isOpened() or not 0 < fps <= 1000:
                raise ValueError(
                    f"無法讀取「{video.name}」，請確認影片完整或轉成 MP4。"
                )
            durations.append(cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps)
        finally:
            cap.release()
    # DIRECT needs 100 registered views per independent area for gravity alignment.
    # Keep ~135 samples on short clips so each can stand alone after withholding 1/8.
    intervals = [min(1.5, max(0.1, d / 135)) for d in durations]
    needed = sum(d / s for d, s in zip(durations, intervals))
    factor = max(1.0, needed / max(1, plan.max_frames - len(videos)))
    intervals = [s * factor for s in intervals]
    if max(intervals) > 5 or plan.max_frames < 100:
        raise ValueError(
            f"目前可用記憶體 {plan.available_gib:.1f} GB，這批影片需取樣過疏。請分批建圖或關閉其他程式。"
        )
    frames, probes = [], []
    for source, video in enumerate(videos):
        interval = intervals[source]
        folder = f"v{source + 1:03}"
        Path("images", folder).mkdir(parents=True)
        first = len(frames)
        for n, (index, seconds, image, fraction) in enumerate(sample(video, interval)):
            progress(
                24 * (source + fraction) / len(videos),
                f"讀取影片 {source + 1}/{len(videos)}  ·  {video.name}",
            )
            if n == 0:
                profiles[source].camera(image.shape[1], image.shape[0])
            if len(frames) >= plan.max_frames or (
                n % 30 == 0 and available_gib() < 0.7
            ):
                raise MemoryError(
                    "剩餘記憶體不足以繼續建圖，請先關閉其他程式或分批建圖。"
                )
            # Withhold every eighth sample, including its features, until verification.
            if n % 8 == 3:
                path = f"probe_{folder}_{index}.jpg"
                if not cv2.imwrite(path, image):
                    raise OSError("無法寫入驗證畫面，請檢查可用空間。")
                probes.append((source, index, seconds, path))
                continue
            name = f"{folder}/{index:08}.jpg"
            frame = describe(image, name, plan.features)
            if len(frame.xy) < 80:
                continue
            if not cv2.imwrite(f"images/{name}", image):
                raise OSError("無法寫入建圖畫面，請檢查可用空間。")
            frames.append(frame)
        if len(frames) - first < 5:
            raise ValueError(
                f"「{video.name}」可用畫面太少，請選擇至少 10 秒、清晰且有移動的影片。"
            )
    return frames, probes, intervals


def candidate_pairs(frames):
    """Combine nearby frames with visual retrieval over the entire flight collection."""
    rng = np.random.default_rng(42)
    subset = [
        f.features[rng.choice(len(f.xy), min(900, len(f.xy)), replace=False)]
        for f in frames
    ]
    owners = np.repeat(np.arange(len(frames)), [len(s) for s in subset])
    tree = cv2.flann_Index(np.vstack(subset), dict(algorithm=1, trees=4))
    sources = np.array([f.source for f in frames])
    pairs = set()
    for i, frame in enumerate(frames):
        # Exclude self votes. Count each descriptor at most once per candidate.
        nearest, _ = tree.knnSearch(subset[i][:450], 12, params=dict(checks=64))
        ids = owners[nearest]
        ids.sort(axis=1)
        votes = np.bincount(
            ids[np.diff(ids, axis=1, prepend=-1) != 0], minlength=len(frames)
        )
        same = sources == frame.source
        distance = np.abs(np.arange(len(frames)) - i)
        selected = set(np.flatnonzero(same & (distance > 0) & (distance <= 5)))
        for mask, limit in ((~same, 7), (same & (distance > 5), 3)):
            choices = np.flatnonzero(mask)
            selected.update(choices[np.argsort(-votes[choices])[:limit]])
        pairs.update((min(i, j), max(i, j)) for j in selected)
    return sorted(pairs)


def match_pair(pair, frames):
    i, j = pair
    tree = cv2.flann_Index(frames[j].features, dict(algorithm=1, trees=4))
    indices, distances = tree.knnSearch(frames[i].features, 2, params=dict(checks=48))
    valid = np.flatnonzero(distances[:, 0] < 0.78**2 * distances[:, 1])
    # A repeated texture must not contribute many observations of the same keypoint.
    valid = valid[np.argsort(distances[valid, 0])]
    _, unique = np.unique(indices[valid, 0], return_index=True)
    good = valid[unique]
    return np.column_stack((good, indices[good, 0])).astype(np.uint32)


def match(frames, profiles, plan, progress):
    progress(25, "搜尋不同影片中重疊的景物")
    pairs = candidate_pairs(frames)
    db_path = "features.db"
    reader = colmap.ImageReaderOptions(
        camera_model="SIMPLE_PINHOLE", default_focal_length_factor=0.8
    )
    colmap.Database.open(db_path).close()
    colmap.import_images(
        db_path, "images", colmap.CameraMode.PER_FOLDER, options=reader
    )
    with colmap.Database.open(db_path) as db:
        ids = {
            image.name.replace("\\", "/"): image.image_id
            for image in db.read_all_images()
        }
        fixed = set()
        for image in db.read_all_images():
            source = int(image.name[1:4]) - 1
            if profiles[source].values and image.camera_id not in fixed:
                cam = db.read_camera(image.camera_id)
                db.update_camera(
                    profiles[source].camera(cam.width, cam.height, cam.camera_id)
                )
                fixed.add(cam.camera_id)
        for frame in frames:
            db.write_keypoints(ids[frame.name], frame.xy)
        with (
            ThreadPoolExecutor(plan.workers) as pool,
            open("pairs.txt", "w", encoding="ascii") as out,
        ):
            for n, ((i, j), matches) in enumerate(
                zip(pairs, pool.map(lambda p: match_pair(p, frames), pairs))
            ):
                if n % 20 == 0:
                    progress(30 + 29 * n / len(pairs), f"比對畫面  ·  {n}/{len(pairs)}")
                if len(matches) < 20:
                    continue
                a, b = frames[i].name, frames[j].name
                db.write_matches(ids[a], ids[b], matches)
                print(a, b, file=out)
    progress(60, "檢查景物的幾何位置")
    if not Path("pairs.txt").stat().st_size:
        raise ValueError("找不到重疊景物，請選用移動平穩、有共同地標的影片。")
    colmap.verify_matches(db_path, "pairs.txt")
    with colmap.Database.open(db_path) as db:
        names = {im.image_id: im.name[:4] for im in db.read_all_images()}
        verified = [
            colmap.pair_id_to_image_pair(p)
            for p, n in zip(*db.read_two_view_geometry_num_inliers())
            if n >= 30
        ]
    if len(verified) < 3:
        raise ValueError(
            f"比對 {len(pairs)} 組畫面，僅 {len(verified)} 組有至少 30 個一致特徵。請補拍重疊地標，避免模糊、純水面或原地旋轉。"
        )
    return (
        groups(names, verified),
        fixed,
        dict(candidate_pairs=len(pairs), verified_pairs=len(verified)),
    )


def groups(names, verified):
    """Require several distinct views on each side before joining video coordinate systems."""
    links = defaultdict(lambda: (set(), set()))
    components = [{source} for source in sorted(set(names.values()))]
    for a, b in verified:
        if names[a] == names[b]:
            continue
        if names[a] > names[b]:
            a, b = b, a
        left, right = links[names[a], names[b]]
        left.add(a)
        right.add(b)
    for pair, (left, right) in links.items():
        if min(len(left), len(right)) >= 3:
            joined = [group for group in components if group.intersection(pair)]
            components = [group for group in components if group not in joined]
            components.append(set.union(*joined))
    return sorted([sorted(group) for group in components])


def reconstruct(sources, fixed, plan, output):
    with colmap.Database.open("features.db") as db:
        images = [im for im in db.read_all_images() if im.name[:4] in sources]
    names = [im.name for im in images]
    cameras = {im.camera_id for im in images}
    locked = cameras & fixed
    Path(output).mkdir()
    params = dict(
        num_threads=plan.workers, random_seed=42, min_num_matches=30, image_names=names
    )
    if locked and locked != cameras:
        # The incremental solver supports mixing fixed and variable intrinsics.
        options = colmap.IncrementalPipelineOptions(**params, constant_cameras=locked)
        models = colmap.incremental_mapping("features.db", "images", output, options)
    else:
        options = colmap.GlobalPipelineOptions(**params)
        options.mapper.global_positioning.use_gpu = False
        options.mapper.bundle_adjustment.ceres.use_gpu = False
        options.mapper.bundle_adjustment.refine_focal_length = not locked
        models = colmap.global_mapping("features.db", "images", output, options)
    if not models:
        raise ValueError(
            "特徵比對後無法重建相機位置。請檢查相機內參、增加側向移動與不同角度的重疊畫面。"
        )
    model = max(models.values(), key=lambda m: m.num_reg_images())
    if model.num_points3D() < 100:
        raise ValueError(
            f"只重建出 {model.num_points3D()} 個立體地標。請使用清晰且有視角變化的影片。"
        )
    model.update_point_3d_errors()
    return model
