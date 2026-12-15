import * as THREE from 'three'

export type LightingPreset = 'noon' | 'sunset' | 'dawn'
export type TourPreset = 'off' | 'orbit' | 'lowpass' | 'pavilion'
export type WindPattern = 'wave' | 'classic' | 'turbulent' | 'ripple'

export interface DynamicFXState {
  windPattern: WindPattern
  windStrength: number   // 0..1.5 (default 0.85)
  windAngle: number      // 0..360 度 (default 30)
  season: number         // 0=初夏青绿, 0.5=9月盛花粉紫(原色), 1=深秋金黄
  lighting: LightingPreset
  particles: boolean
  tour: TourPreset
}

export interface SkyLightingUniforms {
  haze: THREE.Color
  blue: THREE.Color
  sunDir: THREE.Vector3
  sunTint: THREE.Color
  cloudDark: THREE.Color
  cloudLight: THREE.Color
  splatTint: THREE.Color
}

export function getLightingPalette(preset: LightingPreset): SkyLightingUniforms {
  if (preset === 'sunset') {
    return {
      haze: new THREE.Color(0.98, 0.52, 0.42),
      blue: new THREE.Color(0.26, 0.18, 0.48),
      sunDir: new THREE.Vector3(-0.78, 0.13, 0.61).normalize(),
      sunTint: new THREE.Color(1.0, 0.62, 0.34),
      cloudDark: new THREE.Color(0.58, 0.34, 0.46),
      cloudLight: new THREE.Color(1.0, 0.72, 0.48),
      splatTint: new THREE.Color(1.18, 0.86, 0.80),
    }
  }
  if (preset === 'dawn') {
    return {
      haze: new THREE.Color(0.80, 0.86, 0.98),
      blue: new THREE.Color(0.22, 0.44, 0.78),
      sunDir: new THREE.Vector3(0.72, 0.20, 0.66).normalize(),
      sunTint: new THREE.Color(0.94, 0.96, 1.0),
      cloudDark: new THREE.Color(0.60, 0.68, 0.84),
      cloudLight: new THREE.Color(0.96, 0.96, 1.0),
      splatTint: new THREE.Color(0.88, 0.95, 1.14),
    }
  }
  return {
    haze: new THREE.Color(0.71, 0.83, 0.89),
    blue: new THREE.Color(0.20, 0.49, 0.74),
    sunDir: new THREE.Vector3(-0.54, 0.30, 0.79).normalize(),
    sunTint: new THREE.Color(1.0, 0.98, 0.88),
    cloudDark: new THREE.Color(0.64, 0.72, 0.80),
    cloudLight: new THREE.Color(1.0, 0.98, 0.91),
    splatTint: new THREE.Color(1.0, 1.0, 1.0),
  }
}

/**
 * 注入 3DGS 材质的 GPU 多模式风场（整齐大波浪 / 自然阵风 / 柔波微澜 + 360° 风向 + 强度）
 * + 贴身建筑静态禁区 + 花期四季演替 + 晨昏光影
 */
export function createSplatDynamicFX() {
  const uniforms = {
    uFxTime: { value: 0 },
    uWindStrength: { value: 0.85 },
    uWindDir: { value: new THREE.Vector2(Math.cos(Math.PI / 6), Math.sin(Math.PI / 6)) },
    uWindMode: { value: 0 }, // 0=整齐大波浪, 1=自然阵风, 2=柔波微澜
    uSeason: { value: 0.5 },
    uLightTint: { value: new THREE.Color(1, 1, 1) },
  }
  let installed = false

  return {
    uniforms,
    install(material: THREE.ShaderMaterial) {
      if (installed) return
      const anchor = 'vec2 basisVector1 = eigenVector1 * splatScale'
      const commonAnchor = '#include <common>'
      if (!material.vertexShader.includes(anchor) || !material.vertexShader.includes(commonAnchor)) return

      material.uniforms.uFxTime = uniforms.uFxTime
      material.uniforms.uWindStrength = uniforms.uWindStrength
      material.uniforms.uWindDir = uniforms.uWindDir
      material.uniforms.uWindMode = uniforms.uWindMode
      material.uniforms.uSeason = uniforms.uSeason
      material.uniforms.uLightTint = uniforms.uLightTint

      const header = /* glsl */ `
        uniform float uFxTime;
        uniform float uWindStrength;
        uniform vec2 uWindDir;
        uniform float uWindMode;
        uniform float uSeason;
        uniform vec3 uLightTint;

        float fxHash(vec2 p) {
          vec3 p3 = fract(vec3(p.xyx) * 0.1031);
          p3 += dot(p3, p3.yzx + 33.33);
          return fract((p3.x + p3.y) * p3.z);
        }
        float fxNoise(vec2 p) {
          vec2 i = floor(p);
          vec2 f = fract(p);
          f = f * f * (3.0 - 2.0 * f);
          return mix(
            mix(fxHash(i), fxHash(i + vec2(1.0, 0.0)), f.x),
            mix(fxHash(i + vec2(0.0, 1.0)), fxHash(i + vec2(1.0, 1.0)), f.x),
            f.y
          );
        }
      `

      const injection = /* glsl */ `
        {
          vec3 worldPos = (modelMatrix * vec4(splatCenter, 1.0)).xyz;
          vec3 col = vColor.rgb;
          float maxC = max(col.r, max(col.g, col.b));
          float minC = min(col.r, min(col.g, col.b));
          float sat = (maxC - minC) / max(maxC, 0.001);

          // 1. 实测粉黛花海精准色域（中位 RGB=[0.86,0.80,0.70]）：
          // 扩大木椅/暖木色/红步道静态保护范围（提高 B 下限至 0.42~0.56、收紧 R-B 上限至 0.14~0.24），椅子及其边缘彻底静止
          float warmPinkR = smoothstep(0.020, 0.068, col.r - col.g);
          float notWoodOrRed = 1.0 - smoothstep(0.14, 0.24, col.r - col.b);
          float softBlue = smoothstep(0.42, 0.56, col.b);
          float brightPink = smoothstep(0.52, 0.68, maxC) * smoothstep(0.06, 0.15, sat);

          // 2. 进一步缩小亭子/建筑边界（仅锁最内侧建筑核心 x < -14.5m），亭子旁低矮花海充分释放
          float heightBand = smoothstep(-0.35, 0.05, worldPos.y) * (1.0 - smoothstep(1.50, 1.90, worldPos.y));
          float inWestBuildingX = 1.0 - smoothstep(-15.5, -13.5, worldPos.x);
          float inWestBuildingZ = smoothstep(-12.0, -10.5, worldPos.z) * (1.0 - smoothstep(12.5, 14.0, worldPos.z));
          float awayFromBuilding = 1.0 - clamp(inWestBuildingX * inWestBuildingZ, 0.0, 1.0);
          float insideField = 1.0 - smoothstep(35.0, 39.0, length(worldPos.xz));

          float seasonMask = clamp(warmPinkR * notWoodOrRed * softBlue * brightPink * heightBand, 0.0, 1.0);
          float windMask = clamp(seasonMask * awayFromBuilding * insideField, 0.0, 1.0);

          // 3. 可选三种风场波浪类型 + 360° 任意风向 + 可调强度
          if (uWindStrength > 0.001 && windMask > 0.01) {
            vec2 dir = normalize(uWindDir);
            vec2 perp = vec2(-dir.y, dir.x);
            float along = dot(worldPos.xz, dir);
            float across = dot(worldPos.xz, perp);
            float distScale = clamp(16.0 / max(2.5, -viewCenter.z), 0.38, 1.75);

            float sway = 0.0;
            float shimmer = 0.0;

            if (uWindMode < 0.5) {
              // 模式 0：整齐大波浪（成片舒展推进的大海浪）
              float mainWave = sin(along * 0.32 - uFxTime * 2.65);
              float subWave = cos(along * 0.56 + across * 0.14 - uFxTime * 3.6);
              float env = 0.72 + 0.28 * sin(along * 0.11 - uFxTime * 0.85);
              sway = (mainWave * 0.82 + subWave * 0.18) * env;
              shimmer = mainWave * env * 0.11;
            } else if (uWindMode < 1.5) {
              // 模式 1：经典原版浪（最初版本紧凑有节奏感的斜向交叉花浪）
              float gustWave = sin(along * 0.22 + across * 0.12 - uFxTime * 2.8);
              float subWave = cos(along * 0.44 - across * 0.26 - uFxTime * 4.1);
              float env = 0.55 + 0.45 * sin(along * 0.09 - uFxTime * 1.1);
              sway = (gustWave * 0.72 + subWave * 0.28) * env * 1.12;
              shimmer = gustWave * env * 0.09;
            } else if (uWindMode < 2.5) {
              // 模式 2：自然阵风（不规则多向湍流团块）
              vec2 flowUv = vec2(along, across) * 0.12;
              vec2 warp = vec2(
                fxNoise(flowUv * 1.4 - vec2(uFxTime * 0.28, 0.1)),
                fxNoise(flowUv * 1.4 - vec2(uFxTime * 0.22, -0.2) + 13.7)
              );
              float patchVal = fxNoise(flowUv * 1.9 + warp * 1.3 - vec2(uFxTime * 0.95, 0.0));
              float eddy = fxNoise(flowUv * 4.5 - warp * 1.8 - vec2(uFxTime * 1.4, 0.3));
              sway = (patchVal - 0.44) * 1.55 + (eddy - 0.5) * 0.65;
              shimmer = (patchVal - 0.5) * 0.15;
            } else {
              // 模式 3：柔波微澜（细密轻柔、高频舒缓的多重涟漪）
              float r1 = sin(along * 0.78 + across * 0.22 - uFxTime * 3.2);
              float r2 = sin(along * 1.15 - across * 0.38 - uFxTime * 4.1);
              sway = (r1 * 0.60 + r2 * 0.40) * 0.68;
              shimmer = r1 * 0.07;
            }

            float amp = sway * uWindStrength * windMask;
            ndcCenter.x += amp * dir.x * 0.030 * distScale;
            ndcCenter.y += (amp * 0.013 + amp * dir.y * 0.008) * distScale;
            vColor.rgb *= (1.0 + shimmer * uWindStrength * windMask);
          }

          // 4. 花期生长 / 四季演变预测
          if (abs(uSeason - 0.5) > 0.005 && seasonMask > 0.01) {
            float luma = dot(col, vec3(0.299, 0.587, 0.114));
            if (uSeason < 0.5) {
              float t = clamp((0.5 - uSeason) * 2.0, 0.0, 1.0);
              vec3 summerGreen = vec3(luma * 0.62, luma * 1.12, luma * 0.56);
              vColor.rgb = mix(vColor.rgb, summerGreen, t * seasonMask * 0.92);
            } else {
              float t = clamp((uSeason - 0.5) * 2.0, 0.0, 1.0);
              vec3 autumnGold = vec3(luma * 1.18, luma * 0.96, luma * 0.50);
              vColor.rgb = mix(vColor.rgb, autumnGold, t * seasonMask * 0.92);
            }
          }

          // 5. 晨昏光影氛围染色
          vColor.rgb = clamp(vColor.rgb * uLightTint, 0.0, 1.0);
        }
        ${anchor}
      `

      material.vertexShader = material.vertexShader
        .replace(commonAnchor, commonAnchor + '\n' + header)
        .replace(anchor, injection)
      material.needsUpdate = true
      installed = true
    },
    update(timeSeconds: number, state: DynamicFXState) {
      uniforms.uFxTime.value = timeSeconds
      uniforms.uWindStrength.value = state.windStrength
      const rad = (state.windAngle * Math.PI) / 180
      uniforms.uWindDir.value.set(Math.cos(rad), Math.sin(rad))
      uniforms.uWindMode.value =
        state.windPattern === 'wave' ? 0
          : state.windPattern === 'classic' ? 1
            : state.windPattern === 'turbulent' ? 2
              : 3
      uniforms.uSeason.value = state.season
      const pal = getLightingPalette(state.lighting)
      uniforms.uLightTint.value.lerp(pal.splatTint, 0.12)
    },
  }
}

/**
 * 轻盈飘散的粉色花絮 / 光尘粒子（联动风向与风力强度）
 */
export function createPetalParticles(scene: THREE.Scene) {
  const count = 320
  const positions = new Float32Array(count * 3)
  const phases = new Float32Array(count)
  for (let i = 0; i < count; i++) {
    positions[i * 3 + 0] = (Math.random() - 0.5) * 56
    positions[i * 3 + 1] = 0.6 + Math.random() * 9.0
    positions[i * 3 + 2] = (Math.random() - 0.5) * 56
    phases[i] = Math.random() * Math.PI * 2
  }
  const geometry = new THREE.BufferGeometry()
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3))
  geometry.setAttribute('aPhase', new THREE.BufferAttribute(phases, 1))

  const material = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: {
      uTime: { value: 0 },
      uWind: { value: 0.85 },
      uWindDir: { value: new THREE.Vector2(Math.cos(Math.PI / 6), Math.sin(Math.PI / 6)) },
      uColor: { value: new THREE.Color('#ffd0e6') },
    },
    vertexShader: /* glsl */ `
      attribute float aPhase;
      uniform float uTime;
      uniform float uWind;
      uniform vec2 uWindDir;
      varying float vAlpha;
      void main() {
        vec3 p = position;
        float speed = 0.5 + uWind * 1.6;
        p.x = mod(p.x + uTime * speed * uWindDir.x + sin(uTime * 0.8 + aPhase) * 1.4 + 28.0, 56.0) - 28.0;
        p.y = mod(p.y + sin(uTime * 1.1 + aPhase * 2.1) * 0.55 - uTime * 0.14, 9.0) + 0.5;
        p.z = mod(p.z + uTime * speed * uWindDir.y + cos(uTime * 0.6 + aPhase) * 1.4 + 28.0, 56.0) - 28.0;
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_PointSize = clamp(28.0 / max(1.0, -mv.z), 2.5, 8.0);
        vAlpha = (0.40 + 0.35 * sin(uTime * 1.6 + aPhase)) * smoothstep(45.0, 8.0, -mv.z);
        gl_Position = projectionMatrix * mv;
      }
    `,
    fragmentShader: /* glsl */ `
      uniform vec3 uColor;
      varying float vAlpha;
      void main() {
        float d = length(gl_PointCoord - vec2(0.5));
        float soft = smoothstep(0.5, 0.08, d);
        gl_FragColor = vec4(uColor, soft * vAlpha * 0.78);
      }
    `,
  })

  const points = new THREE.Points(geometry, material)
  points.frustumCulled = false
  points.renderOrder = 5
  scene.add(points)

  return {
    update(timeSeconds: number, state: DynamicFXState) {
      points.visible = state.particles
      if (!state.particles) return
      material.uniforms.uTime!.value = timeSeconds
      material.uniforms.uWind!.value = state.windStrength
      const rad = (state.windAngle * Math.PI) / 180
      material.uniforms.uWindDir!.value.set(Math.cos(rad), Math.sin(rad))
      if (state.season < 0.35) {
        material.uniforms.uColor!.value.set('#d8ffcf')
      } else if (state.season > 0.65) {
        material.uniforms.uColor!.value.set('#ffe4a3')
      } else {
        material.uniforms.uColor!.value.set('#ffd0e6')
      }
    },
    dispose() {
      scene.remove(points)
      geometry.dispose()
      material.dispose()
    },
  }
}

/**
 * 电影级自动巡航运镜计算
 */
export function evaluateTourCamera(
  preset: TourPreset,
  elapsed: number,
  groundAt: (x: number, z: number) => number,
): { x: number; y: number; z: number; yaw: number; pitch: number } | null {
  if (preset === 'off') return null

  let x = 0
  let y = 10
  let z = 18
  let tx = 0
  let ty = 0.8
  let tz = 0

  if (preset === 'orbit') {
    const angle = elapsed * 0.16
    const radius = 21.0 + Math.sin(elapsed * 0.25) * 3.0
    x = Math.sin(angle) * radius
    z = Math.cos(angle) * radius
    y = groundAt(x, z) + 9.5 + Math.sin(elapsed * 0.32) * 1.8
    tx = 0
    ty = groundAt(0, 0) + 0.6
    tz = 0
  } else if (preset === 'lowpass') {
    const t = elapsed * 0.22
    x = Math.sin(t) * 16.0
    z = Math.sin(t * 2.0) * 9.5
    y = groundAt(x, z) + 2.4 + Math.sin(t * 1.5) * 0.45
    const tNext = t + 0.18
    tx = Math.sin(tNext) * 16.0
    tz = Math.sin(tNext * 2.0) * 9.5
    ty = groundAt(tx, tz) + 1.35
  } else if (preset === 'pavilion') {
    const cx = -11.0
    const cz = -10.0
    const angle = elapsed * 0.24 + 0.6
    const radius = 11.5
    x = cx + Math.sin(angle) * radius
    z = cz + Math.cos(angle) * radius
    y = groundAt(x, z) + 4.8 + Math.sin(elapsed * 0.4) * 0.8
    tx = cx
    ty = groundAt(cx, cz) + 2.0
    tz = cz
  }

  const dx = tx - x
  const dy = ty - y
  const dz = tz - z
  const horiz = Math.max(0.001, Math.hypot(dx, dz))
  const yaw = Math.atan2(-dx, -dz)
  const pitch = Math.atan2(dy, horiz)
  return { x, y, z, yaw, pitch }
}
