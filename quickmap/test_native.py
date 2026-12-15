"""Native entry point, including actual CPU matching, camera and failure paths."""

from __future__ import annotations

import errno
import json
import os
import sys
from zipfile import ZipFile

import pytest

if sys.version_info < (3, 11):
    pytest.skip("Native desktop requires Python 3.11", allow_module_level=True)

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
pytest.importorskip("pycolmap")
pytest.importorskip("psutil")
from quickmap import geometry, localization, pipeline, settings  # noqa: E402


def test_calibration():
    camera = settings.profile("anafi").camera(1920, 1080)
    assert camera.model_name == "PINHOLE"
    assert np.allclose(
        camera.params,
        [1440.7279649640706, 1437.2942620721812, 1006.2251477118224, 538.0787720175212],
    )
    assert settings.profile("auto").camera(640, 480).model_name == "SIMPLE_PINHOLE"
    with pytest.raises(ValueError, match="畫面比例"):
        settings.profile("anafi").camera(640, 480)
    with pytest.raises(ValueError, match="像素"):
        settings.manual([640, 480, 0, 400, 320, 240])


def test_adaptive_memory(monkeypatch):
    monkeypatch.setattr(settings, "available_gib", lambda: 3)
    small = settings.budget()
    monkeypatch.setattr(settings, "available_gib", lambda: 16)
    large = settings.budget()
    assert small.max_frames < large.max_frames and small.features < large.features
    assert small.workers <= large.workers
    monkeypatch.setattr(settings, "available_gib", lambda: 0.5)
    with pytest.raises(MemoryError):
        settings.budget()


def test_weak_links_cannot_merge_areas():
    sources = {1: "a", 2: "a", 3: "a", 4: "b", 5: "b", 6: "b", 7: "c"}
    assert geometry.groups(sources, [(1, 4), (1, 5), (1, 6)]) == [["a"], ["b"], ["c"]]
    assert geometry.groups(sources, [(1, 4), (2, 5), (3, 6)]) == [["a", "b"], ["c"]]
    good = dict(a="a", b="b", points=40, views_a=5, views_b=4)
    assert localization.connected(["a", "b"], [good])
    assert not localization.connected(["a", "b"], [dict(good, points=4)])


def test_pose_real_pnp():
    xyz = np.random.default_rng(7).normal(size=(100, 3)) + [0, 0, 7]
    xy = xyz[:, :2] / xyz[:, 2, None] * 800 + [576, 324]
    for camera in [
        settings.Calibration(),
        settings.manual([1152, 648, 800, 800, 576, 324]),
    ]:
        pose = localization.pose(xy, xyz, 1152, 648, camera)
        assert pose["inliers"] == 100
        assert np.linalg.norm(pose["center"]) < 1e-5
    assert localization.pose(xy[:8], xyz[:8], 1152, 648) is None


def test_pack_is_relative_and_contains_checksums(tmp_path):
    folder = tmp_path / "測試 folder"
    folder.mkdir()
    (folder / "abc").write_bytes(b"example")
    output = tmp_path / "map.zip"
    pipeline.pack(folder, {"checks": []}, output)
    with ZipFile(output) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["schema"] == "acam-portable/v1"
        assert manifest["files"] == {"abc": pipeline.sha256_file(folder / "abc")}
        assert z.testzip() is None


def test_diagnostics_and_no_false_success(tmp_path):
    assert "記憶體" in pipeline.explain(RuntimeError("std::bad_alloc"))
    assert "磁碟" in pipeline.explain(OSError(errno.ENOSPC, "disk"))
    assert "權限" in pipeline.explain(PermissionError()) or "存取" in pipeline.explain(
        PermissionError()
    )
    video = tmp_path / "測試 影片.MP4"
    video.write_bytes(b"not a video")
    out = tmp_path / "輸出"
    out.mkdir()
    events = []
    assert not pipeline.worker(
        [video], [settings.Calibration()], out, out, events.append
    )
    assert events[-1][0] == "error" and "影片" in events[-1][2]
    assert (out / "error.log").is_file()
    assert not (out / "map.zip").exists()


def test_native_backend_video_sift_geometry(tmp_path, monkeypatch):
    """Read real encoded frames and verify matched points using COLMAP on each OS."""
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "中文 測試片.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (480, 270))
    assert writer.isOpened()
    rng = np.random.default_rng(74)
    texture = rng.integers(0, 256, size=(270, 640, 3), dtype=np.uint8)
    for i in range(14):
        writer.write(texture[:, i * 5 : i * 5 + 480])
    writer.release()
    frames = []
    os.makedirs("images/v001")
    for i, _, image, _ in geometry.sample(path, 0.2):
        name = f"v001/{i:08}.jpg"
        assert cv2.imwrite("images/" + name, image)
        frames.append(geometry.describe(image, name, 800))
    assert len(frames) == 7
    groups, fixed, stats = geometry.match(
        frames, [settings.profile("anafi")], settings.budget(), lambda *a: None
    )
    assert groups == [["v001"]] and len(fixed) == 1
    assert stats["verified_pairs"] >= 3


def test_native_solver_preserves_fixed_calibration(tmp_path, monkeypatch):
    """Exercise the actual platform wheel and optimizer, not just import checks."""
    monkeypatch.chdir(tmp_path)
    colmap = geometry.colmap
    os.mkdir("images")
    params = [845.0, 852.0, 512.0, 384.0]
    opt = colmap.SyntheticDatasetOptions(
        num_rigs=1,
        num_frames_per_rig=12,
        num_points3D=260,
        camera_model_id=colmap.CameraModelId.PINHOLE,
        camera_params=params,
        camera_has_prior_focal_length=True,
        two_view_geometry_has_relative_pose=True,
    )
    with colmap.Database.open("features.db") as db:
        generated = colmap.synthesize_dataset(opt, db)
        sources = {im.name[:4] for im in db.read_all_images()}
        for im in db.read_all_images():
            assert cv2.imwrite("images/" + im.name, np.zeros((768, 1024, 3), np.uint8))
    reconstruction = geometry.reconstruct(
        sources, set(generated.cameras.keys()), settings.budget(), "model"
    )
    assert reconstruction.num_reg_images() == 12
    assert reconstruction.num_points3D() >= 240
    for camera in reconstruction.cameras.values():
        np.testing.assert_allclose(camera.params, params)
