"""从巡检视频帧自动生成「散生小杂草区域」候选框（红瓦屋面内的小绿色连通域聚类）。

背景：屋顶巡检视频里散生在瓦面上的小杂草丛在 4K 原图上只有 9–12 px，缩到服务端 640 输入后
只剩 1–2 px，模型无法检出。做法是抽帧后按「红瓦屋面掩膜 → 屋面内绿/橄榄小连通域 → 网格聚类
→ 区域框」生成与既有标注同粒度的「杂草」区域框，人工抽查后用于重训。

用法示例：
  python label_scattered_weeds.py --video inspection.mp4 --start 820 --end 1360 --step 10 --out frames --vis
  python label_scattered_weeds.py --video inspection.mp4 --frames 850 950 1050 --out frames --write-yolo
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

REF_WIDTH = 3840  # 默认参数按 3840×2160 的 4K 帧给出，其他分辨率按宽度等比缩放


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Propose scattered-weed region boxes on red-tile roof frames.")
    p.add_argument("--video", type=Path, required=True)
    p.add_argument("--frames", nargs="+", type=int, default=None, help="指定帧号列表")
    p.add_argument("--start", type=int, default=None)
    p.add_argument("--end", type=int, default=None)
    p.add_argument("--step", type=int, default=10)
    p.add_argument("--out", type=Path, required=True, help="输出目录（frame_XXXXXX.jpg/.json/.txt）")
    p.add_argument("--vis", action="store_true", help="同时输出 1280×720 叠加预览图到 <out>/vis/")
    p.add_argument("--write-yolo", action="store_true", help="同时写 YOLO 标签 txt（类别号 --class-id）")
    p.add_argument("--class-id", type=int, default=2, help="杂草类别号（默认 2）")
    p.add_argument("--cell", type=int, default=256, help="聚类网格边长（4K 像素）")
    p.add_argument("--min-comps", type=int, default=3, help="单格内最少小绿色连通域数")
    p.add_argument("--min-area", type=int, default=50, help="或单格内绿色总面积阈值（4K 像素）")
    p.add_argument("--pad", type=int, default=100, help="框外扩（4K 像素）")
    p.add_argument("--min-box", type=int, default=420, help="框最小边长（4K 像素）")
    return p.parse_args()


def roof_mask(img: np.ndarray) -> np.ndarray:
    """红/橙瓦屋面掩膜：HSV 红色两段 + 闭运算 + 保留大面积连通域 + 内缩避开屋檐。"""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    red = cv2.bitwise_or(cv2.inRange(hsv, (0, 55, 70), (18, 255, 255)),
                         cv2.inRange(hsv, (168, 55, 70), (180, 255, 255)))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
    roof = cv2.morphologyEx(cv2.morphologyEx(red, cv2.MORPH_CLOSE, k), cv2.MORPH_OPEN, k)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(roof, 8)
    out = np.zeros(roof.shape, np.uint8)
    for i in range(1, n):
        if stats[i, 4] >= 0.06 * img.shape[0] * img.shape[1]:
            out[lab == i] = 255
    return cv2.erode(out, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)))


def green_small(img: np.ndarray, rmask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    green = cv2.bitwise_and(cv2.inRange(hsv, (30, 55, 30), (95, 255, 200)), rmask)
    n, _lab, stats, _ = cv2.connectedComponentsWithStats(green, 8)
    comps = []
    for i in range(1, n):
        a = int(stats[i, 4])
        if 15 <= a <= 3000:
            comps.append((int(stats[i, 0]), int(stats[i, 1]), int(stats[i, 2]), int(stats[i, 3]), a))
    return comps


def cluster_boxes(comps, shape, cell, min_comps, min_area, pad, min_box):
    H, W = shape[:2]
    nx, ny = (W + cell - 1) // cell, (H + cell - 1) // cell
    cnt = np.zeros((ny, nx), np.int32)
    area = np.zeros((ny, nx), np.int32)
    for x, y, w, h, a in comps:
        gx, gy = min(nx - 1, (x + w // 2) // cell), min(ny - 1, (y + h // 2) // cell)
        cnt[gy, gx] += 1
        area[gy, gx] += a
    active = (cnt >= min_comps) | (area >= min_area)
    seen = np.zeros_like(active, bool)
    boxes = []
    for gy in range(ny):
        for gx in range(nx):
            if not active[gy, gx] or seen[gy, gx]:
                continue
            stack, cells = [(gy, gx)], []
            seen[gy, gx] = True
            while stack:
                cy, cx = stack.pop()
                cells.append((cy, cx))
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        y2, x2 = cy + dy, cx + dx
                        if 0 <= y2 < ny and 0 <= x2 < nx and active[y2, x2] and not seen[y2, x2]:
                            seen[y2, x2] = True
                            stack.append((y2, x2))
            ys, xs = [c[0] for c in cells], [c[1] for c in cells]
            x1, y1 = min(xs) * cell - pad, min(ys) * cell - pad
            x2, y2 = (max(xs) + 1) * cell + pad, (max(ys) + 1) * cell + pad
            if x2 - x1 < min_box:
                cx0 = (x1 + x2) // 2
                x1, x2 = cx0 - min_box // 2, cx0 + min_box // 2
            if y2 - y1 < min_box:
                cy0 = (y1 + y2) // 2
                y1, y2 = cy0 - min_box // 2, cy0 + min_box // 2
            x1, y1, x2, y2 = max(0, x1), max(0, y1), min(W, x2), min(H, y2)
            ncomp = int(sum(cnt[y, x] for y, x in cells))
            boxes.append([int(x1), int(y1), int(x2), int(y2), ncomp])
    boxes.sort(key=lambda b: -b[4])
    return boxes


def main() -> None:
    args = parse_args()
    if args.frames:
        frame_ids = list(args.frames)
    elif args.start is not None and args.end is not None:
        frame_ids = list(range(args.start, args.end + 1, args.step))
    else:
        raise SystemExit("需要 --frames 或 --start/--end")
    args.out.mkdir(parents=True, exist_ok=True)
    vis_dir = args.out / "vis"
    if args.vis:
        vis_dir.mkdir(exist_ok=True)

    cap = cv2.VideoCapture(str(args.video))
    if not cap.isOpened():
        raise SystemExit(f"无法打开视频: {args.video}")
    for fi in frame_ids:
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, frame = cap.read()
        if not ok:
            print("FAIL read", fi)
            continue
        H, W = frame.shape[:2]
        s = W / REF_WIDTH
        rmask = roof_mask(frame)
        comps = green_small(frame, rmask)
        boxes = cluster_boxes(comps, frame.shape, int(args.cell * s), args.min_comps,
                              max(1, int(args.min_area * s * s)), int(args.pad * s), int(args.min_box * s))
        stem = f"frame_{fi:06d}"
        cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tofile(str(args.out / (stem + ".jpg")))
        (args.out / (stem + ".json")).write_text(
            json.dumps({"frame": fi, "width": W, "height": H, "comps": len(comps), "boxes": boxes},
                       ensure_ascii=False, indent=1), encoding="utf-8")
        if args.write_yolo:
            lines = [f"{args.class_id} {(x1 + x2) / 2 / W:.6f} {(y1 + y2) / 2 / H:.6f} "
                     f"{(x2 - x1) / W:.6f} {(y2 - y1) / H:.6f}" for x1, y1, x2, y2, _ in boxes]
            (args.out / (stem + ".txt")).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        print(stem, "comps", len(comps), "boxes", len(boxes), flush=True)
        if args.vis:
            vis = frame.copy()
            for i, (x1, y1, x2, y2, n) in enumerate(boxes):
                cv2.rectangle(vis, (x1, y1), (x2, y2), (60, 220, 60), 8)
                cv2.putText(vis, f"#{i} n={n}", (x1 + 6, max(60, y1 - 14)),
                            cv2.FONT_HERSHEY_SIMPLEX, 2.2, (60, 220, 60), 5)
            small = cv2.resize(vis, (1280, 720))
            cv2.rectangle(small, (0, 0), (300, 34), (0, 0, 0), -1)
            cv2.putText(small, f"{stem} boxes={len(boxes)}", (6, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
            cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(str(vis_dir / (stem + ".jpg")))


if __name__ == "__main__":
    main()
