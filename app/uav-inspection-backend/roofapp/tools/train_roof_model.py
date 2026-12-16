"""屋顶巡检 YOLO 检测模型训练脚本（CLI 化，替代旧的 train_roof_models.py 多模型批量写法）。

流程：train -> val -> 导出服务端可用的 ONNX（640 输入、opset 12、无内置 NMS）-> 可选安装到 roofapp 权重目录。

用法示例（在工作目录准备好 datasets/roof_v5/data.yaml 与 yolo11n.pt 后）：
  python train_roof_model.py --data datasets/roof_v5/data.yaml --model yolo11n.pt \
      --epochs 100 --imgsz 640 --batch 16 --workers 4 --name yolo11n_roof_v5
  # 训练完成后把 best.pt / best.onnx 安装到线上目录（旧文件先备份）：
  python train_roof_model.py --data ... --name yolo11n_roof_v5 --install-dir ../../../../02-data/uav-inspection-backend/roofapp --backup
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from ultralytics import YOLO


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Train and export the roof inspection YOLO detector.")
    parser.add_argument("--data", type=Path, required=True, help="data.yaml（YOLO 检测格式，nc=3: 脱皮/异物/杂草）")
    parser.add_argument("--model", default="yolo11n.pt", help="预训练权重名或路径")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--imgsz", type=int, default=640, help="服务端 runtime.py 固定 640 输入，不要改大")
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--device", default="0", help="GPU 编号；无 GPU 用 cpu")
    parser.add_argument("--project", type=Path, default=Path("runs/detect"))
    parser.add_argument("--name", default="yolo11n_roof")
    parser.add_argument("--no-export", action="store_true", help="跳过 ONNX 导出")
    parser.add_argument("--install-dir", type=Path, default=None, help="把 best.pt / best.onnx 安装到该目录（如 02-data/.../roofapp）")
    parser.add_argument("--backup", action="store_true", help="安装前把已有的 roof-best.pt / roof-best.onnx 备份为 *.bak")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not args.data.is_file():
        raise FileNotFoundError(f"data.yaml not found: {args.data}")

    model = YOLO(args.model)
    model.train(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        workers=args.workers,
        device=args.device,
        project=str(args.project),
        name=args.name,
        exist_ok=True,
        plots=True,
    )

    best = args.project / args.name / "weights" / "best.pt"
    if not best.is_file():
        raise FileNotFoundError(f"Training finished but best.pt was not found: {best}")
    print(f"best={best}", flush=True)

    trained = YOLO(str(best))
    metrics = trained.val(data=str(args.data), imgsz=args.imgsz, device=args.device,
                          project=str(args.project), name=f"{args.name}_val")
    print(f"mAP50={metrics.box.map50:.4f} mAP50-95={metrics.box.map:.4f}", flush=True)

    onnx_path = None
    if not args.no_export:
        # 服务端 roofapp/runtime.py 校验：task=detect、end2end 关闭、args.nms 为假、640 输入
        onnx_path = Path(trained.export(format="onnx", imgsz=args.imgsz, opset=12,
                                        simplify=True, dynamic=False, nms=False, end2end=False))
        print(f"onnx={onnx_path}", flush=True)

    if args.install_dir is not None:
        args.install_dir.mkdir(parents=True, exist_ok=True)
        for src, dst_name in ((best, "roof-best.pt"), (onnx_path, "roof-best.onnx")):
            if src is None or not Path(src).is_file():
                continue
            dst = args.install_dir / dst_name
            if args.backup and dst.is_file():
                shutil.copy2(dst, dst.with_name(f"{dst.stem}.bak{dst.suffix}"))
            shutil.copy2(src, dst)
            print(f"installed={dst}", flush=True)


if __name__ == "__main__":
    main()
