"""Double-click or run with explicit videos for an unattended build."""

import argparse
import multiprocessing
import sys
import tempfile
from pathlib import Path


def main():
    if sys.argv[1:] == ["--self-test"]:
        from quickmap.desktop import Desktop, tk
        from quickmap.settings import profile

        root = tk.Tk()
        root.withdraw()
        app = Desktop(root)
        app.add(["sample.mp4"])
        profile("anafi").camera(1280, 720)
        root.update()
        root.destroy()
        return 0
    if len(sys.argv) == 1:
        from quickmap.desktop import start

        start()
        return 0
    from quickmap.pipeline import worker, explain
    from quickmap.settings import profile

    cli = argparse.ArgumentParser()
    cli.add_argument("videos", nargs="+", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument(
        "--camera",
        action="append",
        help="auto, anafi, or PINHOLE JSON. Repeat in video order.",
    )
    args = cli.parse_args()
    try:
        profiles = [profile(value) for value in args.camera or ["auto"]]
        if len(profiles) == 1:
            profiles *= len(args.videos)
        args.out.mkdir(parents=True)
        with tempfile.TemporaryDirectory(dir=args.out) as work:
            ok = worker(
                args.videos,
                profiles,
                args.out.resolve(),
                work,
                lambda event: print(*event, flush=True),
            )
        return 0 if ok else 1
    except (OSError, ValueError) as exc:
        print(explain(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
