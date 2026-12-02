import { onUnmounted, ref, type Ref, watch } from 'vue';
import type { TelemetryFrame, TrackTarget } from '../types/patrol';

interface VideoPlayerInstance {
  videoElement: HTMLVideoElement | null;
}

export function useVideoGISLink(
  videoComponentRef: Ref<VideoPlayerInstance | null>,
  telemetryData: Ref<TelemetryFrame[]>,
  trackingData: Ref<Record<number, TrackTarget[]>>,
  fpsRef: Ref<number>,
  pausedRef: Ref<boolean>,
) {
  const currentFrameId = ref(0);
  const currentTelemetry = ref<TelemetryFrame | null>(null);
  const currentTargets = ref<TrackTarget[]>([]);
  const telemetryIndex = new Map<number, TelemetryFrame>();
  let indexedCount = 0;
  let callbackVideo: HTMLVideoElement | null = null;
  let videoFrameCallbackId: number | null = null;

  watch([telemetryData, () => telemetryData.value.length], ([data], [previous]) => {
    if (data !== previous || data.length < indexedCount) {
      telemetryIndex.clear();
      indexedCount = 0;
    }
    for (let index = indexedCount; index < data.length; index += 1) {
      const item = data[index];
      if (Number.isFinite(item.frameId)) telemetryIndex.set(item.frameId, item);
    }
    indexedCount = data.length;
  }, { flush: 'sync', immediate: true });

  function findNearestTelemetry(frameId: number) {
    // DJI captions can lag behind the video or be sampled at wider intervals.
    for (let offset = 0; offset <= 60; offset += 1) {
      const candidate = telemetryIndex.get(frameId - offset);
      if (candidate) return candidate;
    }
    return null;
  }

  function syncCurrentFrame(mediaTime = videoComponentRef.value?.videoElement?.currentTime ?? 0) {
    // The detector numbers frames from 1, while the video starts at time 0.
    const frameId = Math.floor(mediaTime * (fpsRef.value || 30) + 1e-4) + 1;
    currentFrameId.value = frameId;
    if (pausedRef.value) return;
    currentTelemetry.value = findNearestTelemetry(frameId);
    currentTargets.value = trackingData.value[frameId] ?? [];
  }

  function startSync() {
    const video = videoComponentRef.value?.videoElement;
    if (!video || typeof video.requestVideoFrameCallback !== 'function' || videoFrameCallbackId !== null) return;
    callbackVideo = video;
    videoFrameCallbackId = video.requestVideoFrameCallback((_now, metadata) => {
      videoFrameCallbackId = null;
      if (video !== videoComponentRef.value?.videoElement) return;
      syncCurrentFrame(metadata.mediaTime);
      if (!video.paused && !video.ended) startSync();
    });
  }

  function stopSync() {
    if (videoFrameCallbackId !== null) callbackVideo?.cancelVideoFrameCallback(videoFrameCallbackId);
    videoFrameCallbackId = null;
    callbackVideo = null;
  }

  function syncOnTimeUpdate() {
    const video = videoComponentRef.value?.videoElement;
    if (video && typeof video.requestVideoFrameCallback !== 'function') syncCurrentFrame(video.currentTime);
  }

  onUnmounted(stopSync);
  return { currentFrameId, currentTelemetry, currentTargets, syncCurrentFrame, syncOnTimeUpdate, startSync, stopSync };
}
