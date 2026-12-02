"""Desktop preflight. Runs independently of the GTK application and its engine environments."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def diagnose() -> tuple[str, bool]:
    rows = []
    passed = True

    def check(label, ok, detail):
        nonlocal passed
        passed = passed and bool(ok)
        rows.append(f"[{'正常' if ok else '需處理'}] {label}　{detail}")

    host = os.environ.get("WSL_DISTRO_NAME")
    rows.append(f"執行環境　{('Windows / WSL2 · ' + host) if host else platform.system()} · {platform.release()}")
    rows.append(f"程式位置　{ROOT}")
    check("Python", sys.version_info >= (3, 10), f"{platform.python_version()} · {sys.executable}（需要 3.10 以上）")
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        display, _ = Gtk.init_check(None)
        check("桌面顯示", display, "GTK 3 可開啟視窗" if display else "請從圖形桌面開啟；Windows 請確認 WSLg 已啟用。")
    except (ImportError, ValueError, OSError) as error:
        check("桌面元件", False, f"{error}；Ubuntu 請安裝 python3-gi gir1.2-gtk-3.0。")
    try:
        import numpy
        check("點雲顯示元件", True, f"NumPy {numpy.__version__}")
    except (ImportError, OSError) as error:
        check("點雲顯示元件", False, f"{error}；Ubuntu 請安裝 python3-numpy。")

    state = ROOT / "acam_gui"
    try:
        state.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=state):
            free = shutil.disk_usage(state).free / 2**30
        check("任務紀錄", True, f"可寫入，所在磁碟剩餘 {free:.1f} GiB")
    except OSError as error:
        check("任務紀錄", False, f"請確認程式資料夾的寫入權限及磁碟空間。{error}")
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    check("影片工具", not missing, f"找不到 {', '.join(missing)}；Ubuntu 請安裝 ffmpeg。" if missing else "可讀取影片")
    try:
        gpu = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=5)
        ok = gpu.returncode == 0 and bool(gpu.stdout.strip())
        check("顯示卡驅動", ok, gpu.stdout.strip() if ok else "請確認 NVIDIA 驅動已安裝且可用。")
    except (OSError, subprocess.TimeoutExpired) as error:
        check("顯示卡驅動", False, f"無法讀取 NVIDIA 資訊，請檢查主機顯示卡驅動。{error}")
    try:
        sys.path.insert(0, str(ROOT))
        from acam.config import load_paths
        from jobs import toolkit

        missing = [str(path) for path in load_paths().required_files().values() if not path.exists()]
        moge_missing = [str(toolkit() / item) for item in ("envs/gluemap/bin/python", "envs/moge/bin/python",
                        "envs/mvs/bin/python", "weights") if not (toolkit() / item).exists()]
        found = [name for name, absent in (("原始版", missing), ("MoGe-3", moge_missing)) if not absent]
        check("建圖工具安裝位置", found, "、".join(found) if found else "請依工程人員安裝說明安裝一種引擎。")
        for name, absent in (("原始版", missing), ("MoGe-3", moge_missing)):
            if absent:
                rows.append(f"    {name} 缺少　" + "、".join(absent))
    except Exception as error:
        check("建圖工具安裝位置", False, f"無法讀取引擎設定。{error}")
    rows.append(f"啟動日誌　{state / 'gui.log'}")
    rows.append(f"安裝說明　{ROOT / 'docs/工程人員安裝說明.md'}")
    title = "基本環境檢查通過" if passed else "有項目需要處理，請將本報告交給安裝人員。"
    return "\n".join([title, "", *rows]), passed


if __name__ == "__main__":
    report, passed = diagnose()
    print(report)
    sys.exit(0 if passed else 1)
