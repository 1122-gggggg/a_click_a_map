"""Compact visual landmarks, connection evidence and camera pose estimation."""

from __future__ import annotations

import itertools
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
import pycolmap as colmap

from .settings import Calibration


def landmarks(model, frames):
    """Average the RootSIFT observations of each triangulated point."""
    references = {frame.name: frame for frame in frames}
    images = {
        i: references[model.image(i).name.replace("\\", "/")]
        for i in model.reg_image_ids()
    }
    links = defaultdict(lambda: [0, set(), set()])
    points, features = [], []
    for point in model.points3D.values():
        if point.error > 3 or point.track.length() < 3:
            continue
        sightings = defaultdict(set)
        observations = []
        for elem in point.track.elements:
            frame = images[elem.image_id]
            sightings[frame.source].add(elem.image_id)
            observations.append(frame.features[elem.point2D_idx])
        for a, b in itertools.combinations(sorted(sightings), 2):
            link = links[a, b]
            link[0] += 1
            link[1].update(sightings[a])
            link[2].update(sightings[b])
        features.append(np.sum(observations, axis=0))
        points.append(point.xyz)
    if len(points) < 100:
        raise ValueError("穩定的立體地標太少，請補拍更多角度或減少模糊畫面。")
    descriptors = np.asarray(features, np.float32)
    descriptors /= np.maximum(np.linalg.norm(descriptors, axis=1, keepdims=True), 1e-6)
    evidence = [
        dict(a=a, b=b, points=n, views_a=len(left), views_b=len(right))
        for (a, b), (n, left, right) in sorted(links.items())
    ]
    return np.asarray(points), descriptors, evidence


def connected(sources, evidence):
    reached = {sources[0]}
    while True:
        before = len(reached)
        for link in evidence:
            if link["points"] >= 30 and min(link["views_a"], link["views_b"]) >= 3:
                pair = {link["a"], link["b"]}
                if pair & reached:
                    reached.update(pair)
        if len(reached) == before:
            return reached == set(sources)


def pose(xy, xyz, width, height, profile=Calibration()):
    """Require unique landmarks, spatial support and geometrically consistent inliers."""
    if len(xy) < 20:
        return None
    size = max(width, height)
    camera = profile.camera(width, height)
    options = colmap.AbsolutePoseEstimationOptions(
        estimate_focal_length=not profile.values
    )
    options.ransac.max_error = 4
    options.ransac.random_seed = 42
    result = colmap.estimate_and_refine_absolute_pose(
        xy,
        xyz,
        camera,
        options,
        colmap.AbsolutePoseRefinementOptions(refine_focal_length=not profile.values),
    )
    if result is None or (
        not profile.values
        and not 0.35 * size <= camera.mean_focal_length() <= 2.5 * size
    ):
        return None
    mask = result["inlier_mask"]
    if mask.sum() < max(20, 0.15 * len(xy)):
        return None
    area = cv2.contourArea(cv2.convexHull(xy[mask].astype(np.float32)))
    if area < 0.03 * width * height:
        return None
    transform = result["cam_from_world"]
    projected = camera.img_from_cam(transform * xyz[mask])
    median = np.median(np.linalg.norm(projected - xy[mask], axis=1))
    if not np.isfinite(median) or median > 2.5:
        return None
    return dict(
        center=transform.inverse().translation.tolist(),
        camera_from_world=transform.matrix().tolist(),
        focal_px=camera.mean_focal_length(),
        inliers=int(mask.sum()),
        median_error_px=float(median),
    )


class Locator:
    def __init__(self, path: Path):
        with np.load(path, allow_pickle=False) as data:
            self.xyz = data["xyz"]
            self.descriptors = data["descriptors"]
        n = len(self.xyz)
        if (
            n < 100
            or self.xyz.shape != (n, 3)
            or self.descriptors.shape != (n, 128)
            or self.descriptors.dtype != np.float32
            or not np.isfinite(self.xyz).all()
            or not np.isfinite(self.descriptors).all()
        ):
            raise ValueError("地圖檔內容不完整，請重新建圖或選擇其他地圖。")
        self.index = cv2.flann_Index(self.descriptors, dict(algorithm=1, trees=6))

    def locate(self, frame, width, height, profile):
        if len(frame.xy) < 20:
            return None
        ids, dist = self.index.knnSearch(frame.features, 2, params=dict(checks=128))
        good = np.flatnonzero(dist[:, 0] < 0.85**2 * dist[:, 1])
        good = good[np.argsort(dist[good, 0])]
        _, unique = np.unique(ids[good, 0], return_index=True)
        selected = good[unique]
        return pose(
            frame.xy[selected], self.xyz[ids[selected, 0]], width, height, profile
        )
