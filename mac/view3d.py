#!/usr/bin/env python3
"""On-demand live 3D view (Open3D) of the Meccanoid camera, Brain v2.1 (Mac, 2026-10-31).
Run:  cd ~/meccanoid-brain-v2 && .venv-depth/bin/python view3d.py        (close the window to stop; frees RAM)
      .venv-depth/bin/python view3d.py --width 1400 --height 900
      VIEW3D_WIDTH=1400 VIEW3D_HEIGHT=900 .venv-depth/bin/python view3d.py
      .venv-depth/bin/python view3d.py --headless out.ply                (one frame -> point cloud file, test)
Sizes are window points, not the 3456×2234 physical pixel buffer. This panel is 2x,
so the logical screen is 1728×1117. The default 1600×1000 fits that. Larger requests
are capped to stay on screen. A live snapshot of what the camera sees, relative depth only (not a map, not metric)."""
import os, sys

# Points, not physical pixels. 3456×2234 at 2x is 1728×1117. Margins leave 1600×1000 unchanged.
LOGICAL_W, LOGICAL_H = 1728, 1117
MARGIN_W, MARGIN_H = 128, 117
DEFAULT_W, DEFAULT_H = 1600, 1000

def window_size(argv=None, env=None):
    """Return (width, height) in points. CLI overrides env overrides the default. Capped to the logical panel."""
    argv = list(sys.argv if argv is None else argv)
    env = os.environ if env is None else env
    w = int(env.get("VIEW3D_WIDTH", DEFAULT_W))
    h = int(env.get("VIEW3D_HEIGHT", DEFAULT_H))
    i = 1
    while i < len(argv):
        if argv[i] == "--width" and i + 1 < len(argv):
            w = int(argv[i + 1]); i += 2
        elif argv[i] == "--height" and i + 1 < len(argv):
            h = int(argv[i + 1]); i += 2
        else:
            i += 1
    w = max(640, min(int(w), LOGICAL_W - MARGIN_W))
    h = max(480, min(int(h), LOGICAL_H - MARGIN_H))
    return w, h

def frame(cap, snap_frame):
    if cap is not None:
        ok, f = cap.read()
        if ok: cap.grab(); return f
    return snap_frame()

def main():
    import time, numpy as np, open3d as o3d, depth_core as dc
    model = dc.Depth(); cap = dc.open_stream()
    if len(sys.argv) > 2 and sys.argv[1] == "--headless":
        f = frame(cap, dc.snap_frame); t = time.time(); inv = model(f); p, c = dc.to_points(f, inv)
        pc = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(p)); pc.colors = o3d.utility.Vector3dVector(c)
        o3d.io.write_point_cloud(sys.argv[2], pc)
        print("points", len(pc.points), "depth_ms", round((time.time() - t) * 1000), "zones", dc.zones(inv), "file", sys.argv[2]); return
    width, height = window_size()
    print("window %d×%d points" % (width, height), flush=True)
    vis = o3d.visualization.Visualizer(); vis.create_window("Meccanoid 3D (relative depth)", width, height)
    pc = o3d.geometry.PointCloud(); first = True; n = 0; t0 = time.time()
    while True:
        f = frame(cap, dc.snap_frame); p, c = dc.to_points(f, model(f))
        pc.points = o3d.utility.Vector3dVector(p); pc.colors = o3d.utility.Vector3dVector(c)
        if first: vis.add_geometry(pc); first = False
        else: vis.update_geometry(pc)
        if not vis.poll_events(): break
        vis.update_renderer(); n += 1
        if n % 20 == 0: print("%.1f Hz" % (n / (time.time() - t0)), flush=True)
    vis.destroy_window()

if __name__ == "__main__": main()
