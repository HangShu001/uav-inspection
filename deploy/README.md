# 服务器部署交接

> 这份文档给**负责服务器部署的人**看。
> 仓库维护方保证 `main` 上的代码、依赖清单、构建脚本和本文档可用；**部署执行不在维护方职责内**。

---

## 1. 职责边界

| 角色 | 负责 |
|---|---|
| 仓库维护方 | 代码进 `main`、PR 审核合并、依赖清单、`Dockerfile`、部署脚本、本文档 |
| 部署方 | 拉代码、构建镜像、推 registry、起/换容器、配 nginx、上传权重与素材 |

仓库维护方**不会**代做部署，也不会远程登录服务器。遇到部署环境问题（网络、registry、权限、磁盘）请找部署方。

---

## 2. 最重要的一条：代码合并 ≠ 线上更新

本仓库**没有 CI/CD**——`.github/workflows` 不存在，只有 `.github/dependabot.yml`。

所以：**PR 合并只改动 `main` 分支上的文本，不会触发任何构建、不会更新任何服务器。**

前端 `dist` 是在镜像构建阶段（`deploy/docker/Dockerfile` 的 `fe-build` 阶段）生成的，不是提交在仓库里的。因此：

> 不重建镜像 → 线上永远是旧前端，哪怕代码早就合进去了。

要让线上生效，必须走第 4 节的完整流程。

---

## 3. 首次部署

**前置条件**：Docker + Docker Compose；一个可用的镜像 registry（默认 `127.0.0.1:15000`）。

```bash
git clone https://github.com/HangShu001/uav-inspection.git
cd uav-inspection

# 3.1 构建并推送镜像（含前端 npm build 与后端 pip）
VITE_BASE=/uav/ bash deploy/scripts/build_and_push.sh

# 3.2 准备环境变量
cd deploy && cp .env.example .env
# 按需修改 .env：UAV_IMAGE / UAV_URL_PREFIX / UAV_PORT

# 3.3 启动
./deploy.sh up
```

可用环境变量覆盖构建行为：

| 变量 | 默认 | 说明 |
|---|---|---|
| `VITE_BASE` | `/uav/` | 前端资源前缀，必须与 nginx 子路径一致 |
| `UAV_REGISTRY` | `127.0.0.1:15000` | registry 地址 |
| `UAV_IMAGE` | `127.0.0.1:15000/uav/inspection:latest` | 镜像名，`.env` 里必须与推送目标一致 |
| `UAV_INSTALL_INFERENCE` | `1` | **别设成 0**。为 1 时构建期安装 torch 2.9.1 + torchvision 0.24.1（CPU 源）+ ultralytics + lapx + onnxruntime |

---

## 4. 更新部署（每次 `main` 有变更后）

```bash
cd uav-inspection
git pull origin main
VITE_BASE=/uav/ bash deploy/scripts/build_and_push.sh   # ← 关键，必须重建
cd deploy && ./deploy.sh update                          # = compose pull + up -d
```

只做 `git pull` 是不够的：代码更新了但镜像没换，容器里跑的还是旧代码。

合并内容涉及依赖清单变更（`requirements*.txt`、`package.json` / `package-lock.json`）时也一样：新版依赖只在 `build_and_push.sh` 构建镜像时按锁文件重装，不重建镜像不会生效。

---

## 5. 挂到 nginx 子路径（可选）

反向代理片段在 `deploy/nginx/uav-locations.conf`：

```nginx
location = /uav { return 301 /uav/; }
location ^~ /uav/ {
    proxy_pass http://127.0.0.1:18020/;        # 尾斜杠 = 剥掉 /uav/ 前缀
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;     # WebSocket（热力图实时流 / 病虫害 Agent）
    proxy_set_header Connection $connection_upgrade;
    client_max_body_size 4g;                    # 视频上传
    proxy_buffering off;                        # multipart 推理流
}
```

**三处前缀必须一致**：nginx 片段、前端构建参数 `VITE_BASE=/uav/`、后端环境变量 `UAV_URL_PREFIX=/uav`。三处都置空则回到根路径部署。

---

## 6. 权重与素材：不走 git

演示素材（巡检视频、SRT 字幕、模型权重、测量结果）**不在仓库里，也不进镜像**。

容器把它们持久化在命名卷 `uav-data`（挂载到容器内 `/data`，见 `compose.yml`），**重建容器、更新镜像都不会丢**。

两种灌入方式：

1. **页面**：访问 `/assets`（首页「素材管理」分组入口），分类下拉自带目标目录提示
2. **API**：
   ```bash
   curl http://127.0.0.1:18020/api/v1/assets/categories          # 看分类清单
   curl -X POST http://127.0.0.1:18020/api/v1/assets/upload \
        -F 'category=roof-model' -F 'files[]=@roof-best.onnx'    # 上传
   ```

**屋顶权重具体落点**：分类选 `roof-model`，**子目录留空**，传 `.pt` 或 `.onnx`。系统按格式自动保存为 `roof-best.pt` / `roof-best.onnx`，**不需要手动改名**，落在容器内 `/data/uav-inspection-backend/roofapp/`（即宿主卷 `uav-data` 里对应路径）。

**屋顶权重下载**：仓库不跟踪权重，但已放在 GitHub Release 附件里——推荐 [`roof-weights-v5-20261216`](https://github.com/HangShu001/uav-inspection/releases/tag/roof-weights-v5-20261216)（yolo11n，640 输入，3 类 脱皮/异物/杂草，2026-12-16 起，补了散生小杂草），含 `roof-best.onnx`（10.7 MB，免 torch，推荐）与 `roof-best.pt`（5.5 MB），下载后按上面的分类上传即可。旧版权重保留在 [`roof-weights-20261215`](https://github.com/HangShu001/uav-inspection/releases/tag/roof-weights-20261215)，需要回退时下载旧版替换即可。

**数字玫瑰园点云（`/uav/rose-digital`）**：该页面复用绿化面积测量的点云，需要数据卷里已有下面两项，缺任一项页面会提示「这块地的点云暂时无法加载」：

| 卷内路径 | 内容 | 素材上传分类（子目录） |
|---|---|---|
| `/data/measurement_data/pointcloud_web/task_03_meiguiyuan_2`、`task_04_meiguiyuan_1`、`task_05_meiguiyuan_3` | 各含 `scene.json` + `scene.ply` | `measurement-data`，子目录填 `pointcloud_web/任务编号` |
| `/data/models/green_area_gnb_v1` | `model.json`（可选 `metrics.json`、`confusion_matrix.png`） | `models`，子目录填 `green_area_gnb_v1` |

仓库自带的 `data/vegetation/` 数据包（66 MB，manifest 校验）已包含这三块地的点云与模型，可直接取用上传；若服务器之前只装了信息学院地块的数据包，需要把玫瑰园这三块补上。

---

## 7. 已知状态（不是故障，别当 bug 追）

- **屋顶巡检模块当前没有任何权重**。仓库从未包含 `roof-best.pt` / `roof-best.onnx`（训练工具与 v5 训练配方见 `app/uav-inspection-backend/roofapp/tools/README.md`，数据集与权重不随仓库分发，权重放在 GitHub Release）。
  因此部署后打开 `/roof` 会看到：
  ```json
  {"ready":false,"name":"","message":"请添加屋顶巡检模型。"}
  ```
  任务列表为空——**这是预期行为**。要能真正检测，必须先上传权重（第 6 节）**和**至少一段任务录像。
- 同理 `heatmap` / `rose` / `telecom` / `power` / `wall` / `pruning` 六个模块的权重也都不在仓库里。`/api/deployment/status` 返回的 `models` 全为 `false` 属预期，不代表部署失败。
- `02-data/` 整体在 `.gitignore` 里，只有三个车牌相关文件被单独放行（`plateapp/plate-det-best.pt`、`recognizer/model.onnx`、`recognizer/charset.txt`）。

---

## 8. 验收清单

| 检查项 | 命令 | 期望 |
|---|---|---|
| 容器在跑 | `cd deploy && ./deploy.sh status` | `Up` |
| 健康检查 | `curl http://127.0.0.1:18020/api/health` | `{"status":"ok"}` |
| 推理依赖已装 | `curl http://127.0.0.1:18020/api/deployment/status` | `inference_dependencies_installed: true` |
| 前端可访问 | 浏览器开 `http://<host>/uav/` | 首页正常渲染，不空白 |
| 子路径 API 通 | `curl http://<host>/uav/api/health` | 同健康检查 |
| 屋顶模块状态 | `curl http://127.0.0.1:18020/api/v1/roof/model` | `ready:false` 属正常，见第 7 节 |
| 玫瑰园点云数据 | 浏览器开 `http://<host>/uav/rose-digital`（登录后） | 三块地可切换、点云正常显示；缺数据会提示「这块地的点云暂时无法加载」，见第 6 节 |

---

## 9. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 页面还是旧版本 | 没重建镜像 | 跑第 4 节完整流程 |
| `/uav/` 404 或静态资源 404 | 三处前缀不一致 | 核对 nginx 片段 / `VITE_BASE` / `UAV_URL_PREFIX` |
| `inference_dependencies_installed: false` | 构建时 `UAV_INSTALL_INFERENCE=0` | 用默认值 1 重新构建 |
| 屋顶 `ready:false` | 没上传权重 | 见第 6、7 节 |
| 玫瑰园页面提示「这块地的点云暂时无法加载」 | 数据卷缺玫瑰园三块地的点云或 `models/green_area_gnb_v1` | 见第 6 节上传 |
| `docker: command not found` | Docker 未安装或不在 `PATH` | 装 Docker，或确认执行用户有权限 |
| `compose pull` 拉不到镜像 | `.env` 里 `UAV_IMAGE` 与实际推送的不一致 | 统一 registry 地址与镜像名 |

---

*最后更新：2026-12-15 · 仓库维护方维护本文档，部署方如有不符实际之处请提 issue。*
