"""Run video inference independently of browser playback."""
from dataclasses import dataclass
import hashlib
import json
import logging
import math
import shutil
from tempfile import NamedTemporaryFile
from pathlib import Path
from threading import Event, Lock, Thread

import cv2
import numpy as np

from wallapp.detector import MODEL_PATH, wall_detector
from wallapp.workflow import ROOT, database, new_id

log = logging.getLogger(__name__)
wake = Event()
MODEL_DIR = ROOT / 'models'

# 前端拖动视频时提交的跳转请求：worker 在下一个状态检查点取走并 seek 解码位置。
# 放在内存里即可——服务重启时 run 会被重置为 queued，不存在跨进程共享需求。
_seek_lock = Lock()
_seek_requests: dict[str, float] = {}


def request_seek(run_id: str, seconds: float) -> None:
    with _seek_lock:
        _seek_requests[run_id] = max(0.0, float(seconds))
    wake.set()


def take_seek(run_id: str) -> float | None:
    with _seek_lock:
        return _seek_requests.pop(run_id, None)

# 三类缺陷（与老版外墙报告口径一致）；未知类别默认归为面砖脱落。
KIND_ALIASES = {
    'crack': 'Crack',
    'seepage': 'Seepage',
    'water_stain': 'Seepage',
    'water_damage': 'Seepage',
    'tile_spalling': 'TileSpalling',
    'tilespalling': 'TileSpalling',
    'spalling': 'TileSpalling',
    'wall_damage': 'TileSpalling',
    'facade_damage': 'TileSpalling',
    'damage': 'TileSpalling',
    'hollowing': 'TileSpalling',
}
ZONE_ROWS = ('上部', '中部', '下部')
ZONE_COLUMNS = ('左侧', '中央', '右侧')


def finding_kind(name):
    return KIND_ALIASES.get((name or '').strip().lower(), 'TileSpalling')


def finding_zone(bbox, shape):
    height, width = shape[:2]
    x1, y1, x2, y2 = (float(value) for value in bbox)
    center_x = (x1 + x2) / 2 / max(1.0, width)
    center_y = (y1 + y2) / 2 / max(1.0, height)
    return f"{ZONE_ROWS[min(2, int(center_y * 3))]}{ZONE_COLUMNS[min(2, int(center_x * 3))]}"


def model_path(version):
    if version == 'installed':
        return MODEL_PATH
    onnx = MODEL_DIR / (version + '.onnx')
    return onnx if onnx.is_file() or not onnx.with_suffix('.pt').is_file() else onnx.with_suffix('.pt')


def fingerprint(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def snapshot_installed():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    version = fingerprint(MODEL_PATH)
    if model_path(version).is_file():
        return version
    with NamedTemporaryFile(dir=MODEL_DIR, suffix='.pt', delete=False) as target:
        temporary = Path(target.name)
        try:
            with MODEL_PATH.open('rb') as source:
                shutil.copyfileobj(source, target)
            target.close()
            version = fingerprint(temporary)
            temporary.replace(MODEL_DIR / (version + '.pt'))
            return version
        finally:
            temporary.unlink(missing_ok=True)


def onnx_output(net, image):
    net.setInput(cv2.dnn.blobFromImage(image, 1 / 255, (640, 640), swapRB=True))
    result = np.asarray(net.forward())
    if result.ndim != 3 or result.shape[0] != 1 or result.shape[1] != 5 or result.shape[2] <= 5:
        raise ValueError('Expected YOLO detection output of shape [1, 5, N]')
    return result[0].T


def validate_onnx(path):
    net = cv2.dnn.readNetFromONNX(np.frombuffer(path.read_bytes(), dtype=np.uint8))
    onnx_output(net, np.zeros((640, 640, 3), dtype=np.uint8))


def onnx_predictor(path):
    net = cv2.dnn.readNetFromONNX(np.frombuffer(path.read_bytes(), dtype=np.uint8))

    def predict(frame, confidence, iou):
        height, width = frame.shape[:2]
        scale = min(640 / width, 640 / height)
        new_width, new_height = round(width * scale), round(height * scale)
        pad_x, pad_y = (640 - new_width) // 2, (640 - new_height) // 2
        canvas = np.full((640, 640, 3), 114, dtype=np.uint8)
        canvas[pad_y:pad_y + new_height, pad_x:pad_x + new_width] = cv2.resize(frame, (new_width, new_height))
        boxes, scores = [], []
        for x, y, w, h, score in onnx_output(net, canvas):
            if not np.isfinite([x, y, w, h, score]).all() or score < confidence or score > 1:
                continue
            x1, x2 = np.clip([(x - w / 2 - pad_x) / scale, (x + w / 2 - pad_x) / scale], 0, width)
            y1, y2 = np.clip([(y - h / 2 - pad_y) / scale, (y + h / 2 - pad_y) / scale], 0, height)
            if x2 > x1 and y2 > y1:
                boxes.append([int(x1), int(y1), max(1, int(x2 - x1)), max(1, int(y2 - y1))])
                scores.append(float(score))
        indexes = cv2.dnn.NMSBoxes(boxes, scores, confidence, iou)
        result = []
        for index in np.asarray(indexes).reshape(-1):
            x, y, w, h = boxes[index]
            result.append({'name': 'TileSpalling', 'conf': scores[index], 'bbox': [x, y, x + w, y + h]})
        return result

    return predict


def overlap(box, other):
    x1, y1, x2, y2 = box
    a1, b1, a2, b2 = other
    intersection = max(0, min(x2, a2) - max(x1, a1)) * max(0, min(y2, b2) - max(y1, b1))
    union = (x2 - x1) * (y2 - y1) + (a2 - a1) * (b2 - b1) - intersection
    return intersection / union if union else 0


# 同一处缺陷的跨帧跟踪。
# 巡检是无人机边飞边拍，同一处缺陷在画面里的坐标会随飞行持续漂移：
# 实测 21 秒的 q1 里，檐口同一处脱落被记成了 7 条（框心漂 200~400 px，IoU 掉到 0.1 以下）。
# 因此不能只靠画面坐标 —— 先用 ORB 单应估计帧间运动，把历史目标投影到当前帧再比对。
TRACK_GAP = 20.0         # 秒：有运动补偿后位置可靠，允许目标长时间离开视野再回来仍算同一处
PROJECT_GAP = 4.0        # 秒：间隔超过此值就不再信任单应投影（画面多半已换景），只比原位置
MATCH_IOU = 0.18         # 框重叠下限（原 0.35 太严，镜头一动就判成新目标）
MATCH_CENTER = 0.85      # 中心距 / 框尺寸 上限
MAP_WIDTH = 960          # 运动估计缩略图宽度（4K 原图做 ORB 太慢且无必要）
REF_RESET_FRAMES = 40    # 每 40 个采样帧把参考系搬到当前帧，清掉累计漂移
MIN_MATCHES = 15         # 单应估计的最少匹配对数
MIN_INLIERS = 12         # 单应估计的最少内点


def project(matrix, box):
    """把归一化 bbox 用单应矩阵投影到另一帧坐标系，返回其外接矩形。"""
    x1, y1, x2, y2 = box
    corners = np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]).reshape(-1, 1, 2)
    moved = cv2.perspectiveTransform(corners, matrix).reshape(-1, 2)
    return [float(moved[:, 0].min()), float(moved[:, 1].min()),
            float(moved[:, 0].max()), float(moved[:, 1].max())]


class FrameMapper:
    """估计「当前帧 -> 参考帧」的累计单应，用于把历史目标投影到当前帧。

    坐标一律用归一化值（除以帧宽高），与分辨率、缩略比例无关。
    """

    def __init__(self):
        self.orb = cv2.ORB_create(nfeatures=1200)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
        self.previous = None          # (归一化关键点, 描述子)
        self.to_ref = np.eye(3)       # 当前帧 -> 参考帧
        self.age = 0

    def _features(self, frame):
        height, width = frame.shape[:2]
        scale = MAP_WIDTH / float(width)
        small = cv2.resize(frame, (MAP_WIDTH, max(1, int(round(height * scale)))),
                           interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        keypoints, descriptors = self.orb.detectAndCompute(gray, None)
        if not keypoints or descriptors is None:
            return None, None
        points = np.float32([item.pt for item in keypoints])
        points[:, 0] /= small.shape[1]
        points[:, 1] /= small.shape[0]
        return points, descriptors

    def update(self, frame):
        """估计当前帧相对上一帧的运动并累积。返回是否成功估计。"""
        points, descriptors = self._features(frame)
        step = None
        if points is not None and self.previous is not None:
            previous_points, previous_descriptors = self.previous
            try:
                pairs = self.matcher.knnMatch(descriptors, previous_descriptors, k=2)
            except cv2.error:
                pairs = []
            good = [pair[0] for pair in pairs
                    if len(pair) >= 2 and pair[0].distance < 0.78 * pair[1].distance]
            if len(good) >= MIN_MATCHES:
                source = np.float32([points[item.queryIdx] for item in good])
                target = np.float32([previous_points[item.trainIdx] for item in good])
                matrix, mask = cv2.findHomography(source, target, cv2.RANSAC, 0.004)
                if matrix is not None and mask is not None and int(mask.sum()) >= MIN_INLIERS:
                    step = matrix
        if step is not None:
            self.to_ref = self.to_ref @ step
        if points is not None:
            self.previous = (points, descriptors)
        self.age += 1
        return step is not None

    def rebase(self, tracks):
        """把参考系搬到当前帧：历史目标的参照矩阵同步换算，累计漂移清零。"""
        inverse = np.linalg.inv(self.to_ref)
        for track in tracks:
            if track.matrix is not None:
                track.matrix = inverse @ track.matrix
        self.to_ref = np.eye(3)
        self.age = 0


def same_spot(box, other):
    """同一处缺陷判据（归一化坐标）：框重叠，或中心足够接近（相对框尺寸，避免大框误配）。"""
    if overlap(box, other) >= MATCH_IOU:
        return True
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    ox, oy = (other[0] + other[2]) / 2, (other[1] + other[3]) / 2
    size = max(0.01, box[2] - box[0], box[3] - box[1], other[2] - other[0], other[3] - other[1])
    return math.hypot(cx - ox, cy - oy) <= size * MATCH_CENTER


@dataclass
class Track:
    id: str
    bbox: list
    first: float
    last: float
    score: float
    matrix: object = None     # 该目标上次被见到那一帧的「帧 -> 参考系」变换


def add_frame(run, time, detections, frame, tracks, mapper=None):
    height, width = frame.shape[:2]
    available = {track.id for track in tracks}
    evidence_dir = ROOT / 'evidence' / run['task_id']
    evidence_dir.mkdir(parents=True, exist_ok=True)
    updates = []
    to_ref = mapper.to_ref if mapper is not None else np.eye(3)
    inverse_ref = np.linalg.inv(to_ref)
    for detection in sorted(detections, key=lambda item: item['conf'], reverse=True):
        kind = finding_kind(detection.get('name'))
        raw = detection['bbox']
        # 内部一律用归一化坐标：投影、比对都与分辨率和缩略比例无关
        box = [raw[0] / width, raw[1] / height, raw[2] / width, raw[3] / height]
        score = detection['conf']
        candidates = [track for track in tracks
                      if track.id in available and 0 <= time - track.last <= TRACK_GAP]
        match = None
        best = -1e9
        for track in candidates:
            gap = time - track.last
            guess = None
            if gap <= PROJECT_GAP and track.matrix is not None:
                # 该目标上次的位置按帧间运动投影到当前帧后再比对。
                # 单应估计在低纹理墙面（大片红砖、纯色水泥）会失准，投影反而比原位置更远，
                # 因此投影不中时退回未投影的位置再判一次 —— 补偿只加分，不因估错而丢分。
                moved = project(inverse_ref @ track.matrix, track.bbox)
                if same_spot(moved, box):
                    guess = moved
            if guess is None:
                # 久未见到（画面可能已换景）或投影未命中：只认原位置，避免把旧目标硬并到新检出上
                if not same_spot(track.bbox, box):
                    continue
                guess = track.bbox
            iou = overlap(guess, box)
            cx, cy = (guess[0] + guess[2]) / 2, (guess[1] + guess[3]) / 2
            ox, oy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            size = max(0.01, guess[2] - guess[0], guess[3] - guess[1],
                       box[2] - box[0], box[3] - box[1])
            rank = iou * 3 - math.hypot(cx - ox, cy - oy) / size
            if rank > best:
                best = rank
                match = track
        if match is not None:
            available.remove(match.id)
        else:
            match = Track(new_id(), box, time, time, -1, to_ref.copy())
            tracks.append(match)
            # 同帧内后面若还有近乎重合的框，优先并到这条新轨迹，避免一处缺陷同一时刻落两条记录。
            available.add(match.id)
        match.bbox = box
        match.matrix = to_ref.copy()
        match.last = time
        pixel_box = [box[0] * width, box[1] * height, box[2] * width, box[3] * height]
        evidence = None
        if score > match.score:
            evidence = f'{match.id}-{int(time * 1000)}.jpg'
            evidence_frame = frame.copy()
            x1, y1, x2, y2 = map(int, pixel_box)
            cv2.rectangle(evidence_frame, (x1, y1), (x2, y2), (0, 185, 255), 3)
            encoded, jpeg = cv2.imencode('.jpg', evidence_frame)
            if not encoded:
                raise OSError('无法保存检测证据')
            (evidence_dir / evidence).write_bytes(jpeg.tobytes())
            match.score = score
        updates.append((match, pixel_box, evidence))
    tracks[:] = [track for track in tracks if time - track.last <= TRACK_GAP]
    if not updates:
        return
    with database(write=True) as conn:
        state = conn.execute('SELECT state FROM runs WHERE id=?', (run['id'],)).fetchone()['state']
        if state != 'running':
            for _, _, evidence in updates:
                if evidence:
                    (evidence_dir / evidence).unlink(missing_ok=True)
            return
        for track, box, evidence in updates:
            if evidence:
                conn.execute(
                    """INSERT INTO findings(id,task_id,run_id,kind,zone,first_time,last_time,evidence_time,score,bbox,evidence,source)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                       last_time=excluded.last_time,evidence_time=excluded.evidence_time,score=excluded.score,
                       bbox=excluded.bbox,evidence=excluded.evidence WHERE findings.state='pending'""",
                    (track.id, run['task_id'], run['id'], kind, finding_zone(box, frame.shape),
                     track.first, time, time, track.score, json.dumps(box), evidence, 'model'),
                )
                current = conn.execute('SELECT evidence FROM findings WHERE id=?', (track.id,)).fetchone()
                if current['evidence'] != evidence:
                    (evidence_dir / evidence).unlink(missing_ok=True)
            else:
                conn.execute("UPDATE findings SET last_time=? WHERE id=? AND state='pending'", (time, track.id))


def run_video(run, task, stop):
    path = model_path(run['model'])
    detect = onnx_predictor(path) if path.suffix == '.onnx' else wall_detector.video_predictor(path)
    capture = cv2.VideoCapture(str(ROOT / 'media' / task['id'] / task['video']))
    count = 0
    tracks = []
    mapper = FrameMapper()
    covered_windows = set()
    position = 0.0
    previous_pts = -1.0
    next_sample = 0.0
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or fps <= 0:
            raise ValueError('无法读取视频')
        period = 1 / run['sample_fps'] if run['sample_fps'] else 0
        frame_index = 0

        def apply_seek(seconds: float) -> None:
            nonlocal frame_index, position, previous_pts, next_sample, covered_windows, tracks, mapper
            target = max(0.0, float(seconds))
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(target * fps))
            frame_index = int(target * fps)
            position = target
            previous_pts = -1.0
            next_sample = (int(position / period + 0.00001) + 1) * period if period else 0
            # 跳转跨场景，旧跟踪和运动补偿参考系都失效；已落库记录保留。
            covered_windows = {int(position / period + 0.00001)} if period else {round(position * fps)}
            tracks = []
            mapper = FrameMapper()
            with database(write=True) as conn:
                conn.execute('UPDATE runs SET position=?,coverage=? WHERE id=?', (target, target, run['id']))

        while not stop.is_set():
            seek_to = take_seek(run['id'])
            if seek_to is not None:
                apply_seek(seek_to)
            if frame_index % max(1, int(fps)) == 0:
                with database() as conn:
                    state = conn.execute('SELECT state FROM runs WHERE id=?', (run['id'],)).fetchone()['state']
                if state == 'cancelled':
                    return
                if state == 'paused':
                    # 保持当前位置不读、不推理；resume 接口会置 wake。
                    wake.wait(0.2)
                    wake.clear()
                    continue
            valid, frame = capture.read()
            if not valid:
                break
            frame_index += 1
            pts = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if math.isfinite(pts) and pts > previous_pts and pts >= position:
                position = pts
            elif frame_index > 1:
                position += 1 / fps
            previous_pts = pts
            if position + 0.00001 < next_sample:
                continue
            next_sample = (int(position / period + 0.00001) + 1) * period if period else 0
            detections = detect(frame, run['confidence'], run['iou'])
            if mapper.update(frame) and mapper.age >= REF_RESET_FRAMES:
                mapper.rebase(tracks)
            add_frame(run, position, detections, frame, tracks, mapper)
            covered_windows.add(round(position * fps) if not period else int(position / period + 0.00001))
            count += 1
            if count == 1 or count % 10 == 0:
                with database(write=True) as conn:
                    conn.execute('UPDATE runs SET frame_count=?,position=?,coverage=? WHERE id=?',
                                 (count, position, len(covered_windows) * (period or 1 / fps), run['id']))
        if stop.is_set():
            return
        if not count:
            raise ValueError('未读到可分析的视频帧')
        duration = task['duration'] or position + 1 / fps
        coverage = min(duration, len(covered_windows) * (period or 1 / fps))
        with database(write=True) as conn:
            result = conn.execute("""UPDATE runs SET state='completed',frame_count=?,position=?,coverage=?
                                     WHERE id=? AND state='running'""", (count, position, coverage, run['id']))
            if result.rowcount:
                if coverage >= duration * 0.99:
                    conn.execute("""UPDATE findings SET state='superseded'
                                    WHERE task_id=? AND run_id<>? AND state='pending'""",
                                 (task['id'], run['id']))
    finally:
        capture.release()


def work(stop):
    while not stop.is_set():
        with database(write=True) as conn:
            run = conn.execute("SELECT * FROM runs WHERE state='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if run:
                task = conn.execute('SELECT * FROM tasks WHERE id=?', (run['task_id'],)).fetchone()
                conn.execute("UPDATE runs SET state='running' WHERE id=?", (run['id'],))
        if not run:
            wake.wait(2)
            wake.clear()
            continue
        try:
            run_video(run, task, stop)
        except Exception:
            log.exception('Wall inspection run %s failed', run['id'])
            with database(write=True) as conn:
                conn.execute("""UPDATE runs SET state='failed',error=? WHERE id=? AND state='running'""",
                             ('分析未完成，请检查视频和模型后重试', run['id']))


def start_worker():
    with database(write=True) as conn:
        conn.execute("""UPDATE findings SET state='superseded' WHERE state='pending'
                         AND run_id IN (SELECT id FROM runs WHERE state IN ('running','paused'))""")
        conn.execute("""UPDATE runs SET state='queued',frame_count=0,position=0,coverage=0
                         WHERE state IN ('running','paused')""")
    stop = Event()
    worker = Thread(target=work, args=(stop,), daemon=True, name='wall-video-analysis')
    worker.start()
    return stop
