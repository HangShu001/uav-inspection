import re

def parse_dji_srt_file(srt_path: str):
    """
    解析大疆 SRT 文件，返回一个以 frameId 为键的字典
    """
    telemetry_dict = {}

    with open(srt_path, 'r', encoding='utf-8-sig') as f:
        content = f.read()

    # 按空行分割每个字幕块
    blocks = re.split(r'\n\s*\n', content.strip())

    for block in blocks:
        lines = block.split('\n')
        if len(lines) < 3:
            continue

        # 1. 提取帧号 (假设每 33ms 一帧，我们简化为字幕块的索引，或者从 FrameCnt 提取)
        # DJI subtitles may put the timestamp and GPS on different lines.
        frame_match = re.search(r'FrameCnt:\s*(\d+)', block)
        if not frame_match and not lines[0].strip().isdigit():
            continue
        frame_id = int(frame_match.group(1)) if frame_match else int(lines[0])

        # 2. 提取时间戳
        time_match = re.search(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}', block)
        timestamp = time_match.group(0) if time_match else ""

        # 3. 提取核心遥测数据 (使用正则表达式)
        # 兼容两种 DJI 字幕风格：[latitude: 24.83] 与 latitude:24.83（无方括号）。
        # 经纬度是热力点定位的必需项；alt/pitch 缺失时退化为相机中心坐标，
        # 仍能在地图上显示出热力点，而不是整段任务一个点都没有。
        data_line = block

        lat = re.search(r'\[?\blatitude:\s*([-\d.]+)\]?', data_line, re.IGNORECASE)
        lon = re.search(r'\[?\blongitude:\s*([-\d.]+)\]?', data_line, re.IGNORECASE)
        alt = re.search(r'rel_alt:\s*([-\d.]+)', data_line, re.IGNORECASE)
        pitch = re.search(r'gb_pitch:\s*([-\d.]+)', data_line, re.IGNORECASE)
        yaw = re.search(r'gb_yaw:\s*([-\d.]+)', data_line, re.IGNORECASE)
        roll = re.search(r'gb_roll:\s*([-\d.]+)', data_line, re.IGNORECASE)

        # 只有经纬度同时有效才入库；无 GPS 的字幕块直接跳过
        if not (lat and lon):
            continue

        telemetry_dict[frame_id] = {
            "frameId": frame_id,
            "timestamp": timestamp,
            "latitude": float(lat.group(1)),
            "longitude": float(lon.group(1)),
            "altitude": float(alt.group(1)) if alt else 0.0,
            "pitch": float(pitch.group(1)) if pitch else -90.0,
            "yaw": float(yaw.group(1)) if yaw else 0.0,
            "roll": float(roll.group(1)) if roll else 0.0,
        }

    return telemetry_dict

# 测试代码
if __name__ == "__main__":
    test_line = "[iso: 170] [shutter: 1/3200.0] [fnum: 1.7] [ev: 0] [color_md: default] [ae_meter_md: 1] [focal_len: 24.00] [dzoom_ratio: 1.00], [latitude: 24.832949] [longitude: 102.840047] [rel_alt: 25.126 abs_alt: 1968.195] [gb_yaw: 62.2 gb_pitch: -26.5 gb_roll: 0.0] [dehaze_level: 0] [dehaze_mode: 0]"

    pitch = re.search(r'gb_pitch:\s*([-\d.]+)', test_line)
    print(f"提取到的 Pitch: {pitch.group(1)}") # 预期输出: -26.5