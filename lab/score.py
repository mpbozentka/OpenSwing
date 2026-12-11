"""Step 3 scoring: compare the Lab's numbers with the published answer key. The ONLY file allowed to read answer_key/.
Usage: uv run python lab/score.py rory-sim answer_key/rory-gears-2019.json "run label"
       uv run python lab/score.py rory-sim answer_key/rory-gears-2019.json --no-history
"""
import argparse, json, datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent


def run(clip, key_file, label="--no-history", no_history=False):
    key = json.loads((ROOT / key_file).read_text()); K = key["values"]
    R = {v: json.loads((ROOT / "out" / clip / v / "result.json").read_text()) for v in ["face-on", "down-the-line"]}

    def at(view, mid, p):
        m = next(m for m in R[view]["measurements"] if m["id"] == mid); return m["at"][p], m["trust"]

    def frame(view, p):
        return next(x["frame"] for x in R[view]["positions"] if x["p"] == p)

    # both views together: only possible because this clip shows the same swing from both cameras
    both = {}
    for seg in ["chest", "pelvis"]:
        fo = np.load(ROOT / "out" / clip / "face-on" / "widths.npz")[seg]; dl = np.load(ROOT / "out" / clip / "down-the-line" / "widths.npz")[seg]
        for p in ["P4", "P7"]:
            c, s_ = fo[frame("face-on", p)], dl[frame("down-the-line", p)]
            both[(seg, p)] = float(-np.degrees(np.arctan2(s_, c)))

    rows = []

    def row(name, p, clip_lbl, trust, gears, lab, allowed=5, unit="°", minimum=False, note=""):
        if lab is None:
            rows.append({"measurement": name, "at": p, "clip": clip_lbl, "trust": trust, "gears": gears, "lab": None, "gap": None,
                         "allowed": allowed, "unit": unit, "result": "Not measured", "note": note}); return
        gap = lab - gears
        ok = (lab >= gears) if minimum else abs(gap) <= allowed
        rows.append({"measurement": name, "at": p, "clip": clip_lbl, "trust": trust, "gears": gears, "lab": round(lab, 1), "gap": round(gap, 1),
                     "allowed": allowed, "unit": unit, "minimum": minimum, "result": "Within" if ok else "Outside", "note": note})

    for view, lbl in [("face-on", "Face on"), ("down-the-line", "DTL")]:
        pt, tr = at(view, "pelvis_turn", "P4"); ct, _ = at(view, "chest_turn", "P4"); c7, _ = at(view, "chest_turn", "P7"); p7, _ = at(view, "pelvis_turn", "P7")
        row("Pelvis turn back", "P4", lbl, tr, K["hip_turn_top_deg"], abs(pt))
        row("Chest turn back", "P4", lbl, tr, K["shoulder_turn_top_deg"], abs(ct))
        row("X-factor", "P4", lbl, tr, K["x_factor_top_deg"], abs(ct - pt))
        row("Chest open", "P7", lbl, tr, K["shoulders_open_impact_deg"], c7)
        row("Pelvis unwind, top to impact", "P4–P7", lbl, tr, K["hip_unwind_top_to_impact_deg_min"], p7 - pt, minimum=True, note="published as more than 100")
    row("Pelvis turn back", "P4", "Both views", "Fair", K["hip_turn_top_deg"], abs(both[("pelvis", "P4")]))
    row("Chest turn back", "P4", "Both views", "Fair", K["shoulder_turn_top_deg"], abs(both[("chest", "P4")]))
    row("X-factor", "P4", "Both views", "Fair", K["x_factor_top_deg"], abs(both[("chest", "P4")] - both[("pelvis", "P4")]))
    row("Chest open", "P7", "Both views", "Fair", K["shoulders_open_impact_deg"], both[("chest", "P7")])
    row("Pelvis unwind, top to impact", "P4–P7", "Both views", "Fair", K["hip_unwind_top_to_impact_deg_min"], both[("pelvis", "P7")] - both[("pelvis", "P4")], minimum=True, note="published as more than 100")
    sb1, tr = at("face-on", "side_bend", "P1"); sb7, _ = at("face-on", "side_bend", "P7")
    row("Upper-body tilt", "P1", "Face on", tr, K["upper_body_tilt_address_deg"], sb1, note="assumes the published tilt is side tilt away from the target")
    row("Upper-body tilt", "P7", "Face on", tr, K["upper_body_tilt_impact_deg"], sb7, note="assumes the published tilt is side tilt away from the target")
    row("Upper-body tilt change", "P1–P7", "Face on", tr, K["upper_body_tilt_impact_deg"] - K["upper_body_tilt_address_deg"], sb7 - sb1)
    row("Club speed", "P7", "—", "—", K["club_speed_mph"], None, unit=" mph", note="slow-motion clip and no club tracking yet")

    scored = [r for r in rows if r["result"] != "Not measured"]
    card = {"clip": clip, "source": key["source"], "caveat": key["caveat"], "within": sum(r["result"] == "Within" for r in scored), "of": len(scored), "rows": rows}
    out = ROOT / "out" / clip / "scorecard.json"
    hist_f = ROOT / "scorecards" / f"{clip}-history.json"; hist_f.parent.mkdir(exist_ok=True)
    hist = json.loads(hist_f.read_text()) if hist_f.exists() else []
    skip_append = no_history or label == "--no-history"
    if skip_append:
        if hist:
            hist[-1].update({"within": card["within"], "of": card["of"]})   # same method, markers moved: update the latest run
    else:
        hist.append({"date": datetime.date.today().isoformat(), "label": label, "within": card["within"], "of": card["of"]})
    hist_f.write_text(json.dumps(hist, indent=1)); card["history"] = hist
    out.write_text(json.dumps(card, indent=1))
    print(card["within"], "of", card["of"])
    for r in rows: print("%-30s %-6s %-10s %-5s gears %6s lab %6s gap %6s  %s" % (r["measurement"], r["at"], r["clip"], r["trust"], r["gears"], r["lab"], r["gap"], r["result"]))
    return card


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare Lab measurements with a published answer key.")
    ap.add_argument("clip")
    ap.add_argument("key_file")
    ap.add_argument("label", nargs="?", default=None)
    ap.add_argument("--no-history", action="store_true", help="update the latest history entry instead of appending a new run")
    a = ap.parse_args(argv)
    no_history = a.no_history or a.label == "--no-history"
    if not no_history and not a.label:
        ap.error("provide a run label or --no-history")
    return run(a.clip, a.key_file, a.label or "--no-history", no_history=no_history)


if __name__ == "__main__":
    main()
