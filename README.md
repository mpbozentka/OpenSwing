# OpenSwing

Free golf swing tracking from ordinary video, no sensors or capture rig. It finds 26 body points per frame with RTMPose, measures the swing at P1 to P10, builds a 3D avatar from face-on and down-the-line video, and compares swings in a browser viewer.

Rory McIlroy's driver and iron swings come included as tracked data (skeleton, measurements, 3D avatar), so there's something to look at right away. His video isn't included, because the footage belongs to its owners. See "Add Rory's video" below if you want it under the skeleton.

## Get started (Mac)

1. Install [Homebrew](https://brew.sh) if you don't have it, then install the two tools OpenSwing needs:
   `brew install uv ffmpeg`
2. Download OpenSwing and start it:
   ```
   git clone https://github.com/mpbozentka/openswing.git
   cd openswing
   uv run python serve.py
   ```
   You can also double-click `Open OpenSwing.command` in Finder, or run `uv run openswing`. The first start takes a minute while uv sets up Python and the packages.
3. Open http://127.0.0.1:8765/ in your browser. Rory's driver swing opens first.

Linux should work the same way. Windows isn't tested.

## Working with swings

- **Add a swing (one or two videos):** Click **Swings** at the top, then **+ Add**. Upload a face-on video, a down-the-line video, or both. One video is enough to track and view from that side; both views unlock the full 3D avatar and every measurement. Multiple uploads queue up automatically and run one at a time on your computer (a few minutes per video). The tracking model downloads by itself the first time.
- **Adjust P1–P10 markers:** Automatic markers are rough starting points. Step to the right frame in the viewer and press `Shift + 1` through `Shift + 0` (for P1–P10), or use the **Set P** menu. OpenSwing saves the new frame, re-runs measurements, and updates the 3D avatar. Built-in Rory samples ship without raw tracking data, so adjust P positions on swings you add yourself.
- **Compare any two swings:** Switch to the **Compare** tab to line up the current swing side-by-side or overlaid against any other swing in your library (student vs. model, before vs. after, or two positions of the same swing).
- **Edit or archive swings:** Open **Swings** to edit a swing's golfer name, swing name, student/model group, club, height, or handedness (changing height or handedness automatically updates measurements and the 3D avatar). Removing a swing moves its files safely into `_archive/` rather than deleting them permanently. Built-in Rory samples stay protected.

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| `Space` | Play or pause |
| `←` / `→` | Step 1 frame backward or forward |
| `Shift + ←` / `→` | Step 10 frames backward or forward |
| `1`–`9`, `0` | Jump to P1–P9 or P10 |
| `Shift + 1`–`9`, `0` | Set P1–P9 or P10 to the current frame |
| `V` | Toggle video background |
| `A` | Toggle 3D avatar |
| `R` | Toggle ghost reference (in 3D avatar mode) |
| `M` | Mirror view |
| `Z` | Zoom to golfer / reset zoom |
| `+` / `-` | Zoom in / zoom out |

## Add Rory's video (optional)

Rory's driver swing is TaylorMade's slow-motion clip on YouTube (video id `P3YksJdejog`), with face-on on the left half and down-the-line on the right. Save the left half as `clips/rory-sim/face-on.mp4` and the right half as `clips/rory-sim/down-the-line.mp4`, and the viewer will show it under the skeleton.

## Folders

- `lab/` - tracking, club finding, camera steadying, measuring, 3D merge and scoring.
- `viewer/` - the browser viewer (plain JavaScript, no build step).
- `markers/` - P1 to P10 frames for each swing.
- `answer_key/` - published GEARS numbers. Measuring code never reads this folder; only `lab/score.py` does.
- `clips/`, `out/` - videos and tracking results. Only Rory's results are in git; yours stay local.
- `_archive/` - archived swings removed from the library (ignored by git).

The server only answers requests from this computer and has no password. Don't expose it to a network.

## License

MIT for the code. Video footage and the published reference numbers belong to their owners.
