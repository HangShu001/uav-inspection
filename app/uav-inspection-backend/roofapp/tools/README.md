# roofapp/tools

屋顶巡检模型（`/roof`）的训练脚本与说明。

## 文件

| 文件 | 说明 |
|---|---|
| `train_roof_models.py` | 屋顶检测模型训练脚本（旧）。2026-12-15 随「屋顶巡检交付包」`文档/train_roof_models.py` 收编，原文照录，未改动。 |
| `train_roof_model.py` | CLI 化训练脚本（2026-12-16 新增）：`train → val → 导出服务端可用 ONNX（640 / opset 12 / 无内置 NMS）→ 可选安装到 roofapp 目录`，支持 `--data/--model/--epochs/--install-dir/--backup`。 |
| `label_scattered_weeds.py` | 散生小杂草区域框提议脚本（2026-12-16 新增）：从巡检视频抽帧，红瓦屋面掩膜内小绿色连通域网格聚类 → 「杂草」区域框（`.json` 像素框，可 `--write-yolo` 写 txt）。 |

来源：交付方源项目 `rg-ut/uav-inspection` 本地 `main` `2f9f848`（与本站同一仓库，PR #95 时期）；两个新脚本来自 2026-12-16 屋顶 v5 权重重训（见下方「v5 训练配方」）。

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

## v5 训练配方（2026-12-16，线上权重 `roof-weights-v5-20261216`）

数据不随仓库分发；以下为实际重训时的构成与命令（工作目录自备，如 `D:/roof_retrain_20261215`）。

**数据构成**
- `roof_v2`：原始 122 张已标注（train 97 / val 25）+ AI 预标注复核补充 256 张 = train 353 / val 25（3 类：脱皮 / 异物 / 杂草）。
- 巡检视频散生小杂草帧：从 `inspection.mp4` 抽帧 820–1360 步长 10 共 55 帧，用 `label_scattered_weeds.py` 生成区域框（类别 2 杂草），并入训练集 → **roof_v5：train 408 / val 25**（val 25 保持原真值不变，用于回归对比）。
- 原因：巡检视频里散生在红瓦瓦面上的小杂草丛在 4K 下只有 9–12 px，缩到 640 输入后仅 1–2 px，旧权重整段漏检（该视频段与数据集 `frame_XXXXXX` 不是同一来源）。

**命令**
```bash
# 1) 为视频帧生成散生杂草区域框（4K 原图，默认参数按 3840 宽缩放）
python label_scattered_weeds.py --video inspection.mp4 --start 820 --end 1360 --step 10 --out frames --vis --write-yolo
# 2) 训练 yolo11n（100 轮，640 输入）+ 验证 + 导出 ONNX + 可选安装
python train_roof_model.py --data datasets/roof_v5/data.yaml --model yolo11n.pt \
    --epochs 100 --imgsz 640 --batch 16 --workers 4 --name yolo11n_roof_v5
```

**结果（同 val25 口径）**

| 权重 | val25 cv2 后端运行时 mAP50 | 脱皮(5) | 异物(9) | 杂草(42) | 视频 holdout 11 帧检出（@0.30 / @0.25） |
|---|---|---|---|---|---|
| 旧权重（`roof-weights-20261215`） | 0.7419 | 0.731 | 0.883 | 0.612 | 2/11 · 3/11 |
| v5（`roof-weights-v5-20261216`） | 0.6689 | 0.792 | 0.678 | 0.537 | **7/11 · 10/11** |

- 平台默认识别阈值 30%（前端滑杆 5%–95%），散生杂草段在 25% 更灵敏。
- 曾试过把稀疏帧 3 倍过采样（V6）：视频召回升到 10/11 @0.30，但 val25 掉到 0.628 且干净屋面尾段出现误检，已否决。
- 权重本身不进 git，按 `deploy/README.md` §6 上传 `roof-model` 分类即可；旧版 Release 保留可回退。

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
