"""一次性回填 tasks.duration：早期任务创建时未写时长，导致前端进度条与总时长缺失。

用法：python -m wallapp.tools.backfill_duration         # 只补 duration 为 NULL 的任务
      python -m wallapp.tools.backfill_duration --dry  # 只报告不写库
"""
import sys
from pathlib import Path

from wallapp.workflow import ROOT, database


def main() -> int:
    dry = '--dry' in sys.argv
    fixed, skipped, failed = [], [], []
    with database(write=not dry) as conn:
        rows = conn.execute("SELECT id, name, video, duration FROM tasks WHERE duration IS NULL").fetchall()
        if not rows:
            print('没有需要回填的任务。')
            return 0
        for row in rows:
            path = ROOT / 'media' / row['id'] / row['video']
            if not path.is_file():
                skipped.append((row['id'], row['name'], '视频文件缺失'))
                continue
            try:
                import cv2
                capture = cv2.VideoCapture(str(path))
                try:
                    fps = capture.get(cv2.CAP_PROP_FPS)
                    count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
                    ok = capture.read()[0]
                finally:
                    capture.release()
                if not ok or fps <= 0 or count <= 0:
                    skipped.append((row['id'], row['name'], '无法读取时长'))
                    continue
                duration = round(count / fps, 3)
                if not dry:
                    conn.execute('UPDATE tasks SET duration=? WHERE id=? AND duration IS NULL',
                                 (duration, row['id']))
                fixed.append((row['id'], row['name'], duration))
            except Exception as error:  # noqa: BLE001 - 单个任务失败不影响其余
                failed.append((row['id'], row['name'], str(error)[:80]))

    print(f'{"[dry-run] " if dry else ""}回填 {len(fixed)} 个：')
    for tid, name, duration in fixed:
        print(f'  {name} ({tid}) -> {duration:.3f} 秒')
    for item in skipped:
        print(f'  跳过 {item[1]} ({item[0]})：{item[2]}')
    for item in failed:
        print(f'  失败 {item[1]} ({item[0]})：{item[2]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
