## 改了什么

<!-- 一句话：哪个模块 / 哪个页面 / 解决了什么。例：外墙巡检 /wall 工作流页，修复跳转后检测框消失 -->

-

## 类型

- [ ] 新功能
- [ ] 修 bug
- [ ] 依赖升级（dependabot 自动开的 PR 也走这里）
- [ ] 文档 / 部署脚本

## 影响范围

| 项 | 内容 |
|---|---|
| 业务模块 | <!-- 例：外墙巡检 --> |
| 后端 app | <!-- 例：heatmapapp、wallapp，或「无」 --> |
| 前端路由 | <!-- 例：/wall、/wall-workflow，或「无」 --> |
| 数据表 / 迁移 | <!-- 例：inspection.sqlite3 新增字段 xxx，或「无」 --> |

## 自查清单（提交前逐项确认）

- [ ] 基于最新 `main` 拉的分支，没有夹带无关提交
- [ ] 改动只落在上面声明的模块内，没有顺手格式化其它文件
- [ ] 没有提交运行产物：`02-data/`、`data/`、`dist/`、`node_modules/`、`.venv*/`、模型权重（`*.pt` / `*.onnx`）
- [ ] 后端改动能编译：`python -m compileall app/uav-inspection-backend`
- [ ] 后端改动跑了对应测试文件（**单个文件跑**，见下方说明）
- [ ] 前端改动构建通过：`cd app/uav-inspection-ui && npm run build`（即 `vue-tsc -b && vite build`）
- [ ] 新增前端页面已加入 `spa_routes` 白名单（`app/uav-inspection-backend/heatmapapp/main.py`），否则刷新该路径会 404
- [ ] 改了环境变量 / 部署参数，已在下方写明是否需要同步改 `UAV_DATA_DIR`、`UAV_URL_PREFIX`、`UAV_IMAGE`

> 测试说明（两条都是既有问题，不是你的改动造成的）：
> 1. `deployment_paths.DATA_ROOT` 在模块导入时就固定了，整包 `pytest tests` 会大面积失败（约 51 失败 / 24 通过），请按文件单跑。
> 2. 必须在后端目录下跑，在仓库根目录跑会 `ModuleNotFoundError: No module named 'heatmapapp'`。
>
> ```bash
> cd app/uav-inspection-backend
> python -m pytest tests/test_wall_workflow.py -q
> ```

## 怎么验证

<!-- 给复核人可复现的步骤：点了哪里、看到什么、预期结果 -->

1.
2.

## 截图 / 录屏（前端改动必填）

## 回滚方式

<!-- 例：revert 本 PR 即可，无数据迁移；或：需先执行 xxx 回滚脚本 -->
