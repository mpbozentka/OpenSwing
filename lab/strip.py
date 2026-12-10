"""Make a labelled strip of frames for checking P positions by eye.
Usage: uv run python lab/strip.py <video> <out.jpg> <start> <end> <step> [x0 y0 x1 y1] [cols]"""
import sys, cv2, numpy as np
v, out, a, b, st = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
box = [int(x) for x in sys.argv[6:10]] if len(sys.argv) >= 10 else None
cols = int(sys.argv[10]) if len(sys.argv) > 10 else 8
cap = cv2.VideoCapture(v); tiles = []
for i in range(a, b + 1, st):
    cap.set(cv2.CAP_PROP_POS_FRAMES, i); ok, f = cap.read()
    if not ok: break
    if box: f = f[box[1]:box[3], box[0]:box[2]]
    s = 300 / f.shape[1]; f = cv2.resize(f, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.putText(f, str(i), (6, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4); cv2.putText(f, str(i), (6, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
    tiles.append(f)
while len(tiles) % cols: tiles.append(np.zeros_like(tiles[0]))
rows = [np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]
cv2.imwrite(out, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 82])
