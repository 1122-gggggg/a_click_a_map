# End-to-end smoke test (2026-10-19, author's machine)

Existing engine environment (RTX 5090, 30.5 GiB RAM, torch 2.7.1+cu128, pycolmap 4.0.4);
`./run.sh doctor` all green. Not a from-scratch environment build.

Corpus: three 40 s clips cut from one 2688x1512 video (`P1240124`, 60-100 s, 90-130 s, 120-160 s;
10 s overlaps), run as

```
./run.sh videos/ --intrinsics configs/river_intrinsics_undistorted.json --out out --name smoke --query query_d.MP4
```

| step | result |
|---|---|
| preprocessing | 139 keyframes -> `num_track_per_img=1024` (2.2 M points, budget 15.4 M) |
| mapping | 1 attempt, rc 0, 14 min wall clock, cgroup peak 18.4 GiB (includes page cache) |
| report | 139/139 registered, 372,469 EDM points, 139 MegaLoc references, 3 videos connected |
| bundle | `smoke_bundle.tar.zst`, 1.13 GiB; `sha256sum -c`, `install.py --verify` (139 JPEG hashes) pass |
| localize, query 200-225 s (outside the mapped 60-160 s) | **0 / 599 poses, all NO_POSE** (the drone is off the map; the loop abstained, no false lock) |
| localize, query 65-85 s (inside the map) | 98.54% pose coverage (431 FAST_TRACK, 41 RELOC_SEED, 7 NO_POSE) |
| same query via the extracted bundle (`install.py` + `run_localize.py`, bundle's own code and MegaLoc) | 98.54% (433 / 39 / 7) |

What this does and does not show:

- It shows that every stage is wired: preprocess -> GlueMap -> EDM -> MegaLoc bank -> report -> bundle -> relocated
  localization. The in-map query re-uses mapped frames, so 98.5% is an integration check, **not** an accuracy or
  generalization number.
- The OOM retry path (`runner.run_map` lowering `num_track_per_img` and moving caches) is covered by unit tests of its
  parts (`transplant_caches`, `reduce_tracks`, `is_oom_exit`) but was **not** triggered in this smoke test.
- Run-to-run counts differ by a few frames (GPU nondeterminism).


## Second smoke test: bad videos and a small memory cap (2026-10-19)

Corpus of 9 files: three good 40 s clips (2688x1512) plus six deliberately bad ones made with ffmpeg
(`blur` sigma 15, `dark`, `static` single frame, `tiny` 320x180, `truncated` 2 MB, `mixed30` = 14 s good + 6 s blur),
run with `--max-keyframes 60` to force the memory-budget path on a machine that could hold far more.

| step | result |
|---|---|
| screening (49 s with 4 workers) | REJECT blur, dark, tiny, truncated; WARN mixed30 (29% poor), static (static camera); OK the 3 clips |
| budget | cap 60 keyframes -> sampling x0.50, 2 more videos dropped for memory (`clip_c`, `static`), 3 of 9 used |
| preprocessing | 56 keyframes (estimate 58) |
| mapping | 1 attempt, rc 0, 6 min; 56/56 registered, 149,235 points, the 3 videos connected |
| report | lists every excluded file with its reason; per-video screening verdict in the table |
| localize (query 65-85 s, inside the map) | 98.54% (427 FAST_TRACK, 45 RELOC_SEED, 7 NO_POSE) from only 56 keyframes |

Also verified separately: the 11 real Wulai videos all screen OK; the engine refuses symlinked sources, so the
staged corpus uses hard links (copies only if `--out` is on another filesystem). A first version used symlinks and
failed on that rule; fixed. Not verified: the post-preprocess re-extraction loop (`rescale_after_preprocess`,
`weak_sources` exclusion) end to end; both have unit tests only.

## Native desktop and DIRECT hand-off (2026-12-15)

On Ubuntu 24.04, three full-length 16:9 videos (1080p and 1512p, about 402 seconds in total)
were processed together with independent automatic calibration. The native builder used
eight CPU workers and up to 6,400 features per frame. No GPU or learned weights were
used for the build. Earlier trials with a 3,200-feature budget also completed, including
a run through the desktop button under Xvfb.

- 356/356 reference images registered in two independent areas (238 and 118 views).
  The first two overlapping flights shared 5,332 triangulated landmarks. The other flight
  lacked reliable cross-links and was kept separate. Reprojection errors averaged 0.47
  and 0.43 pixels. The ZIP contained 64,813 localization landmarks and took 265 seconds
  to generate including checks. It contains no input video files.
- Every eighth sample was excluded from matching and reconstruction. Native RootSIFT/PnP
  accepted 51/51 of these samples. After copying only the ZIP to a clean checkout of
  wulai-sfm-localization on the same host, the importer rebuilt both BoQ banks, measured
  gravity and validated both sites. The production LiveMapEDMProvider on RTX 5090
  accepted 49/51 independent single-frame attempts on those same withheld timestamps.
- Additionally, two other recordings were sampled every eight seconds starting at zero.
  Both areas were queried separately. The first video had 10/25 and 6/25 accepted poses,
  with disjoint timestamps. The second had 0/31 and 21/31. These are sample counts for
  separate searches, without continuous tracking. They do not measure absolute position
  error or establish uninterrupted coverage. No flight commands were involved.
