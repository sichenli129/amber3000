"""
Captures the contact panel, draws a green circle on each detected red dot, saves as PNG.
"""
import json, numpy as np, mss, cv2
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config.json"

with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    cfg = json.load(f)["nav_skills"]["dot_watcher"]

region = cfg["contact_panel_region"]
hsv_lo1 = np.array(cfg["red_hsv_lower"],  dtype=np.uint8)
hsv_hi1 = np.array(cfg["red_hsv_upper"],  dtype=np.uint8)
hsv_lo2 = np.array(cfg["red_hsv_lower2"], dtype=np.uint8)
hsv_hi2 = np.array(cfg["red_hsv_upper2"], dtype=np.uint8)
min_px  = int(cfg["min_dot_pixels"])

with mss.mss() as sct:
    shot = sct.grab(region)
    bgr  = np.array(shot)[:, :, :3]

hsv   = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
mask  = cv2.bitwise_or(cv2.inRange(hsv, hsv_lo1, hsv_hi1),
                       cv2.inRange(hsv, hsv_lo2, hsv_hi2))
mask  = cv2.dilate(mask, np.ones((3,3), np.uint8), iterations=1)
n, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)

vis = bgr.copy()
for i in range(1, n):
    area = int(stats[i, cv2.CC_STAT_AREA])
    if area < min_px:
        continue
    cx, cy = int(centroids[i][0]), int(centroids[i][1])
    cv2.circle(vis, (cx, cy), 12, (0, 255, 0), 2)          # green ring
    cv2.putText(vis, f"#{i} {area}px", (cx-20, cy-15),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0,255,0), 1)
    print(f"  Blob {i}: area={area}, center=({cx},{cy})")

out = Path(__file__).resolve().parent / "debug_dot_location.png"
cv2.imwrite(str(out), vis)
print(f"\nSaved: {out}")
