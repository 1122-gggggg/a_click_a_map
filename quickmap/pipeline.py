"""Convert videos to a self-tested, relocatable, data-only ZIP."""

from __future__ import annotations

import errno
import shutil
import time
import traceback
from collections import Counter
from contextlib import chdir, suppress
from dataclasses import asdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import cv2
import numpy as np
import pycolmap as colmap

from acam.export_site import derive_gravity_alignment, sha256_file, write_json
from . import geometry
from .localization import Locator, connected, landmarks
from .settings import budget

FORMAT = "acam-portable/v1"
UNCLASSIFIED = "程式在處理資料時發生錯誤，請查看 error.log 中的階段與詳細訊息。"


def explain(error):
    message = str(error)
    if isinstance(error, OSError) and getattr(error, "winerror", None) in {8, 14, 1455}:
        return "Windows 可用記憶體或分頁檔空間不足。請關閉其他程式或分批建圖。"
    if isinstance(error, MemoryError) or any(
        key in message.lower()
        for key in (
            "out of memory",
            "bad_alloc",
            "cannot allocate",
            "insufficient memory",
        )
    ):
        return f"記憶體不足。請關閉其他程式、縮短影片或分批建圖。{error if isinstance(error, MemoryError) else ''}"
    if isinstance(error, PermissionError):
        return "無法存取檔案。請關閉佔用檔案的程式，改選可以寫入的資料夾。"
    if isinstance(error, OSError) and error.errno == errno.ENOSPC:
        return "磁碟空間不足。請清出空間或更換儲存位置。"
    if "disk is full" in message.lower() or "no space left" in message.lower():
        return "磁碟空間不足，請改選其他儲存位置。"
    if isinstance(error, FileExistsError):
        return "這個成果資料夾已經存在，請更換名稱。原有資料已保留。"
    if isinstance(error, FileNotFoundError):
        return "找不到影片或相機設定。請確認外接磁碟已連接，並重新選取檔案。"
    if isinstance(error, ValueError) and any(
        "\u4e00" <= c <= "\u9fff" for c in message
    ):
        return message
    return UNCLASSIFIED


def write_area(model, sources, number, frames, root):
    folder = root / f"area_{number:02d}"
    (folder / "model").mkdir(parents=True)
    if model.num_reg_images() < 100:
        raise ValueError(
            f"區域 {number} 只有 {model.num_reg_images()} 張成功重建的畫面，定位端需至少 100 張推算垂直方向。請加入更多清晰且重疊的沿途影片。"
        )
    try:
        derive_gravity_alignment(
            np.array(
                [
                    model.image(i).cam_from_world().matrix()[:, :3]
                    for i in model.reg_image_ids()
                ]
            )
        )
    except ValueError as exc:
        raise ValueError(
            "無法從相機方向推算垂直軸。請使用雲台保持水平，補拍不同朝向的畫面。"
        ) from exc
    xyz, descriptors, links = landmarks(model, frames)
    if not connected(sources, links):
        raise ValueError(
            f"影片間共用的立體地標不足，請分批建圖或補拍連接兩段路線的影片。共視統計 {links}"
        )
    # Expand the single focal length without changing projections. DIRECT expects PINHOLE.
    for camera in model.cameras.values():
        if camera.model == colmap.CameraModelId.SIMPLE_PINHOLE:
            f, cx, cy = camera.params
            camera.model = colmap.CameraModelId.PINHOLE
            camera.params = np.array([f, f, cx, cy])
    model.write_binary(folder / "model")
    model.export_PLY(folder / "map.ply")
    bank = folder / "landmarks.npz"
    np.savez(bank, xyz=xyz, descriptors=descriptors)
    registered = Counter()
    for image_id in model.reg_image_ids():
        image = model.image(image_id)
        name = image.name.replace("\\", "/")
        registered[name[:4]] += 1
        target = folder / "images" / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(Path("images") / name, target)
    for source in sources:
        total = sum(frame.source == source for frame in frames)
        if registered[source] < total * 0.75:
            raise ValueError(
                f"影片 {int(source[1:])} 僅 {registered[source]}/{total} 張畫面可放入地圖。請分段、補拍轉彎處或確認相機設定。"
            )
    error = model.compute_mean_reprojection_error()
    if not 0 <= error <= 2.5:
        raise ValueError(
            f"重建誤差過大（{error:.2f} 像素）。請核對相機參數與去畸變方式。"
        )
    return dict(
        id=folder.name,
        sources=sources,
        registered=dict(registered),
        points=len(xyz),
        reprojection_px=error,
        links=links,
        cameras={
            str(i): dict(width=c.width, height=c.height, params=c.params.tolist())
            for i, c in model.cameras.items()
        },
    )


def pack(root, report, archive):
    files = {
        p.relative_to(root).as_posix(): sha256_file(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }
    write_json(root / "manifest.json", dict(schema=FORMAT, report=report, files=files))
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=2) as bundle:
        for name in [*files, "manifest.json"]:
            bundle.write(root / name, name)
    with ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("地圖壓縮檔寫入失敗，請確認磁碟空間和連線。")


def build(videos, profiles, output, progress):
    started = time.monotonic()
    plan = budget()
    progress(
        0,
        f"可用記憶體 {plan.available_gib:.1f} GB  ·  使用 {plan.workers} 個工作執行緒",
    )
    frames, probes, interval = geometry.prepare(videos, profiles, plan, progress)
    groups, fixed, stats = geometry.match(frames, profiles, plan, progress)
    root = Path("package")
    areas = []
    checks = []
    for number, sources in enumerate(groups, 1):
        progress(
            65 + 30 * (number - 1) / len(groups),
            f"重建區域 {number}/{len(groups)}  ·  計算相機位置與立體地標",
        )
        try:
            model = geometry.reconstruct(sources, fixed, plan, f"models_{number}")
        except RuntimeError as exc:
            if explain(exc) != UNCLASSIFIED:
                raise
            raise ValueError(
                f"區域 {number} 相機位置計算失敗。已有 {stats['verified_pairs']} 組畫面通過比對。請核對相機設定、確認拍攝時有移動，並查看 error.log。"
            ) from exc
        info = write_area(model, sources, number, frames, root)
        del model
        areas.append(info)
        progress(
            65 + 30 * (number - 0.25) / len(groups),
            f"使用未參與建圖的畫面測試區域 {number} 定位",
        )
        locator = Locator(root / info["id"] / "landmarks.npz")
        for source, index, seconds, path in probes:
            if f"v{source + 1:03}" not in sources:
                continue
            image = cv2.imread(path)
            position = locator.locate(
                geometry.describe(image),
                image.shape[1],
                image.shape[0],
                profiles[source],
            )
            checks.append(
                dict(
                    video=source + 1,
                    frame=index,
                    seconds=seconds,
                    area=number,
                    pose=position,
                )
            )
        del locator
    lines = []
    for i, video in enumerate(videos, 1):
        samples = [row for row in checks if row["video"] == i]
        passed = sum(row["pose"] is not None for row in samples)
        if not samples or passed < len(samples) * 0.5:
            raise ValueError(
                f"「{video.name}」只有 {passed}/{len(samples)} 張保留畫面定位成功。請確認鏡頭與焦距設定，並補拍穩定、重疊的畫面。"
            )
        lines.append(
            f"區域 {samples[0]['area']}　{video.name}　定位通過 {passed}/{len(samples)} 張"
        )
    progress(96, "整理地圖、核對檔案並壓縮")
    report = dict(
        videos=[v.name for v in videos],
        profiles=[asdict(p) for p in profiles],
        plan=asdict(plan),
        interval_s=interval,
        frames=len(frames),
        areas=areas,
        checks=checks,
        **stats,
    )
    pack(root, report, Path("map.zip"))
    for info in areas:
        shutil.copyfile(root / info["id"] / "map.ply", output / (info["id"] + ".ply"))
    note = (
        "各區域沒有足夠的共用地標，座標不能互換。若需合併，請補拍沿途相互重疊的畫面。"
        if len(areas) > 1
        else "影片已重建至同一個座標系。"
    )
    title = f"{len(areas)} 個區域  ·  {sum(a['points'] for a in areas):,} 個定位地標  ·  {len(checks)} 張驗證畫面"
    summary = "\n".join(
        [title, note, *lines, "將 map.zip 帶到定位電腦，開啟「匯入建圖包」即可。"]
    )
    report.update(summary=summary, elapsed_s=round(time.monotonic() - started, 1))
    write_json(output / "report.json", report)
    (output / "建圖摘要.txt").write_text(summary + "\n", encoding="utf-8-sig")
    Path("map.zip").replace(output / "map.zip")
    return summary


def run_job(videos, profiles, output, work, progress):
    """Isolate native libraries in an empty work directory owned by the parent."""
    videos = [Path(v).resolve(strict=True) for v in videos]
    output = Path(output).resolve()
    if not videos or len(videos) != len(set(videos)) or len(profiles) != len(videos):
        raise ValueError("請至少選一支影片，每支影片只加入一次並指定相機。")
    if shutil.disk_usage(work).free < 2**30:
        raise OSError(errno.ENOSPC, "disk space")
    with chdir(work):
        return build(videos, profiles, output, progress)


def worker(videos, profiles, output, work, send):
    stage = "檢查影片與系統資源"

    def progress(percent, text):
        nonlocal stage
        stage = text
        send(("progress", int(percent), text))

    try:
        result = run_job(videos, profiles, output, work, progress)
    except Exception as exc:
        # A full or disconnected disk can prevent logging too.
        with suppress(OSError):
            (output / "error.log").write_text(
                stage + "\n" + traceback.format_exc(), encoding="utf-8"
            )
        send(("error", 0, f"{stage}\n{explain(exc)}"))
        return False
    send(("done", 100, result))
    return True
