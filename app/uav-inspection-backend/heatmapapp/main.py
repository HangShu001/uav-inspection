from contextlib import asynccontextmanager
import os
from pathlib import Path
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from deployment_paths import DATA_ROOT, PROJECT_ROOT, backend_path, project_path
from deployment_readiness import MODEL_PATHS, module_status
from optional_inference import inference_dependencies_available
from roofapp.runtime import model_status as roof_model_status

from heatmapapp.api.v1 import tasks, websocket, predict
from heatmapapp.services.ai_inference import engine
from pestapp.api.endpoints import pest as pest_router
from pestapp.api.endpoints import ws_agent, ws_logs, ws_telemetry
from roseapp.api import detect as rose_detect
from telecomapp.api import detect as telecom_detect
from roofapp.api import detect as roof_detect
from powerapp.api import detect as power_detect
from wallapp.api import detect as wall_detect
from treeapp.api import detect as pruning_detect
from vegetationapp import api as vegetation_api
from assetsapp import api as assets_api
from fendaiapp import api as fendai_api
from authapp import api as auth_api
from plateapp.api import detect as plate_detect

from wallapp import analysis as wall_analysis
from wallapp.api import workflow as wall_workflow


@asynccontextmanager
async def lifespan(_app):
    stop = wall_analysis.start_worker()
    try:
        yield
    finally:
        stop.set()
        wall_analysis.wake.set()


class CrossOriginIsolationMiddleware:
    """Enable crossOriginIsolated on localhost/HTTPS so 3DGS workers use zero-copy SharedArrayBuffer."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
                headers.setdefault("Cross-Origin-Embedder-Policy", "credentialless")
            await send(message)

        await self.app(scope, receive, send_wrapper)


app = FastAPI(title='园区无人机巡检系统', lifespan=lifespan)
app.add_middleware(CrossOriginIsolationMiddleware)


class ETagNotModifiedMiddleware:
    """对带 ETag 的 200 响应处理 If-None-Match（协商缓存）。

    FileResponse 会给出 ETag/Last-Modified 但不比对请求头；入口页声明 no-cache 后，
    浏览器每次都会带 If-None-Match 回来，这里回 304 可免去重复下载 HTML。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        inm = Headers(scope=scope).get('if-none-match')
        if not inm:
            await self.app(scope, receive, send)
            return
        not_modified = False

        async def send_wrapper(message: Message) -> None:
            nonlocal not_modified
            if not_modified:
                return  # 已回 304，丢弃下游继续发出的正文
            if message['type'] == 'http.response.start':
                headers = MutableHeaders(scope=message)
                etag = headers.get('etag')
                if message['status'] == 200 and etag and self._matches(inm, etag):
                    not_modified = True
                    message['status'] = 304
                    for key in ('content-length', 'content-type', 'content-encoding'):
                        if key in headers:
                            del headers[key]
                    await send(message)
                    await send({'type': 'http.response.body', 'body': b''})
                    return
            await send(message)

        await self.app(scope, receive, send_wrapper)

    @staticmethod
    def _matches(if_none_match: str, etag: str) -> bool:
        candidates = [c.strip() for c in if_none_match.replace('W/', '').split(',')]
        return '*' in candidates or etag.replace('W/', '') in candidates


app.add_middleware(ETagNotModifiedMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=False,
    allow_methods=['*'],
    allow_headers=['*'],
)

VIDEO_PATH = backend_path('heatmapdata', 'videos')
SNAPSHOT_PATH = backend_path('heatmapdata', 'snapshots')
PEST_MEDIA_PATH = backend_path('pestdata', 'media')
ROSE_TASKS_PATH = backend_path('rose-tasks')
TELECOM_MEDIA_PATH = backend_path('telecomdata', 'media')
TELECOM_TASKS_PATH = backend_path('telecom-tasks')
ROOF_MEDIA_PATH = backend_path('roofdata', 'media')
ROOF_REPORTS_PATH = backend_path('roofdata', 'reports')
POWER_MEDIA_PATH = backend_path('powerdata', 'media')
WALL_MEDIA_PATH = backend_path('walldata', 'media')
PRUNING_MEDIA_PATH = backend_path('treedata', 'media')
ROSE_PICTURES_PATH = project_path('uav-inspection-ui', 'public', 'rose-pictures')
FRONTEND_DIST = Path(os.getenv('UAV_FRONTEND_DIST', str(PROJECT_ROOT / 'uav-inspection-ui' / 'dist'))).resolve()

for path in [VIDEO_PATH, SNAPSHOT_PATH, PEST_MEDIA_PATH, ROSE_TASKS_PATH, TELECOM_MEDIA_PATH, TELECOM_TASKS_PATH, ROOF_MEDIA_PATH, ROOF_REPORTS_PATH, POWER_MEDIA_PATH, WALL_MEDIA_PATH, PRUNING_MEDIA_PATH, ROSE_PICTURES_PATH]:
    os.makedirs(path, exist_ok=True)

app.include_router(auth_api.router, prefix='/api/v1/auth', tags=['账号'])
app.include_router(tasks.router, prefix='/api/v1/tasks', tags=['任务'])
app.include_router(websocket.router, prefix='/api/v1/ws', tags=['实时推理'])
app.include_router(predict.router, prefix='/api/v1/predict', tags=['客流预测'])
app.include_router(pest_router.router, prefix='/api/v1/pest', tags=['病虫害巡检'])
app.include_router(rose_detect.router, prefix='/api/v1/rose', tags=['玫瑰检测'])
app.include_router(telecom_detect.router, prefix='/api/v1/telecom', tags=['通信基站巡检'])
app.include_router(roof_detect.router, prefix='/api/v1/roof', tags=['屋顶巡检'])
app.include_router(power_detect.router, prefix='/api/v1/power', tags=['杆路线路巡检'])
app.include_router(wall_workflow.router, prefix='/api/v1/wall/workflow', tags=['外墙巡检任务'])
app.include_router(wall_detect.router, prefix='/api/v1/wall', tags=['建筑外墙巡检'])
app.include_router(pruning_detect.router, prefix='/api/v1/pruning', tags=['乔木修剪检测'])
app.include_router(vegetation_api.router, prefix='/api/v1/vegetation', tags=['乔木与绿化测量'])
app.include_router(assets_api.router, prefix='/api/v1/assets', tags=['素材上传'])
app.include_router(fendai_api.router, prefix='/api/v1/fendai', tags=['粉黛花漫游'])

app.include_router(plate_detect.router, prefix='/api/v1/plate', tags=['车辆违停巡检'])
plate_detect.CARDS_DIR.mkdir(parents=True, exist_ok=True)
plate_detect.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount('/api/v1/plate/cards', StaticFiles(directory=plate_detect.CARDS_DIR), name='plate_cards')
app.mount('/api/v1/plate/media', StaticFiles(directory=plate_detect.MEDIA_DIR), name='plate_media')

app.mount('/api/v1/pest/media', StaticFiles(directory=PEST_MEDIA_PATH), name='pest_media')
app.mount('/api/v1/rose/tasks', StaticFiles(directory=ROSE_TASKS_PATH), name='rose_tasks')
app.mount('/api/v1/media', StaticFiles(directory=VIDEO_PATH), name='media')
app.mount('/api/v1/snapshots', StaticFiles(directory=SNAPSHOT_PATH), name='snapshots')
app.mount('/api/v1/telecom/media', StaticFiles(directory=TELECOM_MEDIA_PATH), name='telecom_media')
app.mount('/api/v1/telecom/tasks', StaticFiles(directory=TELECOM_TASKS_PATH), name='telecom_tasks')
app.mount('/api/v1/roof/media', StaticFiles(directory=ROOF_MEDIA_PATH), name='roof_media')
app.mount('/api/v1/roof/reports', StaticFiles(directory=ROOF_REPORTS_PATH), name='roof_reports')
app.mount('/api/v1/power/media', StaticFiles(directory=POWER_MEDIA_PATH), name='power_media')
app.mount('/api/v1/wall/media', StaticFiles(directory=WALL_MEDIA_PATH), name='wall_media')
app.mount('/api/v1/pruning/media', StaticFiles(directory=PRUNING_MEDIA_PATH), name='pruning_media')
app.mount('/rose-pictures', StaticFiles(directory=ROSE_PICTURES_PATH), name='rose_pictures')

app.include_router(ws_agent.router, prefix='/ws/v1', tags=['Agent对话'])
app.include_router(ws_logs.router, prefix='/ws/v1', tags=['系统日志'])
app.include_router(ws_telemetry.router, prefix='/ws/v1', tags=['遥测数据流'])


# 入口页 index.html 必须每次向服务器重新验证：它引用的是带内容哈希的构建产物，
# 版本更新后旧 chunk 即被替换，浏览器若启发式缓存入口页，懒加载路由会拿到 404。
# 带哈希的 assets/ 产物内容永不变，可长期强缓存。
INDEX_CACHE_CONTROL = 'no-cache'
ASSET_CACHE_CONTROL = 'public, max-age=31536000, immutable'


def _frontend_file(path: Path, cache_control: str) -> FileResponse:
    return FileResponse(path, headers={'Cache-Control': cache_control})


@app.get('/')
async def root():
    if (FRONTEND_DIST / 'index.html').is_file():
        return _frontend_file(FRONTEND_DIST / 'index.html', INDEX_CACHE_CONTROL)
    return {'status': 'running', 'api_docs': '/docs'}


@app.get('/api/health')
async def health():
    return {'status': 'ok'}


@app.get('/api/deployment/status')
async def deployment_status():
    weight_files = {name: resolve() for name, resolve in MODEL_PATHS.items()}
    models = {name: path.is_file() for name, path in weight_files.items()}
    dependencies = inference_dependencies_available()
    media_roots = [VIDEO_PATH, PEST_MEDIA_PATH, ROSE_TASKS_PATH, TELECOM_MEDIA_PATH,
                   TELECOM_TASKS_PATH, ROOF_MEDIA_PATH, POWER_MEDIA_PATH, WALL_MEDIA_PATH, PRUNING_MEDIA_PATH]
    media_suffixes = {'.mp4', '.avi', '.mov', '.mkv', '.webm'}
    has_video = any(p.suffix.lower() in media_suffixes for folder in media_roots for p in folder.rglob('*') if p.is_file())
    has_measurements = any(project_path('measurement_data').glob('*/green_area_summary.json'))
    has_fendai_scene = fendai_api.scene_model_path().is_file()
    return {'code': 200, 'data': {
        'data_available': has_video or has_measurements or has_fendai_scene,
        'fendai_scene_available': has_fendai_scene,
        'inference_available': (dependencies and any(models.values())) or roof_model_status()['ready'],
        'inference_dependencies_installed': dependencies,
        'models': models,
        'missing_models': [name for name, exists in models.items() if not exists],
        'modules': module_status(),
        'data_root': str(DATA_ROOT),
        'message': '未安装的数据和模型为可选项；基础服务可正常运行。',
    }}


@app.get('/api/video_feed/{task_id}')
async def video_feed(task_id: str):
    try:
        engine.ensure_model()
    except (FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return StreamingResponse(engine.run_stream(task_id), media_type='multipart/x-mixed-replace; boundary=frame')


@app.get('/api/current_stats')
async def get_current_stats():
    return {'code': 200, 'data': {}}


@app.get('/api/snapshot')
async def get_latest_snapshot():
    if not hasattr(engine, 'current_frame_bytes') or engine.current_frame_bytes is None:
        return Response(status_code=404, content='画面还没有准备好')
    return Response(content=engine.current_frame_bytes, media_type='image/jpeg')


@app.get('/{path:path}', include_in_schema=False)
async def frontend(path: str):
    # Resolve within dist; never expose source or turn an unknown API into HTML.
    if path.split('/', 1)[0] in {'api', 'ws'}:
        raise HTTPException(status_code=404, detail='接口不存在')
    candidate = (FRONTEND_DIST / path).resolve()
    if not candidate.is_relative_to(FRONTEND_DIST):
        raise HTTPException(status_code=404)
    if candidate.is_file():
        # Vite 产物按 assets/<js|css|img>/ 两级存放，文件名带内容哈希
        if candidate.is_relative_to((FRONTEND_DIST / 'assets').resolve()):
            return _frontend_file(candidate, ASSET_CACHE_CONTROL)
        return _frontend_file(candidate, INDEX_CACHE_CONTROL)
    spa_routes = {'telecom', 'pest', 'heatmap-flow', 'power', 'roof', 'wall', 'pruning',
                  'height', 'area', 'rose-digital', 'rose-yield', 'assets', 'fendai-flower', 'plate', 'vehicle-coverage', 'wall/replay', 'wall/replay/tools'}
    if path.strip('/') in spa_routes and (FRONTEND_DIST / 'index.html').is_file():
        return _frontend_file(FRONTEND_DIST / 'index.html', INDEX_CACHE_CONTROL)
    raise HTTPException(status_code=404, detail='页面或文件不存在；首次部署请先运行 setup。')
