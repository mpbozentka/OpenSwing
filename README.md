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
   The first start takes a minute while uv sets up Python and the packages.
3. Open http://127.0.0.1:8765/ in your browser. Rory's driver swing opens first.

To add your own swing, click **Swings** at the top, then **+ Add**. Give it a face-on video, a down-the-line video, or both. Tracking runs on your computer and takes a few minutes per video. The tracking model downloads by itself the first time. Your videos and results stay in `clips/` and `out/` and are never committed.

Linux should work the same way. Windows isn't tested.

## Add Rory's video (optional)

Rory's driver swing is TaylorMade's slow-motion clip on YouTube (video id `P3YksJdejog`), with face-on on the left half and down-the-line on the right. Save the left half as `clips/rory-sim/face-on.mp4` and the right half as `clips/rory-sim/down-the-line.mp4`, and the viewer will show it under the skeleton.

## Folders

- `lab/` - tracking, club finding, camera steadying, measuring, 3D merge and scoring.
- `viewer/` - the browser viewer (plain JavaScript, no build step).
- `markers/` - P1 to P10 frames for each swing.
- `answer_key/` - published GEARS numbers. Measuring code never reads this folder; only `lab/score.py` does.
- `clips/`, `out/` - videos and tracking results. Only Rory's results are in git; yours stay local.

The server only answers requests from this computer and has no password. Don't expose it to a network.

## License

MIT for the code. Video footage and the published reference numbers belong to their owners.
