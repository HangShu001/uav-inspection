# roofapp/tools

屋顶巡检模型（`/roof`）的训练脚本与说明。

## 文件

| 文件 | 说明 |
|---|---|
| `train_roof_models.py` | 屋顶检测模型训练脚本。2026-12-15 随「屋顶巡检交付包」`文档/train_roof_models.py` 收编，原文照录，未改动。 |

来源：交付方源项目 `rg-ut/uav-inspection` 本地 `main` `2f9f848`（与本站同一仓库，PR #95 时期）。

## 脚本约定

脚本按「当前工作目录」解析相对路径，**仓库里不存在这些目录，需自备**：

| 项 | 路径 / 值 |
|---|---|
| 预训练权重 | `pretrained_models/{yolo11n,yolo11s,yolov8n,yolov8s}.pt` |
| 数据集 | `datasets/roof_inspection_dataset/data.yaml`（YOLO 检测格式） |
| 训练 | `epochs=100`、`imgsz=640`、`batch=16`、`workers=4` |
| 导出 | `model.export()`（ONNX）+ `model.export(format="engine")`（TensorRT，需 GPU 与 TensorRT） |
| 验证 | 按 `runs/detect/<model>_<dataset>_train/weights/best.pt` 回读后 `model.val()` |

脚本会顺序训 4 个模型（`yolo11n` / `yolo11s` / `yolov8n` / `yolov8s`）再逐个验证。

## 依赖

```bash
pip install ultralytics   # 会带 opencv-python；torch / torchvision 需另装（CUDA 版）
```

## 注意

- **数据集与 `data.yaml` 未随交付包提供**。类别名与顺序以 `data.yaml` 为准。
- 服务端运行时对屋顶模型的默认类别是 `roofapp/runtime.py` 的
  `LABELS = ('杂草堆积', '屋面脱皮', '积水区域')`；若 `data.yaml` 的类别顺序与此不同，需同步调整，否则检测框标签会错位。
- 导出的 ONNX 供 `roofapp/runtime.py` 的 ONNX 分支（`cv2.dnn`，不依赖 torch）使用时，
  必须为 **640 输入、关闭内置 NMS 与端到端输出** 的 YOLO 检测模型，见 `runtime.py` 第 41–44 行的校验。
- 训练完的权重安装位置是 `02-data/uav-inspection-backend/roofapp/roof-best.pt`（或 `.onnx`），
  也可通过素材上传中心 `roof-model` 分类上传（子目录留空，系统自动改名）。
- 同目录对照：`wallapp/tools/train_wall_model.py` 是 CLI 化写法（`argparse` + 默认路径 + `--install` 回装 + `--backup`），
  如需改造本脚本可直接参照。
