import { ref, type Ref, watch } from 'vue';
import type { TelemetryFrame, TrackTarget } from '../types/patrol';

interface VideoPlayerInstance {
  videoElement: HTMLVideoElement | null;
}

export function useVideoGISLink(
  videoComponentRef: Ref<VideoPlayerInstance | null>,
  telemetryData: Ref<TelemetryFrame[]>, // 存储全量或缓存数据
  trackingData: Ref<Record<number, TrackTarget[]>>,
  fpsRef: Ref<number>,
  pausedRef?: Ref<boolean>
) {
  const currentFrameId = ref(0);
  const currentTelemetry = ref<TelemetryFrame | null>(null);
  const currentTargets = ref<TrackTarget[]>([]);
  const telemetryIndex = ref<Map<number, TelemetryFrame>>(new Map());
  const lastTelemetry = ref<TelemetryFrame | null>(null);
  let videoFrameCallbackId: number | null = null;
  // 增量索引：实时推流每帧 push 一条，只处理新增项，避免每帧重建整张 Map
  let indexedCount = 0;

  watch(telemetryData, (data) => {
    const map = telemetryIndex.value;
    if (data.length < indexedCount) {
      map.clear();
      indexedCount = 0;
    }
    for (let i = indexedCount; i < data.length; i += 1) {
      const item = data[i];
      if (item && Number.isFinite(item.frameId)) map.set(item.frameId, item);
    }
    indexedCount = data.length;
  }, { deep: true, immediate: true });

  // 帧号精确匹配失败时，回溯最近的一帧遥测（SRT 常按固定间隔采样或与视频差 1 帧）
  const findNearestTelemetry = (frameId: number): TelemetryFrame | null => {
    const index = telemetryIndex.value;
    const exact = index.get(frameId);
    if (exact) return exact;
    // 最多回溯 60 帧（约 2 秒），避免用到相差过远的坐标
    for (let offset = 1; offset <= 60; offset += 1) {
      const candidate = index.get(frameId - offset);
      if (candidate) return candidate;
    }
    return lastTelemetry.value;
  };

  // 核心同步函数：由 requestVideoFrameCallback 驱动
  const onVideoFrameUpdate = (_now: number, metadata: VideoFrameCallbackMetadata) => {
    videoFrameCallbackId = null;
    // 暂停检测时不更新目标数据，但仍继续递归监听（保持帧号同步）
    const isPaused = pausedRef?.value ?? false;

    const exposed = videoComponentRef.value?.videoElement as any;
    const videoEl: HTMLVideoElement | null = exposed?.value ?? exposed ?? null;

    // 根据视频播放时间精确计算当前帧号
    const fps = fpsRef.value || 30;
    const frameId = Math.floor(metadata.mediaTime * fps);
    currentFrameId.value = frameId;

    if (videoEl && !videoEl.paused && !videoEl.ended) {
      scheduleNextVideoFrame(videoEl);
    }

    if (isPaused) return; // 暂停时只更新帧号，不更新遥测和目标数据

    // --- 数据检索闭环 ---
    // 无论是实时推来的(存入ref了)还是历史API拉取的，都从这里找。
    // SRT 帧号与视频帧号常有 1 帧偏差或按固定间隔采样，精确匹配失败时
    // 回溯最近的一帧遥测，避免 currentTelemetry 长期为 null 导致热力点全被过滤。
    const telemetry = findNearestTelemetry(frameId);
    currentTelemetry.value = telemetry || null;
    if (telemetry) {
      lastTelemetry.value = telemetry;
    }
    currentTargets.value = trackingData.value[frameId] || [];
  };

  // 暂停时停止帧同步回调，恢复时重新启动
  watch(() => pausedRef?.value, (paused) => {
    if (paused) {
      // 不再递归注册，回调自然停止
    }
  });

  const scheduleNextVideoFrame = (videoEl: HTMLVideoElement) => {
    if (!('requestVideoFrameCallback' in videoEl) || videoFrameCallbackId !== null) return;
    videoFrameCallbackId = videoEl.requestVideoFrameCallback(onVideoFrameUpdate);
  };

  const startSync = () => {
    const exposed = videoComponentRef.value?.videoElement as any;
    const videoEl: HTMLVideoElement | null = exposed?.value ?? exposed ?? null;
    if (videoEl) {
      scheduleNextVideoFrame(videoEl);
    }
  };

  return {
    currentFrameId,
    currentTelemetry,
    currentTargets,
    startSync
  };
}
