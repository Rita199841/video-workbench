# Shot Tagging Quality Guidelines

## 1. Local vs. Model Boundary
- Local FFmpeg (`scene_detect.py`) owns exact frame/millisecond cut boundaries and pure-black filtering.
- The `vision_analyst` model owns semantic classification, motion/audio interpretation, and visual usability screening.
- Downstream slicing (`slicer.py`) always reads from the original 1080p–4K master file, never the 720p proxy.

## 2. Usability Rejection Criteria
Set `usable: false` and fill `reject_reason` when a shot exhibits:
- `motion_blur`: sustained camera shake or whip-pan with no clear subject frame.
- `out_of_focus`: primary subject remains soft/blurred for most of the shot.
- `obstructed_or_blank`: lens covered, floor/ceiling accidental shoot, or blank screen.
- `framing_cut_off`: key subject cropped awkwardly off-frame.

## 3. Confidence & Human Review Calibration
- `0.85–1.00`: unmistakable visual/audio match to one category; ready for automated selection.
- `0.65–0.84`: solid match; usable with optional spot-check.
- `< 0.65` or `UNKNOWN`: automatically sets `needs_human_review: true` so operators confirm before Track A preflight.
