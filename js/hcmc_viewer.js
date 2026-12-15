/* ============================================================================
 * TP.HCM 3D Digital Twin — Studio v7.0 High-Detail Smooth 60/120Hz Viewer
 * Three.js r128 | Adaptive Resolution & Frame-Budget Streamer | 3-LOD Trees
 * Coarse Texel-Snapped Shadows | Non-Destructive Cutouts | Tactile Physics
 * ============================================================================ */
(function () {
  'use strict';

  const container = document.getElementById('viewport-container');
  const subtitleEl = document.getElementById('subtitle-status');
  const fpsBadge = document.getElementById('fps-badge');
  const perfDot = document.getElementById('perf-dot');
  const qualityPillLabel = document.getElementById('quality-pill-label');
  const perfDprReadout = document.getElementById('perf-dpr-readout');
  const labelsOverlay = document.getElementById('labels-overlay');
  const deviceBadge = document.getElementById('device-badge');
  const hudHintEl = document.getElementById('hud-hint-primary');
  const focusPing = document.getElementById('focus-ping');
  const controlPanel = document.getElementById('control-panel');
  const togglePanelBtn = document.getElementById('toggle-panel-btn');
  const minimapCard = document.getElementById('minimap-card');
  const minimapFab = document.getElementById('minimap-fab');
  const minimapFabCount = document.getElementById('minimap-fab-count');
  const streamProgressWrap = document.getElementById('stream-progress-wrap');
  const streamProgressBar = document.getElementById('stream-progress-bar');
  const streamProgressText = document.getElementById('stream-progress-text');
  const compassNeedle = document.getElementById('compass-needle');
  const tiltToggleLabel = document.getElementById('tilt-toggle-label');
  const shadowResLabel = document.getElementById('shadow-res-label');
  let qaPaused = false;

  // ==================== 1. AUTO DEVICE & INPUT DETECTION ====================
  const deviceProfile = {
    type: 'desktop',   // 'mobile' | 'tablet' | 'desktop'
    input: 'mouse',    // 'touch' | 'hybrid' | 'mouse'
    isMobile: false,
    isTouch: false,
  };

  function detectDeviceProfile() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    const shortSide = Math.min(w, h);
    const coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
    const fine = window.matchMedia && window.matchMedia('(any-pointer: fine)').matches;
    const touchPts = navigator.maxTouchPoints || 0;
    const hasTouch = coarse || touchPts > 0 || ('ontouchstart' in window);

    if (shortSide < 540 || w < 768) {
      deviceProfile.type = 'mobile';
    } else if ((hasTouch && w <= 1180) || (w >= 768 && w <= 1024)) {
      deviceProfile.type = 'tablet';
    } else {
      deviceProfile.type = 'desktop';
    }

    deviceProfile.isMobile = deviceProfile.type === 'mobile';
    deviceProfile.isTouch = hasTouch;
    deviceProfile.input = hasTouch ? (fine ? 'hybrid' : 'touch') : 'mouse';

    const root = document.documentElement;
    root.setAttribute('data-device', deviceProfile.type);
    root.setAttribute('data-input', deviceProfile.input);

    if (deviceBadge) {
      if (deviceProfile.type === 'mobile') deviceBadge.textContent = 'Mobile';
      else if (deviceProfile.type === 'tablet') deviceBadge.textContent = 'Tablet';
      else if (deviceProfile.input === 'hybrid') deviceBadge.textContent = 'Cảm ứng';
      else deviceBadge.textContent = 'PC';
    }

    if (hudHintEl) {
      if (deviceProfile.input === 'touch') {
        hudHintEl.textContent = '1 ngón: Xoay · 2 ngón: Trượt & Zoom · Chạm đúp: Bay tới';
      } else if (deviceProfile.input === 'hybrid') {
        hudHintEl.textContent = 'Cảm ứng 1-2 ngón hoặc Chuột · Nhấp đúp: Bay tới · WASD';
      } else {
        hudHintEl.textContent = 'Kéo trái: Xoay · Kéo phải: Trượt · Cuộn: Zoom · Nhấp đúp: Bay tới';
      }
    }
  }
  detectDeviceProfile();

  // ==================== 2. HIGH-DETAIL ADAPTIVE WEBGL RENDERER ====================
  const qualityState = {
    tier: 'auto', // 'auto' | 'ultra' | 'balanced' | 'mobile'
    adaptiveDpr: true,
    appliedDpr: 1,
    lastDprChangeAt: 0,
    emaFrameMs: 16.6,
    isInteracting: false,
    interactiveSettleMs: 180,
    adaptiveLodScale: 1.0,
  };

  function getTargetBaseDpr() {
    const nativeDpr = window.devicePixelRatio || 1;
    if (qualityState.tier === 'mobile') return 1.0;
    if (qualityState.tier === 'balanced') return Math.min(nativeDpr, 1.5);
    if (qualityState.tier === 'ultra') return Math.min(nativeDpr, 2.0);
    return deviceProfile.isMobile ? Math.min(nativeDpr, 1.5) : Math.min(nativeDpr, 2.0);
  }

  function getInteractiveDpr(baseDpr) {
    if (!qualityState.adaptiveDpr) return baseDpr;
    if (qualityState.tier === 'mobile' || (qualityState.tier === 'auto' && deviceProfile.isMobile)) {
      return Math.min(baseDpr, 0.70);
    }
    if (qualityState.tier === 'ultra') {
      return Math.min(1.05, Math.max(0.78, baseDpr * 0.62));
    }
    return Math.min(0.95, Math.max(0.72, baseDpr * 0.65));
  }

  function freezeStaticObject(obj) {
    if (!obj) return;
    obj.updateMatrix();
    obj.matrixAutoUpdate = false;
  }

  function freezeStaticHierarchy(root) {
    if (!root) return;
    root.updateMatrixWorld(true);
    root.traverse(o => {
      o.updateMatrix();
      o.matrixAutoUpdate = false;
    });
  }

  function getAdaptiveLodScale() {
    if (qaPaused) {
      qualityState.adaptiveLodScale = 1.0;
      return 1.0;
    }
    const ema = qualityState.emaFrameMs || 16.6;
    let scale = 1.0;
    if (ema > 120) scale = 0.45;
    else if (ema > 60) scale = 0.60;
    else if (ema > 34) scale = 0.78;
    else if (ema > 22) scale = 0.90;
    if (qualityState.isInteracting) {
      scale = Math.min(scale, 0.72);
    }
    qualityState.adaptiveLodScale = scale;
    return scale;
  }

  const renderer = new THREE.WebGLRenderer({
    antialias: true,
    preserveDrawingBuffer: false,
    powerPreference: 'high-performance',
    stencil: false,
  });
  qualityState.appliedDpr = getTargetBaseDpr();
  renderer.setPixelRatio(qualityState.appliedDpr);
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.outputEncoding = THREE.sRGBEncoding;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.95;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.shadowMap.autoUpdate = false;
  renderer.shadowMap.needsUpdate = true;
  container.appendChild(renderer.domElement);

  function setRendererDprIfNeeded(nextDpr, force) {
    const clamped = Math.max(0.68, Math.min(2.0, nextDpr));
    if (!force && Math.abs(clamped - qualityState.appliedDpr) < 0.06) return;
    const now = performance.now();
    if (!force && now - qualityState.lastDprChangeAt < 180) return;
    if (Math.abs(clamped - qualityState.appliedDpr) < 0.01) return;
    qualityState.appliedDpr = clamped;
    qualityState.lastDprChangeAt = now;
    renderer.setPixelRatio(clamped);
    if (perfDprReadout) perfDprReadout.textContent = `DPR ${clamped.toFixed(2)}×`;
  }
  if (perfDprReadout) perfDprReadout.textContent = `DPR ${qualityState.appliedDpr.toFixed(2)}×`;

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xdca87c);
  scene.fog = new THREE.FogExp2(0xdca87c, 0.000132);

  const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 2.5, 45000);

  // Studio Lighting (Full 2048x2048 Soft Shadows + Coarse Texel-Snapped Grid -> Zero Shadow Swimming!)
  const hemiLight = new THREE.HemisphereLight(0xe0f2fe, 0x4b5563, 0.78);
  scene.add(hemiLight);

  const sunLight = new THREE.DirectionalLight(0xffedd5, 1.72);
  sunLight.castShadow = true;
  const initShadowRes = deviceProfile.isMobile ? 1024 : 2048;
  sunLight.shadow.mapSize.set(initShadowRes, initShadowRes);
  if (shadowResLabel) shadowResLabel.textContent = `Bóng đổ thực ${initShadowRes}px`;
  sunLight.shadow.camera.near = 200;
  sunLight.shadow.camera.far = 5600;
  sunLight.shadow.bias = -0.00055;
  sunLight.shadow.normalBias = 0.42;
  let shadowHalfExtent = 3200;
  sunLight.shadow.camera.left = -shadowHalfExtent;
  sunLight.shadow.camera.right = shadowHalfExtent;
  sunLight.shadow.camera.top = shadowHalfExtent;
  sunLight.shadow.camera.bottom = -shadowHalfExtent;
  scene.add(sunLight);
  scene.add(sunLight.target);

  let sunDirOffset = new THREE.Vector3(1800, 1800, 1100);
  let lastShadowSnapX = Infinity;
  let lastShadowSnapZ = Infinity;
  let lastShadowUpdateAt = 0;
  let shadowPendingSettle = false;
  let isShadowFrozen = false;
  const _shadowForward = new THREE.Vector3();
  const _shadowRight = new THREE.Vector3();
  const _shadowUp = new THREE.Vector3();
  const _shadowWorldUp = new THREE.Vector3(0, 1, 0);

  function markShadowDirty(immediate) {
    if ((immediate && !qualityState.isInteracting) || qaPaused) {
      renderer.shadowMap.needsUpdate = true;
      lastShadowUpdateAt = performance.now();
      shadowPendingSettle = false;
    } else {
      shadowPendingSettle = true;
    }
  }

  function updateSmartSunShadow(force, isMoving) {
    // Dong bang cap nhat bong khi dang Orbit/Pan/Zoom de giu FPS muot, tu khoi phuc sau ~180ms dung tay
    if (isMoving && !force && !qaPaused) {
      isShadowFrozen = true;
      shadowPendingSettle = true;
      return;
    }
    isShadowFrozen = false;

    // Dynamic Shadow Frustum Tightening (~3x sharper close-up shadows) + Coarse Texel Snapping (Zero Swimming!)
    const targetExtent = camState.dist < 1300 ? 1150 : (camState.dist < 2400 ? 2100 : 3200);
    let extentChanged = false;
    if (Math.abs(targetExtent - shadowHalfExtent) > 400 && (force || qaPaused || !isMoving)) {
      shadowHalfExtent = targetExtent;
      sunLight.shadow.camera.left = -shadowHalfExtent;
      sunLight.shadow.camera.right = shadowHalfExtent;
      sunLight.shadow.camera.top = shadowHalfExtent;
      sunLight.shadow.camera.bottom = -shadowHalfExtent;
      sunLight.shadow.camera.updateProjectionMatrix();
      extentChanged = true;
    }
    sunLight.shadow.normalBias = shadowHalfExtent < 1500 ? 0.38 : 0.65;

    const mapRes = Math.max(512, sunLight.shadow.mapSize.width || 2048);
    const texelSize = (shadowHalfExtent * 2) / mapRes;
    const coarseStep = texelSize * 32;

    _shadowForward.copy(sunDirOffset).normalize();
    _shadowRight.crossVectors(_shadowWorldUp, _shadowForward).normalize();
    if (_shadowRight.lengthSq() < 0.001) _shadowRight.set(1, 0, 0);
    _shadowUp.crossVectors(_shadowForward, _shadowRight).normalize();

    const projR = Math.round(camState.target.dot(_shadowRight) / coarseStep) * coarseStep;
    const projU = Math.round(camState.target.dot(_shadowUp) / coarseStep) * coarseStep;
    const snapX = _shadowRight.x * projR + _shadowUp.x * projU;
    const snapY = _shadowRight.y * projR + _shadowUp.y * projU;
    const snapZ = _shadowRight.z * projR + _shadowUp.z * projU;

    const movedGrid = Math.abs(snapX - lastShadowSnapX) > 0.5 || Math.abs(snapZ - lastShadowSnapZ) > 0.5;
    const now = performance.now();
    const canRefreshNow = force || qaPaused || (!isMoving && (movedGrid || shadowPendingSettle));

    if (canRefreshNow && (force || movedGrid || shadowPendingSettle || extentChanged)) {
      lastShadowSnapX = snapX;
      lastShadowSnapZ = snapZ;
      sunLight.target.position.set(snapX, snapY, snapZ);
      sunLight.position.set(snapX + sunDirOffset.x, snapY + sunDirOffset.y, snapZ + sunDirOffset.z);
      sunLight.target.updateMatrixWorld();
      renderer.shadowMap.needsUpdate = true;
      lastShadowUpdateAt = now;
      shadowPendingSettle = false;
    } else if (movedGrid) {
      shadowPendingSettle = true;
    }
  }

  // Layer groups
  const groups = {
    terrain: new THREE.Group(),
    water: new THREE.Group(),
    roads: new THREE.Group(),
    trafficDetail: new THREE.Group(),
    buildings: new THREE.Group(),
    trees: new THREE.Group(),
    satFloor: new THREE.Group(),
    grid: new THREE.Group(),
  };
  Object.values(groups).forEach(g => {
    g.updateMatrix();
    g.matrixAutoUpdate = false;
    scene.add(g);
  });

  const layerVisible = {
    terrain: true,
    water: true,
    roads: true,
    trafficDetail: true,
    buildings: true,
    trees: true,
    satFloor: true,
    grid: false,
    labels: true,
  };
  groups.grid.visible = false;

  // ==================== 3. BUTTER-SMOOTH INERTIAL CAMERA RIG + FLICK MOMENTUM ====================
  const camState = {
    target: new THREE.Vector3(350, 14, 300),
    goalTarget: new THREE.Vector3(350, 14, 300),
    yaw: -0.68,
    goalYaw: -0.68,
    pitch: 0.46,
    goalPitch: 0.46,
    dist: 1900,
    goalDist: 1900,
    flyAnim: null,
    dampingStrength: 11.5,
    velYaw: 0,
    velPitch: 0,
    velPanX: 0,
    velPanZ: 0,
  };

  let lastInputAt = 0;
  let lastMotionAt = 0;
  let lastInteractMotionAt = 0;
  let isPointerDragging = false;
  let lastCompassDeg = NaN;
  let lastIs2D = false;

  let interactSettleTimer = null;

  function noteUserInput(enterInteractive = false) {
    const now = performance.now();
    lastInputAt = now;
    lastMotionAt = now;
    lastInteractMotionAt = now;
    if (enterInteractive && !qaPaused) setInteractiveState(true);
    clearTimeout(interactSettleTimer);
    interactSettleTimer = setTimeout(() => {
      if (!qaPaused && !isPointerDragging && (performance.now() - lastInputAt >= qualityState.interactiveSettleMs - 5)) {
        setInteractiveState(false);
      }
    }, qualityState.interactiveSettleMs + 5);
  }

  function isUserActivelyDragging() {
    return !qaPaused && (isPointerDragging || (performance.now() - lastInputAt < qualityState.interactiveSettleMs));
  }

  function setInteractiveState(active) {
    const next = Boolean(active) && !qaPaused;
    if (next === qualityState.isInteracting) return;
    qualityState.isInteracting = next;
    document.body.classList.toggle('is-interacting', next);
    const baseDpr = getTargetBaseDpr();
    if (next) {
      isShadowFrozen = true;
      setRendererDprIfNeeded(getInteractiveDpr(baseDpr), true);
    } else {
      isShadowFrozen = false;
      setRendererDprIfNeeded(baseDpr, true);
      if (shadowPendingSettle) {
        updateSmartSunShadow(true, false);
      }
      lastLabelCamKey = '';
      pumpTileQueue();
      pumpMicroblockQueue();
      pumpTrafficTileQueue();
      pumpLandmarkQueue();
      scheduleCommitPump();
    }
  }

  const keysDown = new Set();
  const virtualJoy = { x: 0, y: 0, vert: 0 };
  const raycaster = new THREE.Raycaster();
  const groundPlane = new THREE.Plane(new THREE.Vector3(0, 1, 0), -2.5);
  const tmpVec2 = new THREE.Vector2();
  const tmpHit = new THREE.Vector3();
  const worldBounds = { minX: -14000, maxX: 18000, minZ: -14000, maxZ: 18000 };

  function clampTargetBounds(v) {
    v.x = Math.max(worldBounds.minX, Math.min(worldBounds.maxX, v.x));
    v.y = Math.max(-2, Math.min(600, v.y));
    v.z = Math.max(worldBounds.minZ, Math.min(worldBounds.maxZ, v.z));
  }

  function applyCameraTransform(isMoving) {
    const cosP = Math.cos(camState.pitch);
    const sinP = Math.sin(camState.pitch);
    const sinY = Math.sin(camState.yaw);
    const cosY = Math.cos(camState.yaw);

    camera.position.set(
      camState.target.x + camState.dist * cosP * sinY,
      Math.max(4.0, camState.target.y + camState.dist * sinP),
      camState.target.z + camState.dist * cosP * cosY
    );
    camera.lookAt(camState.target);
    camera.updateMatrixWorld();

    // Update 3D Compass needle smoothly only when angle meaningfully changes
    if (compassNeedle) {
      const deg = Math.round((-camState.yaw * 180 / Math.PI) * 2) * 0.5;
      if (deg !== lastCompassDeg) {
        lastCompassDeg = deg;
        compassNeedle.style.transform = `rotate(${deg}deg)`;
      }
    }
    if (tiltToggleLabel) {
      const is2DNow = camState.pitch > 1.05;
      if (is2DNow !== lastIs2D) {
        lastIs2D = is2DNow;
        tiltToggleLabel.textContent = is2DNow ? '2D' : '3D';
      }
    }

    updateSmartSunShadow(false, Boolean(isMoving));
  }
  applyCameraTransform(false);

  function flyTo(x, z, dist = 1050, y = 22, pitch = 0.46, optYaw) {
    camState.velYaw = 0;
    camState.velPitch = 0;
    camState.velPanX = 0;
    camState.velPanZ = 0;
    const endDist = Math.max(45, Math.min(26000, dist));
    const rawEndYaw = typeof optYaw === 'number' ? optYaw : camState.goalYaw;
    const deltaYaw = ((rawEndYaw - camState.yaw + Math.PI) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2) - Math.PI;
    const endYaw = camState.yaw + deltaYaw;
    camState.flyAnim = {
      startTarget: camState.target.clone(),
      endTarget: new THREE.Vector3(x, y, z),
      startDist: camState.dist,
      endDist,
      startPitch: camState.pitch,
      endPitch: pitch,
      startYaw: camState.yaw,
      endYaw,
      elapsed: 0,
      duration: 0.88,
    };
    camState.goalTarget.set(x, y, z);
    camState.goalDist = endDist;
    camState.goalPitch = pitch;
    camState.goalYaw = endYaw;
    lastMotionAt = performance.now();
    lastInteractMotionAt = lastMotionAt;
  }

  function cancelFlyAnim() {
    if (camState.flyAnim) {
      camState.goalTarget.copy(camState.target);
      camState.goalDist = camState.dist;
      camState.goalYaw = camState.yaw;
      camState.goalPitch = camState.pitch;
      camState.flyAnim = null;
    }
  }

  function panByScreenDelta(dx, dy) {
    const panScale = camState.goalDist * 0.00135;
    const forwardX = -Math.sin(camState.yaw);
    const forwardZ = -Math.cos(camState.yaw);
    const rightX = Math.cos(camState.yaw);
    const rightZ = -Math.sin(camState.yaw);
    const moveX = -(dx * rightX - dy * forwardX) * panScale;
    const moveZ = -(dx * rightZ - dy * forwardZ) * panScale;
    camState.goalTarget.x += moveX;
    camState.goalTarget.z += moveZ;
    clampTargetBounds(camState.goalTarget);
    return { moveX, moveZ };
  }

  function zoomTowardScreenPoint(scaleFactor, clientX, clientY) {
    cancelFlyAnim();
    noteUserInput();
    const prevDist = camState.goalDist;
    const nextDist = Math.max(38, Math.min(26000, prevDist * scaleFactor));
    const zoomRatio = 1 - nextDist / prevDist;

    if (Math.abs(zoomRatio) > 0.0001) {
      tmpVec2.set((clientX / window.innerWidth) * 2 - 1, -(clientY / window.innerHeight) * 2 + 1);
      raycaster.setFromCamera(tmpVec2, camera);
      if (raycaster.ray.intersectPlane(groundPlane, tmpHit)) {
        const hitDist = Math.hypot(tmpHit.x - camState.goalTarget.x, tmpHit.z - camState.goalTarget.z);
        if (hitDist < camState.goalDist * 3.8) {
          const pull = Math.max(-0.55, Math.min(0.55, zoomRatio));
          camState.goalTarget.x += (tmpHit.x - camState.goalTarget.x) * pull * 0.90;
          camState.goalTarget.z += (tmpHit.z - camState.goalTarget.z) * pull * 0.90;
          clampTargetBounds(camState.goalTarget);
        }
      }
    }
    camState.goalDist = nextDist;
  }

  function showFocusPing(clientX, clientY) {
    if (!focusPing) return;
    focusPing.hidden = false;
    focusPing.style.left = clientX + 'px';
    focusPing.style.top = clientY + 'px';
    focusPing.style.animation = 'none';
    void focusPing.offsetWidth;
    focusPing.style.animation = '';
    setTimeout(() => { focusPing.hidden = true; }, 540);
  }

  // Fast Spatial-Pre-Filtered 3D Picker (< 3ms instead of 300ms full-scene raycast!)
  const _sphereWorld = new THREE.Sphere();
  function pickWorldPoint(clientX, clientY) {
    tmpVec2.set((clientX / window.innerWidth) * 2 - 1, -(clientY / window.innerHeight) * 2 + 1);
    raycaster.setFromCamera(tmpVec2, camera);
    const hasGround = Boolean(raycaster.ray.intersectPlane(groundPlane, tmpHit));
    const candidates = [];
    const pickRoots = [groups.buildings, groups.terrain];
    for (let r = 0; r < pickRoots.length; r++) {
      const root = pickRoots[r];
      if (!root.visible) continue;
      root.traverse(obj => {
        if (!obj.isMesh || !obj.visible || !obj.geometry) return;
        const bs = obj.geometry.boundingSphere;
        if (!bs) {
          candidates.push(obj);
          return;
        }
        _sphereWorld.copy(bs).applyMatrix4(obj.matrixWorld);
        if (raycaster.ray.intersectsSphere(_sphereWorld)) {
          if (!hasGround || _sphereWorld.center.distanceTo(tmpHit) < _sphereWorld.radius + 1400) {
            candidates.push(obj);
          }
        }
      });
    }

    if (candidates.length > 0 && candidates.length <= 45) {
      const hits = raycaster.intersectObjects(candidates, false);
      if (hits.length > 0) {
        return { point: hits[0].point.clone(), mesh: hits[0].object, isMeshHit: true };
      }
    }
    if (hasGround) {
      return { point: tmpHit.clone(), mesh: null, isMeshHit: false };
    }
    return null;
  }

  function focusAtScreenPoint(clientX, clientY) {
    showFocusPing(clientX, clientY);
    const picked = pickWorldPoint(clientX, clientY);
    if (!picked) return;
    const p = picked.point;
    if (picked.isMeshHit) {
      const nextDist = Math.max(160, Math.min(1200, camState.dist * 0.52));
      flyTo(p.x, p.z, nextDist, Math.max(8, Math.min(180, p.y + 8)), Math.max(0.34, camState.pitch));
    } else {
      flyTo(p.x, p.z, Math.max(220, camState.dist * 0.55), 14, Math.max(0.36, camState.pitch));
    }
  }

  // ==================== 4. UNIFIED MOUSE + TRACKPAD + MULTI-TOUCH + MEASURE + INSPECT ENGINE ====================
  const dom = renderer.domElement;
  dom.addEventListener('contextmenu', e => e.preventDefault());

  let leftClickMode = 'orbit'; // 'orbit' | 'pan'
  let saved3DPitch = 0.46;
  let mouseMode = null;
  let lastMouseX = 0;
  let lastMouseY = 0;
  let lastMoveTime = 0;
  let dragVelYaw = 0;
  let dragVelPitch = 0;
  let dragVelPanX = 0;
  let dragVelPanZ = 0;
  let mouseDownInfo = { x: 0, y: 0, btn: -1, moved: 0 };
  let singleClickTimer = null;

  // 3D Distance & Elevation Measure State
  const measureGroup = new THREE.Group();
  measureGroup.name = 'MEASURE_OVERLAY_3D';
  scene.add(measureGroup);
  const measureHud = document.getElementById('measure-hud');
  const measureReadout = document.getElementById('measure-readout');
  const measureBtn = document.getElementById('measure-btn');
  const measureClearBtn = document.getElementById('measure-clear-btn');
  const measureCloseBtn = document.getElementById('measure-close-btn');
  const inspectCard = document.getElementById('inspect-card');
  const inspectKindBadgeEl = document.getElementById('inspect-kind-badge');
  const inspectTitleEl = document.getElementById('inspect-title');
  const inspectSubEl = document.getElementById('inspect-sub');
  const inspectCoordsEl = document.getElementById('inspect-coords');
  const inspectFlyBtn = document.getElementById('inspect-fly-btn');
  const inspectMeasureBtn = document.getElementById('inspect-measure-btn');
  const inspectCopyGpsBtn = document.getElementById('inspect-copy-gps-btn');
  const inspectCloseBtn = document.getElementById('inspect-close-btn');

  const measureState = {
    active: false,
    pts: [],
    markers: [],
    lineObj: null,
    markerGeo: new THREE.SphereGeometry(2.6, 12, 10),
    markerMatA: new THREE.MeshBasicMaterial({ color: 0x38bdf8, depthTest: false, transparent: true, opacity: 0.95 }),
    markerMatB: new THREE.MeshBasicMaterial({ color: 0x34d399, depthTest: false, transparent: true, opacity: 0.95 }),
    lineMat: new THREE.LineBasicMaterial({ color: 0x38bdf8, depthTest: false, transparent: true, opacity: 0.95 }),
  };

  let lastInspectedPoint = null;
  let lastInspectedGps = '';
  let copyGpsTimer = null;

  function resetCopyGpsButton() {
    if (copyGpsTimer) {
      clearTimeout(copyGpsTimer);
      copyGpsTimer = null;
    }
    if (inspectCopyGpsBtn) {
      inspectCopyGpsBtn.textContent = 'Sao chép GPS';
      inspectCopyGpsBtn.classList.remove('copied');
    }
  }

  function clearMeasurePoints() {
    measureState.pts.length = 0;
    measureState.markers.forEach(m => { if (m.parent) m.parent.remove(m); });
    measureState.markers.length = 0;
    if (measureState.lineObj) {
      if (measureState.lineObj.parent) measureState.lineObj.parent.remove(measureState.lineObj);
      if (measureState.lineObj.geometry) measureState.lineObj.geometry.dispose();
      measureState.lineObj = null;
    }
    if (measureReadout) measureReadout.textContent = 'Chọn điểm thứ 1 trên mô hình 3D hoặc mặt đất…';
  }

  function setMeasureActive(next) {
    measureState.active = Boolean(next);
    document.body.classList.toggle('measure-active', measureState.active);
    if (measureBtn) measureBtn.classList.toggle('active', measureState.active);
    if (measureHud) measureHud.hidden = !measureState.active;
    if (!measureState.active) {
      clearMeasurePoints();
    } else if (inspectCard) {
      inspectCard.hidden = true;
    }
  }

  function addMeasurePoint3D(pt) {
    if (!pt) return;
    if (measureState.pts.length >= 2) clearMeasurePoints();
    const pCopy = pt.clone();
    measureState.pts.push(pCopy);
    const mat = measureState.pts.length === 1 ? measureState.markerMatA : measureState.markerMatB;
    const mk = new THREE.Mesh(measureState.markerGeo, mat);
    mk.position.copy(pCopy);
    mk.renderOrder = 99;
    const s = Math.max(1.0, camState.dist * 0.0042);
    mk.scale.set(s, s, s);
    measureGroup.add(mk);
    measureState.markers.push(mk);

    if (measureState.pts.length === 1) {
      if (measureReadout) measureReadout.textContent = `Điểm A (cao ${pCopy.y.toFixed(1)} m) · Chọn điểm thứ 2 để đo…`;
    } else {
      const a = measureState.pts[0];
      const b = measureState.pts[1];
      const lineGeo = new THREE.BufferGeometry().setFromPoints([a, b]);
      const ln = new THREE.Line(lineGeo, measureState.lineMat);
      ln.renderOrder = 98;
      ln.frustumCulled = false;
      measureGroup.add(ln);
      measureState.lineObj = ln;

      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dz = b.z - a.z;
      const horiz = Math.hypot(dx, dz);
      const dist3d = Math.hypot(dx, dy, dz);
      const fmtDist = v => (v >= 1000 ? `${(v / 1000).toFixed(2)} km` : `${v.toFixed(1)} m`);
      const dhSign = dy >= 0 ? '+' : '';
      if (measureReadout) {
        measureReadout.textContent = `Ngang: ${fmtDist(horiz)} · Chênh cao ΔH: ${dhSign}${dy.toFixed(1)} m · Dài 3D: ${fmtDist(dist3d)}`;
      }
    }
  }

  function classifyBuildingKind(picked, bestLm, mbLabel) {
    if (bestLm) {
      return {
        kind: bestLm.height_m ? `Công trình biểu tượng · ~${Math.round(bestLm.height_m)} m` : 'Công trình biểu tượng',
        badgeCls: 'landmark',
      };
    }
    if (picked && picked.isMeshHit && picked.mesh) {
      const mesh = picked.mesh;
      const matName = (mesh.material && mesh.material.name) ? mesh.material.name : '';
      const rawName = `${mesh.name || ''} ${matName}`.toUpperCase();
      if (mesh.userData && mesh.userData.layer === 'water') {
        return { kind: 'Sông Sài Gòn & Kênh rạch', badgeCls: 'terrain' };
      }
      if ((mesh.userData && mesh.userData.layer === 'terrain') || rawName.includes('TERRAIN') || rawName.includes('GROUND') || rawName.includes('SAT_')) {
        return { kind: 'Địa hình DEM & Nền vệ tinh', badgeCls: 'terrain' };
      }
      if (rawName.includes('BRIDGE') || rawName.includes('CAU_')) {
        return { kind: 'Cầu & Hạ tầng giao thông', badgeCls: '' };
      }
      if (rawName.includes('TOWER') || rawName.includes('GLASS') || rawName.includes('HIGHRISE') || rawName.includes('COMMERCIAL')) {
        return { kind: 'Cao ốc & Tháp hiện đại', badgeCls: '' };
      }
      if (rawName.includes('APARTMENT') || rawName.includes('CONDO')) {
        return { kind: 'Chung cư & Khu phức hợp', badgeCls: '' };
      }
      if (rawName.includes('TUBE') || rawName.includes('RESIDENTIAL') || rawName.includes('HOUSE') || rawName.includes('ROOF')) {
        return { kind: mbLabel ? 'Nhà phố LOD3 PBR' : 'Công trình dân dụng 3D', badgeCls: '' };
      }
      return { kind: mbLabel ? 'Công trình đô thị LOD3 PBR' : 'Công trình đô thị 3D', badgeCls: '' };
    }
    return { kind: 'Mặt bằng quy hoạch DEM', badgeCls: 'terrain' };
  }

  function findContextNameForWorldPoint(px, pz, picked) {
    let bestLm = null;
    let bestD2 = 145 * 145;
    if (worldData && worldData.landmarks) {
      for (let i = 0; i < worldData.landmarks.length; i++) {
        const lm = worldData.landmarks[i];
        const dx = lm.x - px;
        const dz = lm.z - pz;
        const d2 = dx * dx + dz * dz;
        if (d2 < bestD2) {
          bestD2 = d2;
          bestLm = lm;
        }
      }
    }
    let tileLabel = 'TP. Hồ Chí Minh';
    let mbLabel = '';
    if (worldData && worldData.microblocks) {
      for (let i = 0; i < worldData.microblocks.length; i++) {
        const mb = worldData.microblocks[i];
        const b = mb.bounds;
        if (b && px >= b.x_min && px <= b.x_max && pz >= b.z_min && pz <= b.z_max) {
          mbLabel = mb.block_id;
          break;
        }
      }
    }
    if (worldData && worldData.tiles) {
      for (let i = 0; i < worldData.tiles.length; i++) {
        const t = worldData.tiles[i];
        const b = t.bounds;
        if (b && px >= b.x_min && px <= b.x_max && pz >= b.z_min && pz <= b.z_max) {
          tileLabel = mbLabel ? `Tiểu ô ${mbLabel} · Ô ${t.tile_id}` : `Ô quy hoạch ${t.tile_id}`;
          break;
        }
      }
    }
    const buildingClass = classifyBuildingKind(picked, bestLm, mbLabel);
    return {
      title: bestLm ? (bestLm.name || bestLm.id) : (mbLabel || 'Vị trí 3D TP.HCM'),
      sub: bestLm ? `${buildingClass.kind} · ${tileLabel}` : `${buildingClass.kind} · ${tileLabel}`,
      kind: buildingClass.kind,
      badgeCls: buildingClass.badgeCls,
    };
  }

  function showInspectAtScreenPoint(clientX, clientY) {
    const picked = pickWorldPoint(clientX, clientY);
    if (!picked || !inspectCard) return;
    const p = picked.point;
    lastInspectedPoint = p;
    const info = findContextNameForWorldPoint(p.x, p.z, picked);
    const wgs = (pbrStudio && pbrStudio.utm48ToWgs84)
      ? pbrStudio.utm48ToWgs84(p.x, p.z)
      : { lat: 10.7798 - (p.z / 110612.0), lon: 106.6990 + (p.x / 109375.0) };
    const lat = wgs.lat;
    const lon = wgs.lon;
    lastInspectedGps = `${lat.toFixed(6)}, ${lon.toFixed(6)}`;
    resetCopyGpsButton();
    if (inspectKindBadgeEl) {
      inspectKindBadgeEl.textContent = info.kind;
      inspectKindBadgeEl.className = 'inspect-kind-badge' + (info.badgeCls ? ` ${info.badgeCls}` : '');
    }
    if (inspectTitleEl) inspectTitleEl.textContent = info.title;
    if (inspectSubEl) inspectSubEl.textContent = info.sub;
    if (inspectCoordsEl) inspectCoordsEl.textContent = `${lat.toFixed(4)}°N, ${lon.toFixed(4)}°E · Cao độ ${Math.max(0, p.y).toFixed(1)} m`;
    inspectCard.hidden = false;
  }

  if (measureBtn) measureBtn.addEventListener('click', () => setMeasureActive(!measureState.active));
  if (measureClearBtn) measureClearBtn.addEventListener('click', clearMeasurePoints);
  if (measureCloseBtn) measureCloseBtn.addEventListener('click', () => setMeasureActive(false));
  if (inspectCloseBtn && inspectCard) inspectCloseBtn.addEventListener('click', () => { inspectCard.hidden = true; });
  if (inspectFlyBtn) {
    inspectFlyBtn.addEventListener('click', () => {
      if (!lastInspectedPoint) return;
      const p = lastInspectedPoint;
      flyTo(p.x, p.z, Math.max(180, Math.min(720, camState.dist * 0.55)), Math.max(8, Math.min(180, p.y + 8)), Math.max(0.36, camState.pitch));
    });
  }
  if (inspectMeasureBtn) {
    inspectMeasureBtn.addEventListener('click', () => {
      if (!lastInspectedPoint) return;
      const p = lastInspectedPoint.clone();
      setMeasureActive(true);
      clearMeasurePoints();
      addMeasurePoint3D(p);
    });
  }
  if (inspectCopyGpsBtn) {
    inspectCopyGpsBtn.addEventListener('click', () => {
      if (!lastInspectedGps) return;
      const done = () => {
        inspectCopyGpsBtn.textContent = 'Đã chép';
        inspectCopyGpsBtn.classList.add('copied');
        if (copyGpsTimer) clearTimeout(copyGpsTimer);
        copyGpsTimer = setTimeout(() => {
          inspectCopyGpsBtn.textContent = 'Sao chép GPS';
          inspectCopyGpsBtn.classList.remove('copied');
          copyGpsTimer = null;
        }, 1500);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(lastInspectedGps).then(done).catch(() => {
          try {
            const ta = document.createElement('textarea');
            ta.value = lastInspectedGps;
            ta.style.position = 'fixed';
            ta.style.opacity = '0';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
          } catch (_) { /* noop */ }
          done();
        });
      } else {
        try {
          const ta = document.createElement('textarea');
          ta.value = lastInspectedGps;
          ta.style.position = 'fixed';
          ta.style.opacity = '0';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
        } catch (_) { /* noop */ }
        done();
      }
    });
  }

  dom.addEventListener('mousedown', e => {
    if (e.button === 0) {
      mouseMode = leftClickMode === 'pan' ? (e.shiftKey ? 'orbit' : 'pan') : (e.shiftKey ? 'pan' : 'orbit');
    } else if (e.button === 1) {
      mouseMode = 'pan';
    } else if (e.button === 2) {
      mouseMode = leftClickMode === 'pan' ? 'orbit' : 'pan';
    }
    if (!mouseMode) return;
    clearTimeout(singleClickTimer);
    cancelFlyAnim();
    noteUserInput(true);
    isPointerDragging = true;
    camState.velYaw = 0;
    camState.velPitch = 0;
    camState.velPanX = 0;
    camState.velPanZ = 0;
    dragVelYaw = dragVelPitch = dragVelPanX = dragVelPanZ = 0;
    lastMouseX = e.clientX;
    lastMouseY = e.clientY;
    mouseDownInfo = { x: e.clientX, y: e.clientY, btn: e.button, moved: 0 };
    lastMoveTime = performance.now();
    container.classList.add('dragging');
  });

  window.addEventListener('mousemove', e => {
    if (!mouseMode) return;
    noteUserInput();
    const now = performance.now();
    const dtMove = Math.max(0.008, (now - lastMoveTime) / 1000);
    lastMoveTime = now;
    const dx = e.clientX - lastMouseX;
    const dy = e.clientY - lastMouseY;
    lastMouseX = e.clientX;
    lastMouseY = e.clientY;
    mouseDownInfo.moved = Math.max(mouseDownInfo.moved, Math.hypot(e.clientX - mouseDownInfo.x, e.clientY - mouseDownInfo.y));

    if (mouseMode === 'orbit') {
      const dYaw = -dx * 0.0052;
      const dPitch = dy * 0.0052;
      camState.goalYaw += dYaw;
      camState.goalPitch = Math.max(0.06, Math.min(1.48, camState.goalPitch + dPitch));
      dragVelYaw = dragVelYaw * 0.55 + (dYaw / dtMove) * 0.45;
      dragVelPitch = dragVelPitch * 0.55 + (dPitch / dtMove) * 0.45;
    } else {
      const { moveX, moveZ } = panByScreenDelta(dx, dy);
      dragVelPanX = dragVelPanX * 0.55 + (moveX / dtMove) * 0.45;
      dragVelPanZ = dragVelPanZ * 0.55 + (moveZ / dtMove) * 0.45;
    }
  }, { passive: true });

  window.addEventListener('mouseup', e => {
    if (!mouseMode) return;
    const clickX = e.clientX;
    const clickY = e.clientY;
    const isLeftQuickClick = mouseDownInfo.btn === 0 && mouseDownInfo.moved < 5;
    const sinceMove = performance.now() - lastMoveTime;
    if (sinceMove < 70 && mouseDownInfo.moved >= 5) {
      // Subtle inertial flick glide (feels like Apple Maps / Google Earth!)
      if (mouseMode === 'orbit') {
        camState.velYaw = Math.max(-2.2, Math.min(2.2, dragVelYaw * 0.18));
        camState.velPitch = Math.max(-1.2, Math.min(1.2, dragVelPitch * 0.14));
      } else {
        const cap = Math.max(300, camState.dist * 1.1);
        camState.velPanX = Math.max(-cap, Math.min(cap, dragVelPanX * 0.16));
        camState.velPanZ = Math.max(-cap, Math.min(cap, dragVelPanZ * 0.16));
      }
    }
    mouseMode = null;
    isPointerDragging = false;
    container.classList.remove('dragging');

    if (isLeftQuickClick && (e.target === dom || container.contains(e.target))) {
      if (measureState.active) {
        const picked = pickWorldPoint(clickX, clickY);
        if (picked) addMeasurePoint3D(picked.point);
      } else {
        clearTimeout(singleClickTimer);
        singleClickTimer = setTimeout(() => {
          showInspectAtScreenPoint(clickX, clickY);
        }, 230);
      }
    }
  });

  dom.addEventListener('wheel', e => {
    e.preventDefault();
    noteUserInput(true);
    const isPinch = e.ctrlKey;
    const delta = e.deltaMode === 1 ? e.deltaY * 18 : e.deltaY;
    const sensitivity = isPinch ? 0.0072 : 0.0011;
    const factor = Math.exp(Math.max(-0.34, Math.min(0.34, delta * sensitivity)));
    zoomTowardScreenPoint(factor, e.clientX, e.clientY);
  }, { passive: false });

  dom.addEventListener('dblclick', e => {
    clearTimeout(singleClickTimer);
    if (measureState.active) return;
    focusAtScreenPoint(e.clientX, e.clientY);
  });

  // Multi-Touch Gesture Controls (1-Finger Orbit + 2-Finger Pan/Pinch/Twist Rotate)
  let prevTouchCount = 0;
  let tLastX = 0;
  let tLastY = 0;
  let tLastSpan = 0;
  let tLastAngle = 0;
  let tLastMoveTime = 0;
  let lastTapTime = 0;
  let lastTapX = 0;
  let lastTapY = 0;
  let tapMoved = false;

  dom.addEventListener('touchstart', e => {
    e.preventDefault();
    cancelFlyAnim();
    noteUserInput();
    isPointerDragging = true;
    camState.velYaw = camState.velPitch = camState.velPanX = camState.velPanZ = 0;
    dragVelYaw = dragVelPitch = dragVelPanX = dragVelPanZ = 0;
    tLastMoveTime = performance.now();
    const n = e.touches.length;
    if (n === 1) {
      tLastX = e.touches[0].clientX;
      tLastY = e.touches[0].clientY;
      tapMoved = false;
    } else if (n >= 2) {
      const t0 = e.touches[0];
      const t1 = e.touches[1];
      tLastX = 0.5 * (t0.clientX + t1.clientX);
      tLastY = 0.5 * (t0.clientY + t1.clientY);
      tLastSpan = Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY);
      tLastAngle = Math.atan2(t1.clientY - t0.clientY, t1.clientX - t0.clientX);
      tapMoved = true;
    }
    prevTouchCount = n;
  }, { passive: false });

  dom.addEventListener('touchmove', e => {
    e.preventDefault();
    noteUserInput();
    const now = performance.now();
    const dtMove = Math.max(0.008, (now - tLastMoveTime) / 1000);
    tLastMoveTime = now;
    const n = e.touches.length;
    if (n === 1 && prevTouchCount === 1) {
      const cx = e.touches[0].clientX;
      const cy = e.touches[0].clientY;
      const dx = cx - tLastX;
      const dy = cy - tLastY;
      if (Math.hypot(dx, dy) > 6) tapMoved = true;
      tLastX = cx;
      tLastY = cy;
      const dYaw = -dx * 0.0062;
      const dPitch = dy * 0.0062;
      camState.goalYaw += dYaw;
      camState.goalPitch = Math.max(0.06, Math.min(1.48, camState.goalPitch + dPitch));
      dragVelYaw = dragVelYaw * 0.5 + (dYaw / dtMove) * 0.5;
      dragVelPitch = dragVelPitch * 0.5 + (dPitch / dtMove) * 0.5;
    } else if (n >= 2) {
      const t0 = e.touches[0];
      const t1 = e.touches[1];
      const midX = 0.5 * (t0.clientX + t1.clientX);
      const midY = 0.5 * (t0.clientY + t1.clientY);
      const span = Math.max(12, Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY));
      const angle = Math.atan2(t1.clientY - t0.clientY, t1.clientX - t0.clientX);

      if (prevTouchCount >= 2 && tLastSpan > 12) {
        const dx = midX - tLastX;
        const dy = midY - tLastY;
        panByScreenDelta(dx * 1.15, dy * 1.15);
        const zoomFactor = tLastSpan / span;
        if (Math.abs(1 - zoomFactor) > 0.002) {
          zoomTowardScreenPoint(zoomFactor, midX, midY);
        }
        let dAng = angle - tLastAngle;
        while (dAng > Math.PI) dAng -= Math.PI * 2;
        while (dAng < -Math.PI) dAng += Math.PI * 2;
        if (Math.abs(dAng) > 0.015) {
          camState.goalYaw += dAng * 0.95;
          tLastAngle = angle;
        }
      } else {
        tLastAngle = angle;
      }
      tLastX = midX;
      tLastY = midY;
      tLastSpan = span;
      prevTouchCount = n;
    }
  }, { passive: false });

  dom.addEventListener('touchend', e => {
    if (e.touches.length === 0) {
      isPointerDragging = false;
      if (prevTouchCount === 1 && !tapMoved) {
        const ct = e.changedTouches[0];
        if (measureState.active) {
          const picked = pickWorldPoint(ct.clientX, ct.clientY);
          if (picked) addMeasurePoint3D(picked.point);
        } else {
          const now = performance.now();
          if (now - lastTapTime < 310 && Math.hypot(ct.clientX - lastTapX, ct.clientY - lastTapY) < 34) {
            focusAtScreenPoint(ct.clientX, ct.clientY);
            lastTapTime = 0;
          } else {
            lastTapTime = now;
            lastTapX = ct.clientX;
            lastTapY = ct.clientY;
          }
        }
      } else if (prevTouchCount === 1 && performance.now() - tLastMoveTime < 80) {
        camState.velYaw = Math.max(-2.6, Math.min(2.6, dragVelYaw * 0.22));
        camState.velPitch = Math.max(-1.4, Math.min(1.4, dragVelPitch * 0.16));
      }
    } else if (e.touches.length === 1) {
      tLastX = e.touches[0].clientX;
      tLastY = e.touches[0].clientY;
    }
    prevTouchCount = e.touches.length;
  }, { passive: true });

  // Virtual Drone Pad
  const flypadEl = document.getElementById('virtual-flypad');
  const flypadBtn = document.getElementById('flypad-toggle-btn');
  const joyZone = document.getElementById('joy-move-zone');
  const joyKnob = document.getElementById('joy-move-knob');

  if (flypadBtn && flypadEl) {
    flypadBtn.addEventListener('click', () => {
      flypadEl.hidden = !flypadEl.hidden;
      flypadBtn.classList.toggle('active', !flypadEl.hidden);
    });
  }

  if (joyZone && joyKnob) {
    let joyPointerId = null;
    const maxR = 32;
    const updateJoy = (clientX, clientY) => {
      const rect = joyZone.querySelector('.joy-ring').getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      let dx = clientX - cx;
      let dy = clientY - cy;
      const len = Math.hypot(dx, dy);
      if (len > maxR) {
        dx = (dx / len) * maxR;
        dy = (dy / len) * maxR;
      }
      joyKnob.style.transform = `translate3d(${dx}px, ${dy}px, 0)`;
      virtualJoy.x = dx / maxR;
      virtualJoy.y = -dy / maxR;
      cancelFlyAnim();
      noteUserInput();
    };
    const resetJoy = () => {
      joyPointerId = null;
      joyKnob.style.transform = 'translate3d(0,0,0)';
      virtualJoy.x = 0;
      virtualJoy.y = 0;
    };
    joyZone.addEventListener('pointerdown', e => {
      joyPointerId = e.pointerId;
      joyZone.setPointerCapture(e.pointerId);
      updateJoy(e.clientX, e.clientY);
    });
    joyZone.addEventListener('pointermove', e => {
      if (e.pointerId === joyPointerId) updateJoy(e.clientX, e.clientY);
    });
    joyZone.addEventListener('pointerup', resetJoy);
    joyZone.addEventListener('pointercancel', resetJoy);
  }

  function bindHoldButton(btnId, dir) {
    const el = document.getElementById(btnId);
    if (!el) return;
    const stop = () => { if (virtualJoy.vert === dir) virtualJoy.vert = 0; };
    el.addEventListener('pointerdown', e => { e.preventDefault(); cancelFlyAnim(); noteUserInput(); virtualJoy.vert = dir; });
    el.addEventListener('pointerup', stop);
    el.addEventListener('pointerleave', stop);
    el.addEventListener('pointercancel', stop);
  }
  bindHoldButton('joy-up-btn', 1);
  bindHoldButton('joy-down-btn', -1);

  // Tactile Camera Nav Rail (Compass, 2D/3D Toggle, Orbit/Pan Mode, Zoom +/-)
  function alignNorth() {
    cancelFlyAnim();
    noteUserInput();
    const twoPi = Math.PI * 2;
    camState.goalYaw = Math.round(camState.yaw / twoPi) * twoPi;
  }

  function toggleTilt2D3D() {
    cancelFlyAnim();
    noteUserInput();
    if (camState.goalPitch > 1.05) {
      camState.goalPitch = saved3DPitch;
    } else {
      saved3DPitch = Math.max(0.22, Math.min(0.95, camState.pitch));
      camState.goalPitch = 1.42;
    }
  }

  const compassBtn = document.getElementById('compass-btn');
  if (compassBtn) compassBtn.addEventListener('click', alignNorth);

  const tiltToggleBtn = document.getElementById('tilt-toggle-btn');
  if (tiltToggleBtn) tiltToggleBtn.addEventListener('click', toggleTilt2D3D);

  const navModeBtn = document.getElementById('nav-mode-btn');
  if (navModeBtn) {
    navModeBtn.addEventListener('click', () => {
      leftClickMode = leftClickMode === 'orbit' ? 'pan' : 'orbit';
      navModeBtn.classList.toggle('active', leftClickMode === 'pan');
      navModeBtn.title = leftClickMode === 'pan'
        ? 'Chế độ chuột trái: Đang Kéo bản đồ (Bấm để đổi sang Xoay 3D)'
        : 'Chế độ chuột trái: Đang Xoay 3D (Bấm để đổi sang Kéo bản đồ)';
    });
  }

  let zoomHoldDir = 0;
  function bindZoomBtn(btnId, dir) {
    const el = document.getElementById(btnId);
    if (!el) return;
    el.addEventListener('click', () => {
      cancelFlyAnim();
      noteUserInput();
      camState.goalDist = Math.max(38, Math.min(26000, camState.goalDist * (dir < 0 ? 0.72 : 1.38)));
    });
    el.addEventListener('pointerdown', () => { zoomHoldDir = dir; noteUserInput(); });
    const stop = () => { if (zoomHoldDir === dir) zoomHoldDir = 0; };
    el.addEventListener('pointerup', stop);
    el.addEventListener('pointerleave', stop);
    el.addEventListener('pointercancel', stop);
  }
  bindZoomBtn('zoom-in-btn', -1);
  bindZoomBtn('zoom-out-btn', 1);

  // ==================== 5. SHARED MATERIALS, NIGHT EMISSIVE & FRAME-BUDGET STREAMER ====================
  const treeCanopyGeo = new THREE.ConeGeometry(4.5, 11, 6);
  treeCanopyGeo.translate(0, 9.5, 0);
  const treeTrunkGeo = new THREE.CylinderGeometry(0.45, 0.7, 5, 5);
  treeTrunkGeo.translate(0, 2.5, 0);
  const speciesColors = [0x1c4a28, 0x2c6131, 0x225134, 0x356936];
  const sharedCanopyMats = speciesColors.map(c => new THREE.MeshStandardMaterial({ color: c, roughness: 0.85 }));
  const sharedTrunkMat = new THREE.MeshStandardMaterial({ color: 0x4b382a, roughness: 0.95 });

  const nightGlowMats = new Set();
  let currentNightFactor = 0.12;

  function registerNightMaterial(mat, isLandmark) {
    if (!mat || nightGlowMats.has(mat)) return;
    const nm = (mat.name || '').toUpperCase();
    if (nm.includes('TERRAIN') || nm.includes('WATER') || nm.includes('RIVER') || nm.includes('TREE') || nm.includes('GRASS')) return;
    if (mat.emissive) {
      if (!mat.userData) mat.userData = {};
      const hasIntrinsicEmi = (mat.emissive.r + mat.emissive.g + mat.emissive.b) > 0.04;
      const isLitFeature = Boolean(mat.emissiveMap) ||
        nm.includes('GLASS') || nm.includes('CURTAIN') || nm.includes('WINDOW') ||
        nm.includes('LED') || nm.includes('LIGHT') || nm.includes('NEON') ||
        nm.includes('SPIRE') || nm.includes('CROWN') || nm.includes('FACADE');
      const baseE = mat.emissiveMap
        ? new THREE.Color(0xffe6b8)
        : (hasIntrinsicEmi ? mat.emissive.clone() : new THREE.Color(isLitFeature ? 0xffd58a : 0x3b485e));
      mat.userData.nightColor = baseE;
      if (isLandmark) {
        if (mat.emissiveMap) mat.userData.nightMax = 1.15;
        else if (isLitFeature) mat.userData.nightMax = 0.42;
        else if (nm.includes('ROOF') || nm.includes('SLAB') || nm.includes('CONCRETE') || nm.includes('PLINTH')) mat.userData.nightMax = 0.015;
        else if (hasIntrinsicEmi) mat.userData.nightMax = 0.35;
        else mat.userData.nightMax = 0.02;
      } else {
        mat.userData.nightMax = (nm.includes('ROAD') || nm.includes('METRO')) ? 0.18 : 0.24;
      }
      nightGlowMats.add(mat);
      applyMaterialNightGlow(mat);
    }
  }

  function applyMaterialNightGlow(mat) {
    if (!mat.userData || !mat.userData.nightColor) return;
    const eff = (pbrStudio && pbrStudio.getEffectiveNightFactor) ? pbrStudio.getEffectiveNightFactor() : currentNightFactor;
    mat.emissive.copy(mat.userData.nightColor);
    mat.emissiveIntensity = eff * mat.userData.nightMax;
  }

  function updateAllNightGlow() {
    if (pbrStudio) pbrStudio.updateNightFactor(currentNightFactor);
    nightGlowMats.forEach(applyMaterialNightGlow);
  }

  // Frame-Budgeted Stutter-Free Commit Queue (Works smoothly in both Live & QA Paused modes!)
  const commitQueue = [];
  let commitPumpScheduled = false;
  let lastCommitAt = 0;

  function enqueueSceneCommit(priority, fn, kind) {
    commitQueue.push({ priority, fn, kind: kind || 'other' });
    scheduleCommitPump();
  }

  function scheduleCommitPump() {
    if (commitPumpScheduled) return;
    commitPumpScheduled = true;
    requestAnimationFrame(processCommitQueue);
  }

  function processCommitQueue() {
    commitPumpScheduled = false;
    if (commitQueue.length === 0) return;

    const now = performance.now();
    // During active mouse/touch drag in live mode, defer heavy CPU ingestion so Orbit/Zoom stays stutter-free!
    if (!qaPaused && (isPointerDragging || now - lastInputAt < qualityState.interactiveSettleMs) && (now - lastCommitAt < 900)) {
      scheduleCommitPump();
      return;
    }

    // Sort highest priority (lowest number) first: landmarks/tiles/microblocks near view
    if (commitQueue.length > 1) {
      commitQueue.sort((a, b) => a.priority - b.priority);
    }

    const maxItems = qaPaused ? 8 : 1;
    const budgetMs = qaPaused ? 45.0 : 4.5;
    const startT = performance.now();
    let done = 0;
    let committedTileOrMb = 0;
    while (commitQueue.length > 0 && done < maxItems) {
      const nextKind = commitQueue[0].kind;
      if (!qaPaused && (nextKind === 'tile' || nextKind === 'microblock') && committedTileOrMb >= 1) {
        break;
      }
      const task = commitQueue.shift();
      try { task.fn(); } catch (_) {}
      done++;
      if (task.kind === 'tile' || task.kind === 'microblock') {
        committedTileOrMb++;
      }
      if ((performance.now() - startT) >= budgetMs) break;
    }
    lastCommitAt = performance.now();

    if (commitQueue.length > 0) {
      scheduleCommitPump();
    }
  }

  // Dynamic Radius Streaming + VRAM Governor
  const MAX_CONCURRENT_TILE_LOADS = 2;
  const MAX_CONCURRENT_LM_LOADS = 2;
  const MAX_CONCURRENT_MB_LOADS = 2;
  const MAX_TOTAL_CONCURRENT_LOADS = 4;
  function getTotalActiveLoads() {
    return activeLoads + activeMbLoads + activeTrfLoads + activeLmLoads;
  }
  const tileQueue = [];
  const queuedIds = new Set();
  const loadedTiles = new Map();
  let activeLoads = 0;
  const satTilesLoaded = new Set();
  const satMeshesById = new Map();
  let worldData = null;
  let worldIndexSignature = '';
  let landmarksById = new Map();
  let minimapCells = [];
  let totalTreesCount = 0;
  let labelItems = [];

  const ASSET_CACHE_VER = '20261215b';
  function withAssetVer(url) {
    if (!url) return url;
    return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'v=' + ASSET_CACHE_VER;
  }

  const gltfLoader = new THREE.GLTFLoader();
  if (THREE.DRACOLoader) {
    const dracoLoader = new THREE.DRACOLoader();
    dracoLoader.setDecoderPath('./js/vendor/draco/');
    dracoLoader.preload();
    gltfLoader.setDRACOLoader(dracoLoader);
  }
  const texLoader = new THREE.TextureLoader();
  const pbrStudio = window.HcmcPbrStudio ? window.HcmcPbrStudio.create(renderer, scene, gltfLoader) : null;

  if (pbrStudio && pbrStudio.treePrototypes) {
    pbrStudio.treePrototypes.onReadyCallbacks.push(() => {
      loadedTiles.forEach(entry => {
        if (!entry.disposed && entry.treeData && entry.treeFallback) {
          enqueueSceneCommit(30, () => rebuildTileTreesFromData(entry));
        }
      });
    });
  }

  // Frustum-cone priority weighting: items in front of camera stream in ~2x faster!
  function viewWeightedDist(cx, cz) {
    const dx = cx - camState.goalTarget.x;
    const dz = cz - camState.goalTarget.z;
    const d = Math.hypot(dx, dz);
    if (d < 400) return d * 0.5;
    const fx = -Math.sin(camState.yaw);
    const fz = -Math.cos(camState.yaw);
    const vx = cx - camera.position.x;
    const vz = cz - camera.position.z;
    const vLen = Math.hypot(vx, vz) || 1;
    const dot = (vx * fx + vz * fz) / vLen;
    if (dot > 0.25) return d * 0.62;
    if (dot < -0.10) return d * 1.42;
    return d;
  }

  function getStreamBudget() {
    const tier = qualityState.tier;
    const isLight = tier === 'mobile' || (tier === 'auto' && deviceProfile.isMobile);
    const isUltra = tier === 'ultra';
    const zoomExpand = Math.min(2200, Math.max(0, (camState.goalDist - 3500) * 0.24));
    const farOverview = camState.goalDist > 2600;
    const lodScale = getAdaptiveLodScale();
    const radiusScale = 0.55 + 0.45 * lodScale;

    if (isLight) {
      return {
        maxActiveTiles: 16,
        maxActiveMicroblocks: Math.max(4, Math.round(14 * lodScale)),
        maxActiveTrafficTiles: Math.max(4, Math.round(8 * lodScale)),
        mbStreamRadiusM: Math.round(1650 * radiusScale),
        mbUnloadRadiusM: 2550,
        trfStreamRadiusM: Math.round(2400 * radiusScale),
        trfUnloadRadiusM: 3600,
        streamRadiusM: 5400 + zoomExpand * 0.45,
        unloadRadiusM: 7600 + zoomExpand * 0.75,
        satRadiusM: 9400 + zoomExpand,
        lmRadiusM: 8800 + zoomExpand,
      };
    }
    if (isUltra) {
      return {
        maxActiveTiles: 28,
        maxActiveMicroblocks: Math.max(8, Math.round(34 * lodScale)),
        maxActiveTrafficTiles: Math.max(6, Math.round(22 * lodScale)),
        mbStreamRadiusM: Math.round(2550 * radiusScale),
        mbUnloadRadiusM: 3750,
        trfStreamRadiusM: Math.round(3900 * radiusScale),
        trfUnloadRadiusM: 5400,
        streamRadiusM: 7600 + zoomExpand * 0.5,
        unloadRadiusM: 10400 + zoomExpand * 0.8,
        satRadiusM: 13200 + zoomExpand,
        lmRadiusM: 13500 + zoomExpand,
      };
    }
    return {
      maxActiveTiles: 24,
      maxActiveMicroblocks: Math.max(6, Math.round((farOverview ? 16 : 24) * lodScale)),
      maxActiveTrafficTiles: Math.max(4, Math.round((farOverview ? 12 : 18) * lodScale)),
      mbStreamRadiusM: Math.round((farOverview ? 1850 : 2300) * radiusScale),
      mbUnloadRadiusM: 3350,
      trfStreamRadiusM: Math.round((farOverview ? 2600 : 3600) * radiusScale),
      trfUnloadRadiusM: 5000,
      streamRadiusM: 6900 + zoomExpand * 0.5,
      unloadRadiusM: 9600 + zoomExpand * 0.8,
      satRadiusM: 12800 + zoomExpand,
      lmRadiusM: 12600 + zoomExpand,
    };
  }

  function classifyMeshLayer(meshName) {
    const u = (meshName || '').toUpperCase();
    if (u.includes('TERRAIN')) return 'terrain';
    if (u.includes('WATER') || u.includes('RIVER')) return 'water';
    if (u.includes('ROAD') || u.includes('METRO')) return 'roads';
    return 'buildings';
  }

  function removeSatPlaneForTile(tileId) {
    const satMesh = satMeshesById.get(tileId);
    if (satMesh) {
      groups.satFloor.remove(satMesh);
      if (satMesh.geometry) satMesh.geometry.dispose();
      if (satMesh.material) {
        if (satMesh.material.map) satMesh.material.map.dispose();
        satMesh.material.dispose();
      }
      satMeshesById.delete(tileId);
    }
    satTilesLoaded.delete(tileId);
  }

  function ensureSatPlaneForTile(tile) {
    if (!tile || !tile.satellite_url || loadedTiles.has(tile.tile_id) || satTilesLoaded.has(tile.tile_id)) return;
    const tsize = tile.tile_size_m || (tile.bounds ? tile.bounds.x_max - tile.bounds.x_min : 2000);
    satTilesLoaded.add(tile.tile_id);
    texLoader.load(
      tile.satellite_url,
      tex => {
        if (loadedTiles.has(tile.tile_id) || !satTilesLoaded.has(tile.tile_id)) {
          tex.dispose();
          return;
        }
        tex.encoding = THREE.sRGBEncoding;
        tex.anisotropy = Math.min(16, renderer.capabilities.getMaxAnisotropy ? renderer.capabilities.getMaxAnisotropy() : 8);
        const plane = new THREE.Mesh(
          new THREE.PlaneGeometry(tsize, tsize),
          new THREE.MeshBasicMaterial({ map: tex, transparent: true, opacity: 0.92, depthWrite: false })
        );
        plane.name = 'sat_' + tile.tile_id;
        plane.rotation.x = -Math.PI / 2;
        const satY = typeof tile.median_y === 'number' ? Math.max(0.15, tile.median_y - 0.35) : 0.2;
        plane.position.set(tile.center_x, satY, tile.center_z);
        groups.satFloor.add(plane);
        satMeshesById.set(tile.tile_id, plane);
      },
      undefined,
      () => { satTilesLoaded.delete(tile.tile_id); }
    );
  }

  function disposeTileFromVRAM(tileId) {
    const entry = loadedTiles.get(tileId);
    if (!entry) return;
    if (pbrStudio && pbrStudio.releaseUltraHdSat) pbrStudio.releaseUltraHdSat(tileId);
    entry.disposed = true;
    entry.meshes.forEach(mesh => {
      if (mesh.parent) mesh.parent.remove(mesh);
      if (mesh.geometry) mesh.geometry.dispose();
      const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
      mats.forEach(m => {
        if (!m || (m.userData && m.userData.isStudioShared)) return;
        ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'aoMap'].forEach(k => {
          if (m[k] && typeof m[k].dispose === 'function') m[k].dispose();
        });
        nightGlowMats.delete(m);
        m.dispose();
      });
    });
    if (entry.treeGroup) {
      if (entry.treeGroup.parent) entry.treeGroup.parent.remove(entry.treeGroup);
      entry.treeGroup.traverse(obj => {
        if (obj.isInstancedMesh) obj.dispose();
      });
      totalTreesCount = Math.max(0, totalTreesCount - (entry.treeCount || 0));
      const treesEl = document.getElementById('stat-trees');
      if (treesEl) treesEl.textContent = totalTreesCount.toLocaleString('vi-VN');
    }
    loadedTiles.delete(tileId);
    if (pbrStudio && pbrStudio.clearTileWaterMask) {
      let hasChildMb = false;
      loadedMicroblocks.forEach(mbEntry => {
        if (mbEntry.mb && mbEntry.mb.parent_tile_id === tileId) hasChildMb = true;
      });
      if (!hasChildMb) pbrStudio.clearTileWaterMask(tileId);
    }
    ensureSatPlaneForTile(entry.tile);
    markShadowDirty(false);
  }

  function updateStreamBanner() {
    if (!worldData) return;
    const pending = tileQueue.length + activeLoads + microblockQueue.length + activeMbLoads;
    const totalLoaded = loadedTiles.size + loadedMicroblocks.size;
    if (pending === 0) {
      streamProgressWrap.hidden = true;
      return;
    }
    streamProgressWrap.hidden = false;
    const denom = Math.max(1, totalLoaded + pending);
    const pct = Math.min(99, Math.round((totalLoaded / denom) * 100));
    streamProgressBar.style.width = pct + '%';
    streamProgressText.textContent = `Đang nạp vùng nhìn · ${loadedTiles.size} ô 3D · ${loadedMicroblocks.size} LOD3 (${pct}%)`;
  }

  function enqueueTileLoad(tile) {
    if (!tile.glb_url || loadedTiles.has(tile.tile_id) || queuedIds.has(tile.tile_id)) return;
    queuedIds.add(tile.tile_id);
    tileQueue.push(tile);
  }

  let lastStreamX = Infinity;
  let lastStreamZ = Infinity;
  let lastStreamDist = Infinity;

  function updateDynamicStreaming(force) {
    if (!worldData || !worldData.tiles) return;
    const tx = camState.goalTarget.x;
    const tz = camState.goalTarget.z;
    if (!force &&
        Math.hypot(tx - lastStreamX, tz - lastStreamZ) < 90 &&
        Math.abs(camState.goalDist - lastStreamDist) < 220 &&
        tileQueue.length === 0 && microblockQueue.length === 0 && landmarkQueue.length === 0) {
      return;
    }
    lastStreamX = tx;
    lastStreamZ = tz;
    lastStreamDist = camState.goalDist;

    const budget = getStreamBudget();

    // 1. Unload distant tiles beyond unloadRadiusM cleanly
    const toUnload = [];
    loadedTiles.forEach((entry, tid) => {
      const d = Math.hypot(entry.tile.center_x - tx, entry.tile.center_z - tz);
      if (d > budget.unloadRadiusM) toUnload.push({ tid, d });
    });
    toUnload.forEach(item => disposeTileFromVRAM(item.tid));

    // 2. Gather ready tiles sorted by frustum-weighted distance
    const candidates = [];
    for (let i = 0; i < worldData.tiles.length; i++) {
      const t = worldData.tiles[i];
      const d = Math.hypot(t.center_x - tx, t.center_z - tz);
      if (t.glb_url && d <= budget.streamRadiusM) {
        candidates.push({ t, d, wd: viewWeightedDist(t.center_x, t.center_z) });
      }
    }
    candidates.sort((a, b) => a.wd - b.wd);

    // Trim queue of tiles that drifted out of unloadRadiusM
    for (let i = tileQueue.length - 1; i >= 0; i--) {
      const qt = tileQueue[i];
      if (Math.hypot(qt.center_x - tx, qt.center_z - tz) > budget.unloadRadiusM) {
        queuedIds.delete(qt.tile_id);
        tileQueue.splice(i, 1);
      }
    }

    const desired = candidates.slice(0, budget.maxActiveTiles);

    // Instant Satellite Underlay: load lightweight ~30KB satellite ground for ALL nearby unloaded tiles immediately (ZERO brown void!)
    const satCandidates = [];
    for (let i = 0; i < worldData.tiles.length; i++) {
      const t = worldData.tiles[i];
      if (loadedTiles.has(t.tile_id)) continue;
      const d = Math.hypot(t.center_x - tx, t.center_z - tz);
      if (d > budget.satRadiusM) {
        removeSatPlaneForTile(t.tile_id);
      } else if (t.satellite_url && !satTilesLoaded.has(t.tile_id)) {
        satCandidates.push({ t, d });
      }
    }
    if (satCandidates.length > 0) {
      satCandidates.sort((a, b) => a.d - b.d);
      const satBatch = Math.min(12, satCandidates.length);
      for (let i = 0; i < satBatch; i++) ensureSatPlaneForTile(satCandidates[i].t);
    }

    if (loadedTiles.size + desired.filter(c => !loadedTiles.has(c.t.tile_id)).length > budget.maxActiveTiles) {
      const loadedRanked = Array.from(loadedTiles.values())
        .map(e => ({ tid: e.tile.tile_id, d: Math.hypot(e.tile.center_x - tx, e.tile.center_z - tz) }))
        .sort((a, b) => b.d - a.d);
      const maxDesiredD = desired.length ? desired[desired.length - 1].d : 0;
      while (loadedTiles.size >= budget.maxActiveTiles && loadedRanked.length > 0) {
        const far = loadedRanked.shift();
        if (far.d > maxDesiredD + 500) disposeTileFromVRAM(far.tid);
        else break;
      }
    }

    desired.forEach(({ t }) => enqueueTileLoad(t));
    pumpTileQueue();
    queueNearbyLandmarks(budget.lmRadiusM);
    queueNearbyMicroblocks(budget.mbStreamRadiusM);
    queueNearbyTrafficTiles(budget.trfStreamRadiusM);
    if (pbrStudio && pbrStudio.refreshUltraHdSatellite) {
      pbrStudio.refreshUltraHdSatellite(camState.goalTarget, loadedTiles, loadedMicroblocks, false);
    }
    updateMinimapHighlight();
  }

  function pumpTileQueue() {
    if (isUserActivelyDragging()) return;
    const budget = getStreamBudget();
    while (
      activeLoads < MAX_CONCURRENT_TILE_LOADS &&
      getTotalActiveLoads() < MAX_TOTAL_CONCURRENT_LOADS &&
      tileQueue.length > 0 &&
      loadedTiles.size + activeLoads < budget.maxActiveTiles
    ) {
      tileQueue.sort((a, b) => viewWeightedDist(a.center_x, a.center_z) - viewWeightedDist(b.center_x, b.center_z));
      const nextTile = tileQueue.shift();
      loadSingleTileAsync(nextTile);
    }
    updateStreamBanner();
  }

  // ==================== 5B. 3-TIER FRUSTUM-CULLED TROPICAL TREES ====================
  const _treeDummy = new THREE.Object3D();

  function chooseTreeLodForDistance(dCam) {
    const lodScale = Math.max(0.42, getAdaptiveLodScale());
    const effD = dCam / lodScale;
    const isSmooth = qualityState.tier === 'mobile' || (qualityState.tier === 'auto' && deviceProfile.isMobile);
    if (isSmooth) {
      return effD < 1450 ? 1 : 2;
    }
    if (qualityState.tier === 'ultra') {
      if (effD < 1800) return 0;
      if (effD < 3800) return 1;
      return 2;
    }
    if (effD < 1200) return 0;
    if (effD < 2700) return 1;
    return 2;
  }

  function chooseTreeDensityRatio(dCam) {
    const lodScale = getAdaptiveLodScale();
    const adaptiveMult = qaPaused ? 1.0 : (0.40 + 0.60 * lodScale);
    const isSmooth = qualityState.tier === 'mobile';
    let base = 1.0;
    if (qualityState.tier === 'ultra') {
      base = dCam < 2800 ? 1.0 : (dCam < 4800 ? 0.72 : 0.45);
    } else if (isSmooth) {
      base = dCam < 1300 ? 0.85 : (dCam < 2700 ? 0.48 : 0.24);
    } else {
      base = dCam < 1850 ? 1.0 : (dCam < 3300 ? 0.60 : 0.28);
    }
    return Math.max(0.15, Math.min(1.0, base * adaptiveMult));
  }

  function rebuildTileTreesFromData(liveEntry, forcedLod) {
    if (!liveEntry || liveEntry.disposed || !liveEntry.treeData) return;
    if (liveEntry.treeGroup) {
      if (liveEntry.treeGroup.parent) liveEntry.treeGroup.parent.remove(liveEntry.treeGroup);
      liveEntry.treeGroup.traverse(obj => { if (obj.isInstancedMesh) obj.dispose(); });
      totalTreesCount = Math.max(0, totalTreesCount - (liveEntry.treeCount || 0));
    }

    const { bySpecies, count } = liveEntry.treeData;
    const useProto = Boolean(pbrStudio && pbrStudio.treePrototypes && pbrStudio.treePrototypes.ready);
    const tileTreeGroup = new THREE.Group();
    const treeMeshes = [];

    if (useProto) {
      const proto = pbrStudio.treePrototypes;
      const dCam = camera.position.distanceTo(liveEntry.tileCenter);
      const lod = typeof forcedLod === 'number' ? forcedLod : chooseTreeLodForDistance(dCam);
      const geoSet = lod === 0 ? proto.geometriesLOD0 : (lod === 1 ? proto.geometriesLOD1 : (proto.geometriesLOD2 || proto.geometriesLOD1));
      const mat = lod === 2 && proto.materialLOD2 ? proto.materialLOD2 : proto.material;
      liveEntry.treeLod = lod;
      const ratio = chooseTreeDensityRatio(dCam);

      bySpecies.forEach((arr, sp) => {
        if (!arr.length) return;
        const inst = new THREE.InstancedMesh(geoSet[sp], mat, arr.length);
        inst.castShadow = false;
        inst.receiveShadow = lod < 2;
        inst.frustumCulled = false; // Tile-level bounding sphere culling handles visibility in 0.001ms!
        const bias = proto.speciesScaleBias[sp] || 0.7;
        for (let idx = 0; idx < arr.length; idx++) {
          const t = arr[idx];
          _treeDummy.position.set(t.x, t.y - 0.15, t.z);
          _treeDummy.rotation.set(0, t.rotY, 0);
          _treeDummy.scale.setScalar(t.scale * bias);
          _treeDummy.updateMatrix();
          inst.setMatrixAt(idx, _treeDummy.matrix);
        }
        inst.instanceMatrix.needsUpdate = true;
        inst.userData.fullCount = arr.length;
        inst.count = Math.max(1, Math.round(arr.length * ratio));
        tileTreeGroup.add(inst);
        treeMeshes.push(inst);
      });
      liveEntry.treeFallback = false;
    } else {
      const trunkInst = new THREE.InstancedMesh(treeTrunkGeo, sharedTrunkMat, count);
      trunkInst.castShadow = false;
      trunkInst.receiveShadow = false;
      trunkInst.frustumCulled = false;
      let tIdx = 0;
      bySpecies.forEach((arr, sp) => {
        if (!arr.length) return;
        const inst = new THREE.InstancedMesh(treeCanopyGeo, sharedCanopyMats[sp], arr.length);
        inst.castShadow = false;
        inst.receiveShadow = false;
        inst.frustumCulled = false;
        for (let idx = 0; idx < arr.length; idx++) {
          const t = arr[idx];
          _treeDummy.position.set(t.x, t.y, t.z);
          _treeDummy.rotation.set(0, t.rotY, 0);
          _treeDummy.scale.setScalar(t.scale);
          _treeDummy.updateMatrix();
          inst.setMatrixAt(idx, _treeDummy.matrix);
          trunkInst.setMatrixAt(tIdx++, _treeDummy.matrix);
        }
        inst.instanceMatrix.needsUpdate = true;
        inst.userData.fullCount = arr.length;
        tileTreeGroup.add(inst);
        treeMeshes.push(inst);
      });
      trunkInst.instanceMatrix.needsUpdate = true;
      trunkInst.userData.fullCount = count;
      tileTreeGroup.add(trunkInst);
      treeMeshes.push(trunkInst);
      liveEntry.treeFallback = true;
    }

    freezeStaticHierarchy(tileTreeGroup);
    groups.trees.add(tileTreeGroup);
    liveEntry.treeGroup = tileTreeGroup;
    liveEntry.treeMeshes = treeMeshes;
    liveEntry.treeCount = count;
    totalTreesCount += count;
    const treesEl = document.getElementById('stat-trees');
    if (treesEl) treesEl.textContent = totalTreesCount.toLocaleString('vi-VN');
  }

  // Deterministic uniform shuffle so InstancedMesh.count thinning preserves even spatial foliage across the tile!
  function deterministicUniformShuffle(arr) {
    let seed = 1337 + arr.length * 17;
    for (let i = arr.length - 1; i > 0; i--) {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      const j = seed % (i + 1);
      const tmp = arr[i];
      arr[i] = arr[j];
      arr[j] = tmp;
    }
  }

  // Fast Tile-Level Frustum Culling + Dynamic 3-Tier Tree LOD & Density Update (~0.02ms/frame!)
  const _projScreenMatrix = new THREE.Matrix4();
  const _camFrustum = new THREE.Frustum();
  let lastTreeLodSweepAt = 0;

  function updateTreeFrustumAndLods(now) {
    _projScreenMatrix.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    _camFrustum.setFromProjectionMatrix(_projScreenMatrix);
    const lodScale = getAdaptiveLodScale();

    // Tile-level Frustum & Adaptive Distance Culling cho LOD3 Microblocks
    if (loadedMicroblocks.size > 0) {
      const maxMbVisDist = qaPaused ? 1e9 : 2350 * (0.50 + 0.50 * lodScale);
      loadedMicroblocks.forEach(entry => {
        if (!entry || !entry.sphere || !entry.meshes || !entry.meshes.length) return;
        const dx = (entry.mb ? entry.mb.center_x : entry.sphere.center.x) - camera.position.x;
        const dz = (entry.mb ? entry.mb.center_z : entry.sphere.center.z) - camera.position.z;
        const distOk = qaPaused || (dx * dx + dz * dz) <= maxMbVisDist * maxMbVisDist;
        const inView = distOk && _camFrustum.intersectsSphere(entry.sphere);
        if (entry.visible !== inView) {
          entry.visible = inView;
          for (let i = 0; i < entry.meshes.length; i++) {
            entry.meshes[i].visible = inView;
          }
        }
      });
    }

    // Tile-level Frustum & Distance Culling cho Traffic Detail Tiles
    if (loadedTrafficTiles.size > 0) {
      const showTrfDist = qaPaused || camState.dist <= 3600;
      loadedTrafficTiles.forEach(entry => {
        if (!entry || !entry.sphere || !entry.meshes || !entry.meshes.length) return;
        const inView = showTrfDist && _camFrustum.intersectsSphere(entry.sphere);
        if (entry.visible !== inView) {
          entry.visible = inView;
          for (let i = 0; i < entry.meshes.length; i++) {
            entry.meshes[i].visible = inView;
          }
        }
      });
    }

    // Frustum & Adaptive Distance Culling cho Landmarks (giu cau & thap cao tang trong tam nhin)
    if (loadedLandmarkEntries.length > 0) {
      const maxLmDist = qaPaused ? 1e9 : 3400 * (0.55 + 0.45 * lodScale);
      const maxLmDistSq = maxLmDist * maxLmDist;
      for (let i = 0; i < loadedLandmarkEntries.length; i++) {
        const le = loadedLandmarkEntries[i];
        const a = le.anchor;
        const isSkylineOrBridge = !a || (a.height_m >= 140) || (typeof a.id === 'string' && a.id.startsWith('cau_'));
        let distOk = true;
        if (!qaPaused && !isSkylineOrBridge && a) {
          const dx = a.x - camera.position.x;
          const dz = a.z - camera.position.z;
          distOk = (dx * dx + dz * dz) <= maxLmDistSq;
        }
        const inView = distOk && _camFrustum.intersectsSphere(le.sphere);
        if (le.visible !== inView) {
          le.visible = inView;
          le.scene.visible = inView;
        }
      }
    }

    if (!layerVisible.trees || loadedTiles.size === 0) return;

    const doLodSweep = (now - lastTreeLodSweepAt > 380) || qaPaused;
    if (doLodSweep) lastTreeLodSweepAt = now;

    const protoReady = Boolean(pbrStudio && pbrStudio.treePrototypes && pbrStudio.treePrototypes.ready);
    const proto = protoReady ? pbrStudio.treePrototypes : null;
    let swappedOneLod = false;

    loadedTiles.forEach(entry => {
      if (entry.disposed || !entry.treeGroup) return;
      const inFrustum = _camFrustum.intersectsSphere(entry.tileSphere);
      entry.treeGroup.visible = inFrustum;
      if (!inFrustum || !doLodSweep) return;

      const dCam = camera.position.distanceTo(entry.tileCenter);
      const ratio = chooseTreeDensityRatio(dCam);
      if (entry.treeMeshes) {
        for (let i = 0; i < entry.treeMeshes.length; i++) {
          const im = entry.treeMeshes[i];
          const fc = im.userData.fullCount || im.count;
          im.count = Math.max(1, Math.round(fc * ratio));
        }
      }

      if (protoReady && !entry.treeFallback && (qaPaused || !swappedOneLod) && entry.treeMeshes) {
        const desiredLod = chooseTreeLodForDistance(dCam);
        const curLod = entry.treeLod ?? 0;
        const shouldSwitch = qaPaused
          ? (desiredLod !== curLod)
          : ((desiredLod < curLod && (curLod === 2 ? dCam < 2450 : dCam < 1050)) ||
             (desiredLod > curLod && (curLod === 0 ? dCam > 1380 : dCam > 2950)));
        if (shouldSwitch) {
          const geoSet = desiredLod === 0 ? proto.geometriesLOD0 : (desiredLod === 1 ? proto.geometriesLOD1 : (proto.geometriesLOD2 || proto.geometriesLOD1));
          const mat = desiredLod === 2 && proto.materialLOD2 ? proto.materialLOD2 : proto.material;
          let idx = 0;
          entry.treeData.bySpecies.forEach((arr, sp) => {
            if (!arr.length) return;
            const im = entry.treeMeshes[idx++];
            if (im) {
              im.geometry = geoSet[sp];
              im.material = mat;
              im.receiveShadow = desiredLod < 2;
            }
          });
          entry.treeLod = desiredLod;
          swappedOneLod = true;
        }
      }
    });
  }

  function loadScatterBin(tile) {
    if (!tile.scatter_url) return;
    const nearbyCutouts = getCutoutsForTile(tile);
    const isTsnTile = tile.tile_id === 'T_W02_N02' || tile.tile_id === 'T_W02_N03' || tile.tile_id === 'T_W03_N02' || tile.tile_id === 'T_W01_N02';
    fetch(tile.scatter_url)
      .then(r => (r.ok ? r.arrayBuffer() : null))
      .then(buf => {
        const currentEntry = loadedTiles.get(tile.tile_id);
        if (!currentEntry || currentEntry.disposed || !buf || buf.byteLength < 16) return;
        const dv = new DataView(buf);
        const rawCount = dv.getUint32(12, true);
        if (!rawCount || buf.byteLength < 16 + rawCount * 24) return;
        const bySpecies = [[], [], [], []];
        let keptCount = 0;
        for (let i = 0; i < rawCount; i++) {
          const off = 16 + i * 24;
          const x = dv.getFloat32(off, true);
          const y = dv.getFloat32(off + 4, true);
          const z = dv.getFloat32(off + 8, true);
          if (isTsnTile && x >= -6030 && x <= -2460 && z >= -5480 && z <= -3540) continue;
          if (nearbyCutouts.length > 0) {
            let blocked = false;
            for (let k = 0; k < nearbyCutouts.length; k++) {
              const co = nearbyCutouts[k];
              const dx = x - co.x;
              const dz = z - co.z;
              if (dx * dx + dz * dz <= co.r2) { blocked = true; break; }
            }
            if (blocked) continue;
          }
          const rotY = dv.getFloat32(off + 12, true);
          const scale = Math.max(0.35, Math.min(2.2, dv.getFloat32(off + 16, true)));
          const sp = dv.getUint32(off + 20, true) % 4;
          bySpecies[sp].push({ x, y, z, rotY, scale });
          keptCount++;
        }
        for (let sp = 0; sp < 4; sp++) deterministicUniformShuffle(bySpecies[sp]);

        enqueueSceneCommit(25, () => {
          const liveEntry = loadedTiles.get(tile.tile_id);
          if (!liveEntry || liveEntry.disposed) return;
          liveEntry.treeData = { bySpecies, count: keptCount };
          rebuildTileTreesFromData(liveEntry);
        }, 'trees');
      })
      .catch(() => {});
  }

  function getCutoutsForTile(tile) {
    if (!worldData || !worldData.landmarks || !tile || !tile.bounds) return [];
    const b = tile.bounds;
    const out = [];
    for (let i = 0; i < worldData.landmarks.length; i++) {
      const lm = worldData.landmarks[i];
      const r = lm.cutout_radius_m || 0;
      if (r <= 0) continue;
      if (lm.x >= b.x_min - r && lm.x <= b.x_max + r && lm.z >= b.z_min - r && lm.z <= b.z_max + r) {
        const obb = Array.isArray(lm.obb_cutout) && lm.obb_cutout.length === 3 ? lm.obb_cutout : null;
        if (obb && obb[0] > 0 && obb[1] > 0) {
          const rotY = obb[2] || 0;
          out.push({ x: lm.x, z: lm.z, r2: r * r, hx: obb[0], hz: obb[1], cosR: Math.cos(rotY), sinR: Math.sin(rotY) });
        } else {
          out.push({ x: lm.x, z: lm.z, r2: r * r });
        }
      }
    }
    return out;
  }

  function getCoveredMicroblockBoxesForTile(tileId) {
    if (!tileId || !loadedMicroblocks.size) return [];
    const boxes = [];
    loadedMicroblocks.forEach(entry => {
      if (entry.mb && entry.mb.parent_tile_id === tileId && entry.mb.bounds) {
        boxes.push(entry.mb.bounds);
      }
    });
    return boxes;
  }

  // Non-Destructive Reversible Parent Cutout Sync (Zero Parent Tile Re-Download Flash!)
  function syncParentTileCutouts(parentTileId) {
    if (!parentTileId || !pbrStudio || !pbrStudio.syncMeshBoxFilter) return;
    const entry = loadedTiles.get(parentTileId);
    if (!entry || entry.disposed) return;
    const activeBoxes = getCoveredMicroblockBoxesForTile(parentTileId);
    for (let i = 0; i < entry.meshes.length; i++) {
      const mesh = entry.meshes[i];
      if (mesh.userData && mesh.userData.layer === 'water') continue;
      pbrStudio.syncMeshBoxFilter(mesh, activeBoxes, null);
    }
  }

  function loadSingleTileAsync(tile) {
    activeLoads++;
    gltfLoader.load(
      withAssetVer(tile.glb_url),
      gltf => {
        enqueueSceneCommit(10, () => {
          activeLoads--;
          queuedIds.delete(tile.tile_id);

          const budget = getStreamBudget();
          const d = Math.hypot(tile.center_x - camState.goalTarget.x, tile.center_z - camState.goalTarget.z);
          if (d > budget.unloadRadiusM + 1000) {
            gltf.scene.traverse(obj => {
              if (obj.isMesh) {
                if (obj.geometry) obj.geometry.dispose();
                const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
                mats.forEach(m => m && m.dispose());
              }
            });
            pumpTileQueue();
            return;
          }

          if (loadedTiles.has(tile.tile_id)) {
            pumpTileQueue();
            return;
          }

          removeSatPlaneForTile(tile.tile_id);
          const nearbyCutouts = getCutoutsForTile(tile);
          const coveredBoxes = getCoveredMicroblockBoxesForTile(tile.tile_id);
          const rawBuildings = [];
          const rawOther = [];
          gltf.scene.traverse(obj => {
            if (obj.isMesh) {
              const layer = classifyMeshLayer(obj.name || (obj.parent && obj.parent.name) || '');
              if (layer === 'buildings') rawBuildings.push(obj);
              else rawOther.push({ mesh: obj, layer });
            }
          });

          const tileCenter = new THREE.Vector3(tile.center_x, 14, tile.center_z);
          const entry = {
            tile,
            tileCenter,
            tileSphere: new THREE.Sphere(tileCenter, 1480),
            meshes: [],
            treeGroup: null,
            treeMeshes: null,
            treeCount: 0,
            treeData: null,
            treeLod: 0,
            treeFallback: false,
            lastUsedAt: performance.now(),
            disposed: false,
          };

          // Per-tile merged building & roof upgrade (cuts building draw calls ~65%!)
          if (pbrStudio && pbrStudio.upgradeTileBuildingMeshes && rawBuildings.length > 0) {
            const upgraded = pbrStudio.upgradeTileBuildingMeshes(rawBuildings, tile.tile_id, nearbyCutouts, coveredBoxes);
            for (let i = 0; i < upgraded.length; i++) {
              const um = upgraded[i];
              um.userData.layer = 'buildings';
              freezeStaticObject(um);
              groups.buildings.add(um);
              entry.meshes.push(um);
            }
          } else {
            rawBuildings.forEach(mesh => {
              mesh.userData.layer = 'buildings';
              freezeStaticObject(mesh);
              groups.buildings.add(mesh);
              entry.meshes.push(mesh);
            });
          }

          const waterMeshes = [];
          const terrainMeshes = [];
          const roadMeshes = [];
          rawOther.forEach(({ mesh, layer }) => {
            if (pbrStudio && layer === 'water') {
              mesh.updateWorldMatrix(true, false);
              pbrStudio.upgradeWaterMesh(mesh);
              mesh.userData.layer = 'water';
              freezeStaticObject(mesh);
              groups.water.add(mesh);
              entry.meshes.push(mesh);
              waterMeshes.push(mesh);
            } else if (pbrStudio && layer === 'roads') {
              mesh.updateWorldMatrix(true, false);
              pbrStudio.upgradeRoadMesh(mesh);
              if (coveredBoxes.length) pbrStudio.syncMeshBoxFilter(mesh, coveredBoxes, null);
              mesh.userData.layer = 'roads';
              freezeStaticObject(mesh);
              groups.roads.add(mesh);
              entry.meshes.push(mesh);
              roadMeshes.push(mesh);
            } else {
              mesh.updateWorldMatrix(true, false);
              if (pbrStudio && coveredBoxes.length) pbrStudio.syncMeshBoxFilter(mesh, coveredBoxes, null);
              mesh.castShadow = false;
              mesh.receiveShadow = true;
              if (mesh.material) {
                const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
                mats.forEach(m => {
                  if (m.map) m.map.anisotropy = Math.min(16, renderer.capabilities.getMaxAnisotropy ? renderer.capabilities.getMaxAnisotropy() : 8);
                  m.roughness = 0.94;
                  m.metalness = 0.0;
                  m.envMapIntensity = 0.42;
                });
              }
              mesh.userData.layer = layer;
              freezeStaticObject(mesh);
              groups[layer].add(mesh);
              entry.meshes.push(mesh);
              if (layer === 'terrain') terrainMeshes.push(mesh);
            }
          });

          if (pbrStudio && waterMeshes.length > 0 && pbrStudio.registerTileWaterMask) {
            pbrStudio.registerTileWaterMask(tile.tile_id, waterMeshes, tile.bounds);
            if (pbrStudio.carveTerrainMeshForWater) {
              terrainMeshes.forEach(tm => pbrStudio.carveTerrainMeshForWater(tm, tile.tile_id));
              loadedMicroblocks.forEach(mbEntry => {
                if (mbEntry.mb && mbEntry.mb.parent_tile_id === tile.tile_id) {
                  mbEntry.meshes.forEach(mm => {
                    if (mm.userData && mm.userData.layer === 'terrain') {
                      pbrStudio.carveTerrainMeshForWater(mm, tile.tile_id);
                    }
                  });
                }
              });
            }
            if (pbrStudio.carveRoadMeshOverWater) {
              roadMeshes.forEach(rm => pbrStudio.carveRoadMeshOverWater(rm, tile.tile_id));
              loadedMicroblocks.forEach(mbEntry => {
                if (mbEntry.mb && mbEntry.mb.parent_tile_id === tile.tile_id) {
                  mbEntry.meshes.forEach(mm => {
                    if (mm.userData && mm.userData.layer === 'roads') {
                      pbrStudio.carveRoadMeshOverWater(mm, tile.tile_id);
                    }
                  });
                }
              });
            }
          }

          loadedTiles.set(tile.tile_id, entry);
          if (pbrStudio && pbrStudio.refreshUltraHdSatellite) {
            pbrStudio.refreshUltraHdSatellite(camState.goalTarget, loadedTiles, loadedMicroblocks, false);
          }
          markShadowDirty(false);
          loadScatterBin(tile);
          updateStatsUI();
          updateMinimapHighlight();
          pumpTileQueue();
        }, 'tile');
      },
      undefined,
      () => {
        activeLoads--;
        queuedIds.delete(tile.tile_id);
        pumpTileQueue();
      }
    );
  }

  // ==================== 5C. LOD3 MICROBLOCKS STREAMER ====================
  const loadedMicroblocks = new Map();
  const queuedMicroblocks = new Set();
  const microblockQueue = [];
  let activeMbLoads = 0;

  function disposeMicroblockFromVRAM(blockId) {
    const entry = loadedMicroblocks.get(blockId);
    if (!entry) return;
    if (pbrStudio && pbrStudio.releaseUltraHdSat) pbrStudio.releaseUltraHdSat(blockId);
    entry.meshes.forEach(mesh => {
      if (mesh.parent) mesh.parent.remove(mesh);
      if (mesh.geometry) mesh.geometry.dispose();
      const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
      mats.forEach(m => {
        if (!m || (m.userData && m.userData.isStudioShared)) return;
        ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'aoMap'].forEach(k => {
          if (m[k] && typeof m[k].dispose === 'function') m[k].dispose();
        });
        nightGlowMats.delete(m);
        m.dispose();
      });
    });
    loadedMicroblocks.delete(blockId);
    markShadowDirty(false);
  }

  function queueNearbyMicroblocks(radiusM) {
    if (!worldData || !worldData.microblocks || !worldData.microblocks.length) return;
    const budget = getStreamBudget();
    const tx = camState.goalTarget.x;
    const tz = camState.goalTarget.z;
    const streamR = radiusM || budget.mbStreamRadiusM;
    const unloadR = budget.mbUnloadRadiusM;
    const parentsChanged = new Set();

    const toUnloadMb = [];
    loadedMicroblocks.forEach((entry, bid) => {
      const d = Math.hypot(entry.mb.center_x - tx, entry.mb.center_z - tz);
      if (d > unloadR) toUnloadMb.push({ bid, pid: entry.mb.parent_tile_id });
    });
    toUnloadMb.forEach(({ bid, pid }) => {
      disposeMicroblockFromVRAM(bid);
      if (pid && loadedTiles.has(pid)) parentsChanged.add(pid);
    });

    for (let i = microblockQueue.length - 1; i >= 0; i--) {
      const qmb = microblockQueue[i];
      if (Math.hypot(qmb.center_x - tx, qmb.center_z - tz) > unloadR) {
        queuedMicroblocks.delete(qmb.block_id);
        microblockQueue.splice(i, 1);
      }
    }

    const candidates = [];
    worldData.microblocks.forEach(mb => {
      if (!mb.glb_url) return;
      const d = Math.hypot(mb.center_x - tx, mb.center_z - tz);
      if (d <= streamR) candidates.push({ mb, d, wd: viewWeightedDist(mb.center_x, mb.center_z) });
    });
    candidates.sort((a, b) => a.wd - b.wd);
    const desired = candidates.slice(0, budget.maxActiveMicroblocks);

    const neededNew = desired.filter(c => !loadedMicroblocks.has(c.mb.block_id)).length;
    if (loadedMicroblocks.size + neededNew > budget.maxActiveMicroblocks) {
      const rankedLoaded = Array.from(loadedMicroblocks.values())
        .map(e => ({ bid: e.mb.block_id, pid: e.mb.parent_tile_id, d: Math.hypot(e.mb.center_x - tx, e.mb.center_z - tz) }))
        .sort((a, b) => b.d - a.d);
      const maxDesiredD = desired.length ? desired[desired.length - 1].d : 0;
      while (loadedMicroblocks.size + neededNew > budget.maxActiveMicroblocks && rankedLoaded.length > 0) {
        const far = rankedLoaded.shift();
        if (far.d > maxDesiredD + 350) {
          disposeMicroblockFromVRAM(far.bid);
          if (far.pid && loadedTiles.has(far.pid)) parentsChanged.add(far.pid);
        } else {
          break;
        }
      }
    }

    // Instant non-destructive cutout restore on parent tiles (~1ms, ZERO GLB re-download!)
    parentsChanged.forEach(pid => syncParentTileCutouts(pid));

    desired.forEach(({ mb }) => {
      if (!loadedMicroblocks.has(mb.block_id) && !queuedMicroblocks.has(mb.block_id)) {
        queuedMicroblocks.add(mb.block_id);
        microblockQueue.push(mb);
      }
    });
    pumpMicroblockQueue();
  }

  function pumpMicroblockQueue() {
    if (isUserActivelyDragging()) return;
    const budget = getStreamBudget();
    while (
      activeMbLoads < MAX_CONCURRENT_MB_LOADS &&
      getTotalActiveLoads() < MAX_TOTAL_CONCURRENT_LOADS &&
      microblockQueue.length > 0 &&
      loadedMicroblocks.size + activeMbLoads < budget.maxActiveMicroblocks
    ) {
      microblockQueue.sort((a, b) => viewWeightedDist(a.center_x, a.center_z) - viewWeightedDist(b.center_x, b.center_z));
      const mb = microblockQueue.shift();
      activeMbLoads++;
      gltfLoader.load(
        withAssetVer(mb.glb_url),
        gltf => {
          enqueueSceneCommit(15, () => {
            activeMbLoads--;
            queuedMicroblocks.delete(mb.block_id);
            const curBudget = getStreamBudget();
            const dNow = Math.hypot(mb.center_x - camState.goalTarget.x, mb.center_z - camState.goalTarget.z);
            if (dNow > curBudget.mbUnloadRadiusM) {
              gltf.scene.traverse(obj => {
                if (obj.isMesh) {
                  if (obj.geometry) obj.geometry.dispose();
                  const mats = Array.isArray(obj.material) ? obj.material : (obj.material ? [obj.material] : []);
                  mats.forEach(m => {
                    if (m && !(m.userData && m.userData.isStudioShared)) m.dispose();
                  });
                }
              });
              pumpMicroblockQueue();
              return;
            }
            if (loadedMicroblocks.has(mb.block_id)) {
              pumpMicroblockQueue();
              return;
            }
            const nearbyCutouts = getCutoutsForTile(mb);
            let bldgMeshes = [];
            const nonBldgMeshes = [];
            gltf.scene.traverse(obj => {
              if (obj.isMesh) {
                const layer = classifyMeshLayer(obj.name || (obj.parent && obj.parent.name) || '');
                if (layer === 'buildings') bldgMeshes.push(obj);
                else nonBldgMeshes.push({ mesh: obj, layer });
              }
            });
            const entry = {
              mb,
              meshes: [],
              sphere: new THREE.Sphere(new THREE.Vector3(mb.center_x, 30, mb.center_z), 360),
              visible: true,
            };

            if (bldgMeshes.length > 0 && pbrStudio && pbrStudio.filterMicroblockBuildingGroup) {
              bldgMeshes = pbrStudio.filterMicroblockBuildingGroup(bldgMeshes, nearbyCutouts);
            }

            nonBldgMeshes.forEach(({ mesh, layer }) => {
              mesh.updateWorldMatrix(true, false);
              if (layer === 'terrain' && pbrStudio && pbrStudio.carveTerrainMeshForWater) {
                pbrStudio.carveTerrainMeshForWater(mesh, mb.parent_tile_id);
              }
              if (pbrStudio && pbrStudio.enhanceMicroblockMesh) {
                const keep = pbrStudio.enhanceMicroblockMesh(mesh, layer, nearbyCutouts, registerNightMaterial, true);
                if (!keep) {
                  if (mesh.geometry) mesh.geometry.dispose();
                  return;
                }
              }
              if (layer === 'roads' && pbrStudio && pbrStudio.carveRoadMeshOverWater) {
                pbrStudio.carveRoadMeshOverWater(mesh, mb.parent_tile_id);
              }
              mesh.userData.layer = layer;
              freezeStaticObject(mesh);
              groups[layer].add(mesh);
              entry.meshes.push(mesh);
            });

            bldgMeshes.forEach(mesh => {
              mesh.updateWorldMatrix(true, false);
              if (pbrStudio && pbrStudio.enhanceMicroblockMesh) {
                const keep = pbrStudio.enhanceMicroblockMesh(mesh, 'buildings', nearbyCutouts, registerNightMaterial, true);
                if (!keep) {
                  if (mesh.geometry) mesh.geometry.dispose();
                  return;
                }
              }
              mesh.userData.layer = 'buildings';
              freezeStaticObject(mesh);
              groups.buildings.add(mesh);
              entry.meshes.push(mesh);
            });
            loadedMicroblocks.set(mb.block_id, entry);
            // Non-destructive parent tile cutout synced right when microblock arrives!
            syncParentTileCutouts(mb.parent_tile_id);
            if (pbrStudio && pbrStudio.refreshUltraHdSatellite) {
              pbrStudio.refreshUltraHdSatellite(camState.goalTarget, loadedTiles, loadedMicroblocks, false);
            }
            markShadowDirty(false);
            updateStatsUI();
            updateStreamBanner();
            pumpMicroblockQueue();
          }, 'microblock');
        },
        undefined,
        () => {
          activeMbLoads--;
          queuedMicroblocks.delete(mb.block_id);
          pumpMicroblockQueue();
        }
      );
    }
    updateStreamBanner();
  }

  // ==================== 5C-2. 3D TRAFFIC DETAIL TILES STREAMER ====================
  const MAX_CONCURRENT_TRF_LOADS = 2;
  const loadedTrafficTiles = new Map();
  const queuedTrafficTiles = new Set();
  const trafficTileQueue = [];
  let activeTrfLoads = 0;

  function disposeTrafficTileFromVRAM(tileId) {
    const entry = loadedTrafficTiles.get(tileId);
    if (!entry) return;
    entry.meshes.forEach(mesh => {
      if (mesh.parent) mesh.parent.remove(mesh);
      if (mesh.geometry) mesh.geometry.dispose();
    });
    loadedTrafficTiles.delete(tileId);
  }

  function queueNearbyTrafficTiles(radiusM) {
    if (!worldData || !worldData.tiles || !worldData.tiles.length) return;
    const budget = getStreamBudget();
    const tx = camState.goalTarget.x;
    const tz = camState.goalTarget.z;
    const streamR = radiusM || budget.trfStreamRadiusM;
    const unloadR = budget.trfUnloadRadiusM;

    const toUnload = [];
    loadedTrafficTiles.forEach((entry, tid) => {
      const d = Math.hypot(entry.tile.center_x - tx, entry.tile.center_z - tz);
      if (d > unloadR) toUnload.push(tid);
    });
    toUnload.forEach(disposeTrafficTileFromVRAM);

    for (let i = trafficTileQueue.length - 1; i >= 0; i--) {
      const qt = trafficTileQueue[i];
      if (Math.hypot(qt.center_x - tx, qt.center_z - tz) > unloadR) {
        queuedTrafficTiles.delete(qt.tile_id);
        trafficTileQueue.splice(i, 1);
      }
    }

    const candidates = [];
    worldData.tiles.forEach(t => {
      if (!t.traffic_url) return;
      const d = Math.hypot(t.center_x - tx, t.center_z - tz);
      if (d <= streamR) candidates.push({ t, d });
    });
    candidates.sort((a, b) => a.d - b.d);
    const desired = candidates.slice(0, budget.maxActiveTrafficTiles);

    const neededNew = desired.filter(c => !loadedTrafficTiles.has(c.t.tile_id)).length;
    if (loadedTrafficTiles.size + neededNew > budget.maxActiveTrafficTiles) {
      const rankedLoaded = Array.from(loadedTrafficTiles.values())
        .map(e => ({ tid: e.tile.tile_id, d: Math.hypot(e.tile.center_x - tx, e.tile.center_z - tz) }))
        .sort((a, b) => b.d - a.d);
      const maxDesiredD = desired.length ? desired[desired.length - 1].d : 0;
      while (loadedTrafficTiles.size + neededNew > budget.maxActiveTrafficTiles && rankedLoaded.length > 0) {
        const far = rankedLoaded.shift();
        if (far.d > maxDesiredD + 400) disposeTrafficTileFromVRAM(far.tid);
        else break;
      }
    }

    desired.forEach(({ t }) => {
      if (!loadedTrafficTiles.has(t.tile_id) && !queuedTrafficTiles.has(t.tile_id)) {
        queuedTrafficTiles.add(t.tile_id);
        trafficTileQueue.push(t);
      }
    });
    pumpTrafficTileQueue();
  }

  function pumpTrafficTileQueue() {
    if (isUserActivelyDragging()) return;
    const budget = getStreamBudget();
    while (
      activeTrfLoads < MAX_CONCURRENT_TRF_LOADS &&
      getTotalActiveLoads() < MAX_TOTAL_CONCURRENT_LOADS &&
      trafficTileQueue.length > 0 &&
      loadedTrafficTiles.size + activeTrfLoads < budget.maxActiveTrafficTiles
    ) {
      const tx = camState.goalTarget.x;
      const tz = camState.goalTarget.z;
      trafficTileQueue.sort((a, b) => Math.hypot(a.center_x - tx, a.center_z - tz) - Math.hypot(b.center_x - tx, b.center_z - tz));
      const tile = trafficTileQueue.shift();
      activeTrfLoads++;
      gltfLoader.load(
        withAssetVer(tile.traffic_url),
        gltf => {
          enqueueSceneCommit(22, () => {
            activeTrfLoads--;
            queuedTrafficTiles.delete(tile.tile_id);
            const curB = getStreamBudget();
            const dNow = Math.hypot(tile.center_x - camState.goalTarget.x, tile.center_z - camState.goalTarget.z);
            if (dNow > curB.trfUnloadRadiusM || loadedTrafficTiles.has(tile.tile_id)) {
              gltf.scene.traverse(obj => {
                if (obj.isMesh && obj.geometry) obj.geometry.dispose();
              });
              pumpTrafficTileQueue();
              return;
            }
            const entry = {
              tile,
              meshes: [],
              sphere: new THREE.Sphere(new THREE.Vector3(tile.center_x, 15, tile.center_z), 1450),
              visible: true,
            };
            const rawMeshes = [];
            gltf.scene.traverse(obj => {
              if (obj.isMesh) rawMeshes.push(obj);
            });
            rawMeshes.forEach(obj => {
              obj.updateWorldMatrix(true, false);
              if (pbrStudio && pbrStudio.enhanceTrafficTileMesh) pbrStudio.enhanceTrafficTileMesh(obj);
              freezeStaticObject(obj);
              groups.trafficDetail.add(obj);
              entry.meshes.push(obj);
            });
            loadedTrafficTiles.set(tile.tile_id, entry);
            updateStatsUI();
            pumpTrafficTileQueue();
          }, 'traffic');
        },
        undefined,
        () => {
          activeTrfLoads--;
          queuedTrafficTiles.delete(tile.tile_id);
          pumpTrafficTileQueue();
        }
      );
    }
  }

  // ==================== 5D. HERO LANDMARKS STREAMER ====================
  const EXTRA_LANDMARK_ANCHORS = {
    saigon_centre_takashimaya: { id: 'saigon_centre_takashimaya', name: 'Saigon Centre (Takashimaya)', tile_id: 'T_E00_S00', x: 202.94, z: 734.36, ground_y: 7.053, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 193.0 },
    times_square_nguyen_hue: { id: 'times_square_nguyen_hue', name: 'Times Square Nguyễn Huệ', tile_id: 'T_E00_S00', x: 633.8, z: 643.9, ground_y: 8.341, plinth_offset: -0.5, rotation_y: 0.5189, scale_xz: 1.0, height_m: 164.9 },
    vinhomes_central_park_cluster: { id: 'vinhomes_central_park_cluster', name: 'Quần thể Vinhomes Central Park', tile_id: 'T_E01_N01', x: 2522.89, z: -1433.0, ground_y: 3.287, plinth_offset: -0.5, rotation_y: 0.1745, scale_xz: 1.0, height_m: 184.0 },
    cau_mong_heritage: { id: 'cau_mong_heritage', name: 'Cầu Móng Lịch sử', tile_id: 'T_E00_S01', x: 533.897, z: 1293.659, ground_y: 0.0, plinth_offset: 0.0, rotation_y: 0.0, scale_xz: 1.0, height_m: 14.5 },
    metro_line1_elevated_stations_viaduct: { id: 'metro_line1_elevated_stations_viaduct', name: 'Ga Trên Cao Tuyến Metro Số 1', tile_id: 'T_E01_N01', x: 2452.63, z: -1891.69, ground_y: 3.811, plinth_offset: -0.5, rotation_y: 2.063, scale_xz: 1.0, height_m: 32.0 },
    thuthiem_exhibition_and_tower: { id: 'thuthiem_exhibition_and_tower', name: 'Trung tâm Triển lãm & Tháp Thủ Thiêm', tile_id: 'T_E01_S00', x: 1409.5, z: 423.9, ground_y: 3.253, plinth_offset: -0.5, rotation_y: 2.9671, scale_xz: 1.0, height_m: 168.0 },
    crescent_mall_secc_pmh: { id: 'crescent_mall_secc_pmh', name: 'Crescent Mall & SECC Phú Mỹ Hưng', tile_id: 'T_E01_S03', x: 2212.13, z: 5605.95, ground_y: 2.151, plinth_offset: -0.5, rotation_y: 0.548, scale_xz: 1.0, height_m: 68.0 },
    tansonnhhat_airfield_full: { id: 'tansonnhhat_airfield_full', name: 'Cảng Hàng không Quốc tế Tân Sơn Nhất (T1/T2/T3)', tile_id: 'T_W02_N02', x: -4675.3, z: -4299.7, ground_y: 9.55, plinth_offset: -0.2, rotation_y: -0.0632, scale_xz: 1.0, height_m: 56.4 },
    cholon_heritage_cluster: { id: 'cholon_heritage_cluster', name: 'Quần thể Di sản Chợ Lớn – Chợ Bình Tây', tile_id: 'T_W02_S01', x: -4562.3, z: 2917.3, ground_y: 9.306, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 118.0 },
    vanphuc_binhloi_cluster: { id: 'vanphuc_binhloi_cluster', name: 'KĐT Vạn Phúc City – Cầu Bình Lợi – Cầu SG 2', tile_id: 'T_E01_N02', x: 1098.6, z: -4995.0, ground_y: 0.8, plinth_offset: -0.2, rotation_y: 0.0, scale_xz: 1.0, height_m: 50.3 },
    shtp_vnu_thuduc: { id: 'shtp_vnu_thuduc', name: 'Khu Công nghệ cao SHTP & ĐHQG TP.HCM', tile_id: 'T_E06_N05', x: 11060.7, z: -10627.8, ground_y: 21.0, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 57.1 },
    vinhomes_grandpark: { id: 'vinhomes_grandpark', name: 'Vinhomes Grand Park & Công viên Ánh sáng 36ha', tile_id: 'T_E07_N03', x: 15397.7, z: -6784.6, ground_y: 4.5, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 114.9 },
    damsen_aeon_west: { id: 'damsen_aeon_west', name: 'Đầm Sen – SVĐ Thống Nhất – Phú Thọ – AEON', tile_id: 'T_W03_S00', x: -5894.6, z: 560.2, ground_y: 9.924, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 60.0 },
    suoitien_metro_depot: { id: 'suoitien_metro_depot', name: 'KDL Văn hóa Suối Tiên & Depot Long Bình Metro 1', tile_id: 'T_E06_N05', x: 11318.3, z: -9600.5, ground_y: 17.33, plinth_offset: -0.5, rotation_y: 0.0, scale_xz: 1.0, height_m: 87.8 },
    catlai_port_south: { id: 'catlai_port_south', name: 'Cảng Quốc tế Tân Cảng Cát Lái & Khu Nam', tile_id: 'T_E05_S01', x: 10021.6, z: 2354.5, ground_y: 1.4, plinth_offset: -0.2, rotation_y: 0.0, scale_xz: 1.0, height_m: 113.2 },
  };

  const loadedLandmarks = new Set();
  const loadedLandmarkEntries = [];
  const queuedLandmarks = new Set();
  const landmarkQueue = [];
  let activeLmLoads = 0;

  function queueNearbyLandmarks(radiusM) {
    if (!worldData || !worldData.landmarks_assets || !worldData.landmarks_assets.length) return;
    const tx = camState.goalTarget.x;
    const tz = camState.goalTarget.z;

    worldData.landmarks_assets.forEach(item => {
      if (loadedLandmarks.has(item.name) || queuedLandmarks.has(item.name)) return;
      const id = item.name.replace(/\.glb$/i, '');
      const anchor = landmarksById.get(id);
      if (!anchor) return;
      const d = Math.hypot(anchor.x - tx, anchor.z - tz);
      const isSkylineIcon = (anchor.height_m || 0) >= 140;
      if (d <= radiusM || (isSkylineIcon && d <= radiusM * 1.85)) {
        queuedLandmarks.add(item.name);
        landmarkQueue.push({ item, anchor });
      }
    });
    pumpLandmarkQueue();
  }

  const HERO_LOD3_PRIORITY = new Set([
    'bitexco_financial_tower', 'landmark_81', 'nha_tho_duc_ba', 'cho_ben_thanh',
    'dinh_doc_lap', 'ubnd_tphcm', 'nha_hat_thanh_pho', 'buu_dien_trung_tam',
    'vietcombank_tower', 'saigon_marina_ifc', 'saigon_centre_takashimaya', 'cau_ba_son',
    'rex_hotel_saigon', 'sunwah_tower', 'saigon_prince_caravelle',
  ]);

  function pumpLandmarkQueue() {
    if (isUserActivelyDragging()) return;
    while (
      activeLmLoads < MAX_CONCURRENT_LM_LOADS &&
      getTotalActiveLoads() < MAX_TOTAL_CONCURRENT_LOADS + (activeLmLoads === 0 ? 1 : 0) &&
      landmarkQueue.length > 0
    ) {
      landmarkQueue.sort((a, b) => {
        const pa = HERO_LOD3_PRIORITY.has(a.anchor.id) ? 6000 : (a.anchor.height_m >= 160 ? 2500 : 0);
        const pb = HERO_LOD3_PRIORITY.has(b.anchor.id) ? 6000 : (b.anchor.height_m >= 160 ? 2500 : 0);
        return (viewWeightedDist(a.anchor.x, a.anchor.z) - pa) - (viewWeightedDist(b.anchor.x, b.anchor.z) - pb);
      });
      const next = landmarkQueue.shift();
      activeLmLoads++;
      gltfLoader.load(
        withAssetVer(next.item.url),
        gltf => {
          enqueueSceneCommit(8, () => {
            activeLmLoads--;
            queuedLandmarks.delete(next.item.name);
            loadedLandmarks.add(next.item.name);

            const anchor = next.anchor;
            const gy = typeof anchor.ground_y === 'number' ? anchor.ground_y : 4.2;
            const po = typeof anchor.plinth_offset === 'number' ? anchor.plinth_offset : 0;
            gltf.scene.position.set(anchor.x, gy + po, anchor.z);
            if (typeof anchor.rotation_y === 'number' && Math.abs(anchor.rotation_y) > 1e-5) {
              gltf.scene.rotation.y = anchor.rotation_y;
            }
            if (typeof anchor.scale_xz === 'number' && anchor.scale_xz > 0.35 && Math.abs(anchor.scale_xz - 1.0) > 1e-4) {
              gltf.scene.scale.set(anchor.scale_xz, 1.0, anchor.scale_xz);
            }
            if (pbrStudio) {
              pbrStudio.enhanceLandmarkScene(gltf.scene, registerNightMaterial, anchor.id);
            } else {
              gltf.scene.traverse(obj => {
                if (obj.isMesh) {
                  obj.castShadow = true;
                  obj.receiveShadow = true;
                  const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
                  mats.forEach(m => registerNightMaterial(m, true));
                }
              });
            }
            freezeStaticHierarchy(gltf.scene);
            const lmSphere = new THREE.Box3().setFromObject(gltf.scene).getBoundingSphere(new THREE.Sphere());
            if (!isFinite(lmSphere.radius) || lmSphere.radius < 20) {
              lmSphere.center.set(anchor.x, gy + (anchor.height_m || 40) * 0.5, anchor.z);
              lmSphere.radius = 220;
            }
            loadedLandmarkEntries.push({
              id: anchor.id,
              scene: gltf.scene,
              sphere: lmSphere,
              anchor,
              visible: true,
            });
            groups.buildings.add(gltf.scene);
            markShadowDirty(false);
            updateStatsUI();
            pumpLandmarkQueue();
          }, 'landmark');
        },
        undefined,
        () => {
          activeLmLoads--;
          queuedLandmarks.delete(next.item.name);
          pumpLandmarkQueue();
        }
      );
    }
  }

  // Merged 3-draw-call Tile Grid Overlay (replaces 143 individual THREE.Line draw calls + zero geometry leak!)
  function buildRing1GridAndSat(data) {
    while (groups.grid.children.length > 0) {
      const child = groups.grid.children[0];
      groups.grid.remove(child);
      if (child.geometry) child.geometry.dispose();
      if (child.material) child.material.dispose();
    }

    const buckets = {
      pending: { color: 0x64748b, opacity: 0.25, pts: [] },
      ring1:   { color: 0x10b981, opacity: 0.62, pts: [] },
      ring2:   { color: 0x38bdf8, opacity: 0.35, pts: [] },
      ring3:   { color: 0x94a3b8, opacity: 0.35, pts: [] },
    };

    data.tiles.forEach(tile => {
      const b = tile.bounds;
      const key = !tile.glb_url ? 'pending' : (tile.ring === 'RING_1' ? 'ring1' : (tile.ring === 'RING_3' ? 'ring3' : 'ring2'));
      const arr = buckets[key].pts;
      const y = 2.5;
      // 4 line segments per rectangle
      arr.push(b.x_min, y, b.z_min, b.x_max, y, b.z_min);
      arr.push(b.x_max, y, b.z_min, b.x_max, y, b.z_max);
      arr.push(b.x_max, y, b.z_max, b.x_min, y, b.z_max);
      arr.push(b.x_min, y, b.z_max, b.x_min, y, b.z_min);
    });

    Object.values(buckets).forEach(bk => {
      if (!bk.pts.length) return;
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.Float32BufferAttribute(bk.pts, 3));
      const mat = new THREE.LineBasicMaterial({ color: bk.color, transparent: true, opacity: bk.opacity });
      groups.grid.add(new THREE.LineSegments(geo, mat));
    });
  }

  // ==================== 6. ZERO-STACK DIRTY-CHECKED LANDMARK TAGS ====================
  const projVec = new THREE.Vector3();
  let lastLabelCamKey = '';
  let lastLabelUpdateAt = 0;

  const HERO_LABEL_PRIORITY = new Set([
    'landmark_81', 'bitexco_financial_tower', 'cau_ba_son', 'saigon_marina_ifc',
    'nha_tho_duc_ba', 'cho_ben_thanh', 'dinh_doc_lap', 'ubnd_tphcm',
    'nha_hat_thanh_pho', 'buu_dien_trung_tam', 'vietcombank_tower',
    'saigon_centre_takashimaya', 'ben_nha_rong', 'cau_thu_thiem',
    'tan_son_nhat_airport', 'grand_marina_saigon', 'the_metropole_thu_thiem',
    'sunwah_pearl', 'diamond_plaza', 'vinhomes_golden_river',
  ]);

  function formatShortLandmarkLabel(rawName) {
    let s = String(rawName || '').replace(/^LM\s+/i, '').trim();
    s = s.split(/\s*[—–(]/)[0].trim();
    if (s.length > 24) s = s.slice(0, 23).trim() + '…';
    return s || rawName;
  }

  function hideLabelItem(item) {
    if (!item.visible) return;
    item.el.style.opacity = '0';
    item.el.style.visibility = 'hidden';
    item.el.style.pointerEvents = 'none';
    item.visible = false;
  }

  function buildLabels(landmarks) {
    labelsOverlay.innerHTML = '';
    const sorted = [...landmarks].sort((a, b) => {
      const pa = HERO_LABEL_PRIORITY.has(a.id) ? 1000 : 0;
      const pb = HERO_LABEL_PRIORITY.has(b.id) ? 1000 : 0;
      return (pb + (b.height_m || 20)) - (pa + (a.height_m || 20));
    });
    labelItems = sorted.map(lm => {
      const isHero = HERO_LABEL_PRIORITY.has(lm.id);
      const el = document.createElement('div');
      el.className = isHero ? 'landmark-tag hero' : 'landmark-tag';
      el.textContent = formatShortLandmarkLabel(lm.name);
      el.title = lm.name;
      el.style.opacity = '0';
      el.style.visibility = 'hidden';
      el.style.pointerEvents = 'none';
      el.addEventListener('click', e => {
        e.stopPropagation();
        flyTo(lm.x, lm.z, Math.max(420, (lm.height_m || 40) * 4.5), (lm.height_m || 20) * 0.35 + (lm.ground_y || 4));
      });
      labelsOverlay.appendChild(el);
      return {
        lm,
        el,
        isHero,
        pos: new THREE.Vector3(lm.x, (lm.ground_y || 4) + (lm.height_m || 25) + 18, lm.z),
        visible: false,
        lastX: -9999,
        lastY: -9999,
      };
    });
    lastLabelCamKey = '';
  }

  function updateLabelsProjection(force, isInteracting) {
    if (!layerVisible.labels) {
      if (labelsOverlay.style.display !== 'none') labelsOverlay.style.display = 'none';
      return;
    }
    if (labelsOverlay.style.display === 'none') labelsOverlay.style.display = 'block';
    const nowLabel = performance.now();
    if (!force && isInteracting && (nowLabel - lastLabelUpdateAt < 30)) return;

    const w = window.innerWidth;
    const h = window.innerHeight;
    const panelOpen = controlPanel && !controlPanel.classList.contains('collapsed') && !deviceProfile.isMobile;
    const camKey = `${Math.round(camera.position.x * 2)}|${Math.round(camera.position.y * 2)}|${Math.round(camera.position.z * 2)}|${Math.round(camState.yaw * 500)}|${Math.round(camState.pitch * 500)}|${w}|${h}|${panelOpen ? 1 : 0}`;
    if (!force && camKey === lastLabelCamKey) return;
    lastLabelCamKey = camKey;
    lastLabelUpdateAt = nowLabel;

    const placedBoxes = [];
    const maxDist = deviceProfile.isMobile ? 6200 : 9000;
    const maxDistHeroSq = (maxDist * 1.45) * (maxDist * 1.45);
    const maxDistStdSq = (maxDist * 0.62) * (maxDist * 0.62);
    const maxVisible = deviceProfile.isMobile ? 5 : 10;
    const marginX = deviceProfile.isMobile ? 76 : 92;
    const leftLimit = marginX;
    const rightLimit = panelOpen ? (w - 344 - marginX * 0.6) : (w - marginX);
    const streamActive = streamProgressWrap && !streamProgressWrap.hidden;
    const topLimit = deviceProfile.isMobile ? (streamActive ? 102 : 84) : (streamActive ? 114 : 94);
    const bottomLimit = deviceProfile.isMobile ? (h - 98) : (h - 76);

    for (let i = 0; i < labelItems.length; i++) {
      const item = labelItems[i];
      if (placedBoxes.length >= maxVisible) {
        hideLabelItem(item);
        continue;
      }

      const distSq = camera.position.distanceToSquared(item.pos);
      if (distSq > (item.isHero ? maxDistHeroSq : maxDistStdSq)) {
        hideLabelItem(item);
        continue;
      }

      projVec.copy(item.pos).project(camera);
      if (projVec.z > 1 || projVec.z < -1 || projVec.x < -0.94 || projVec.x > 0.94 || projVec.y < -0.90 || projVec.y > 0.90) {
        hideLabelItem(item);
        continue;
      }

      const sx = (projVec.x * 0.5 + 0.5) * w;
      const sy = (-projVec.y * 0.5 + 0.5) * h;

      if (sy < topLimit || sy > bottomLimit || sx < leftLimit || sx > rightLimit) {
        hideLabelItem(item);
        continue;
      }

      let overlaps = false;
      const padX = deviceProfile.isMobile ? 142 : 178;
      const padY = 34;
      for (let j = 0; j < placedBoxes.length; j++) {
        if (Math.abs(sx - placedBoxes[j].x) < padX && Math.abs(sy - placedBoxes[j].y) < padY) {
          overlaps = true;
          break;
        }
      }
      if (overlaps) {
        hideLabelItem(item);
        continue;
      }

      placedBoxes.push({ x: sx, y: sy });
      if (Math.abs(sx - item.lastX) >= 0.5 || Math.abs(sy - item.lastY) >= 0.5 || !item.visible) {
        item.lastX = sx;
        item.lastY = sy;
        item.el.style.transform = `translate3d(${sx.toFixed(1)}px, ${sy.toFixed(1)}px, 0) translate(-50%, -100%)`;
      }
      if (!item.visible) {
        item.el.style.visibility = 'visible';
        item.el.style.opacity = '1';
        item.el.style.pointerEvents = 'auto';
        item.visible = true;
      }
    }
  }

  function updateMinimapHighlight() {
    if (!minimapCells.length) return;
    const curIx = Math.round(camState.target.x / 2000);
    const curIz = Math.round(camState.target.z / 2000);
    for (let i = 0; i < minimapCells.length; i++) {
      const c = minimapCells[i];
      c.el.classList.toggle('streamed', loadedTiles.has(c.tid));
      c.el.classList.toggle('current', c.ix === curIx && c.iz === curIz);
    }
  }

  // ==================== 7. UI POPULATION, FUZZY VIETNAMESE SEARCH & ADAPTIVE CONTROLS ====================
  function stripVN(str) {
    return String(str || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .replace(/đ/g, 'd')
      .replace(/Đ/g, 'D')
      .toLowerCase();
  }

  function populateUI(data) {
    const s = data.stats || {};
    const totalTiles = s.total_tiles || data.tiles.length;
    const readyTiles = s.ready_tiles || data.tiles.filter(t => t.glb_url).length;
    const lmCount = data.landmarks_assets ? data.landmarks_assets.length : (data.landmarks || []).length;
    const mbCount = (data.microblocks || []).length;
    const areaKm2 = s.total_area_km2 || Math.round(totalTiles * 4);

    subtitleEl.textContent = `${readyTiles} ô quy hoạch · ${mbCount} tiểu ô LOD3 · ${lmCount} công trình nổi bật`;
    document.getElementById('minimap-progress').textContent = `${readyTiles}/${totalTiles}`;
    if (minimapFabCount) minimapFabCount.textContent = `${readyTiles}/${totalTiles}`;

    const gb = data.grid_bounds || { ix_min: -5, ix_max: 7, iz_min: -5, iz_max: 5 };
    const cols = gb.ix_max - gb.ix_min + 1;
    const rows = gb.iz_max - gb.iz_min + 1;
    const miniTitle = document.getElementById('minimap-title');
    if (miniTitle) miniTitle.textContent = `Lưới ${cols}×${rows} (${areaKm2} km²)`;
    const lmHeading = document.getElementById('landmarks-list-heading');
    if (lmHeading) lmHeading.textContent = `Công trình nổi bật TP.HCM (${lmCount})`;
    const listHeading = document.getElementById('tiles-list-heading');
    if (listHeading) listHeading.textContent = `Danh sách ${totalTiles} ô quy hoạch TP.HCM`;

    const gridEl = document.getElementById('minimap-grid');
    gridEl.innerHTML = '';
    gridEl.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
    gridEl.classList.toggle('dense', cols > 6);
    minimapCells = [];

    const byCoord = new Map(data.tiles.map(t => [`${t.ix},${t.iz}`, t]));
    const fragGrid = document.createDocumentFragment();
    for (let iz = gb.iz_min; iz <= gb.iz_max; iz++) {
      for (let ix = gb.ix_min; ix <= gb.ix_max; ix++) {
        const t = byCoord.get(`${ix},${iz}`);
        const cell = document.createElement('button');
        cell.type = 'button';
        if (t) {
          cell.className = 'mini-cell ' + t.status + (t.ring === 'RING_1' ? ' ring1' : '') + (loadedTiles.has(t.tile_id) ? ' streamed' : '');
          cell.textContent = cols <= 6 ? t.tile_id.replace('T_', '').replace('_', '') : '';
          cell.title = `${t.tile_id} [${t.ring || 'RING'}] (${t.buildings_gis || 0} nhà)`;
          cell.addEventListener('click', () => {
            flyTo(t.center_x, t.center_z, 1750, 14);
            setMinimapOpen(false);
          });
          minimapCells.push({ el: cell, tid: t.tile_id, ix, iz });
        } else {
          cell.className = 'mini-cell empty';
          cell.disabled = true;
        }
        fragGrid.appendChild(cell);
      }
    }
    gridEl.appendChild(fragGrid);

    const mbCountByParent = new Map();
    (data.microblocks || []).forEach(mb => {
      if (mb.parent_tile_id) {
        mbCountByParent.set(mb.parent_tile_id, (mbCountByParent.get(mb.parent_tile_id) || 0) + 1);
      }
    });

    const trafficZonesList = document.getElementById('traffic-zones-list');
    if (trafficZonesList) {
      trafficZonesList.innerHTML = '';
      const trafficZones = [
        { title: 'Giao lộ Lê Lợi – Nguyễn Huệ (Q1)', x: 240, z: 540, dist: 240, yaw: 0.58, pitch: 0.44 },
        { title: 'Cầu Sài Gòn & Metro Số 1 (Thảo Điền)', x: 2680, z: -1950, dist: 340, yaw: 0.65, pitch: 0.42 },
        { title: 'Đại lộ Mai Chí Thọ – Thủ Thiêm', x: 2250, z: 480, dist: 320, yaw: -0.55, pitch: 0.42 },
        { title: 'Đại lộ Võ Văn Kiệt – Cầu Calmette', x: 350, z: 1120, dist: 310, yaw: 0.48, pitch: 0.44 },
        { title: 'Đại lộ Phạm Văn Đồng – Cầu Bình Lợi', x: 1120, z: -4980, dist: 420, yaw: 0.52, pitch: 0.46 },
        { title: 'Đường băng Tân Sơn Nhất (SGN)', x: -4150, z: -4580, dist: 650, yaw: 0.45, pitch: 0.48 },
      ];
      const fragTrf = document.createDocumentFragment();
      trafficZones.forEach(z => {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'item-btn';
        btn.dataset.search = stripVN(z.title + ' giao thong 3d');
        btn.innerHTML = `<span>${z.title}</span><span class="badge ready">3D GT</span>`;
        btn.addEventListener('click', () => {
          flyTo(z.x, z.z, z.dist, 14, z.pitch, z.yaw);
          if (deviceProfile.isMobile) setPanelOpen(false);
        });
        fragTrf.appendChild(btn);
      });
      trafficZonesList.appendChild(fragTrf);
    }

    const lod3ZonesList = document.getElementById('lod3-zones-list');
    if (lod3ZonesList) {
      lod3ZonesList.innerHTML = '';
      const lod3Zones = [
        { title: 'Quận 1 — Lõi CBD', tid: 'T_E00_S00', x: 150, z: 100, dist: 720 },
        { title: 'Thủ Thiêm — Đô thị mới', tid: 'T_E01_S00', x: 1550, z: 150, dist: 750 },
        { title: 'Bình Thạnh — Landmark 81', tid: 'T_E01_N01', x: 1950, z: -1550, dist: 720 },
        { title: 'Quận 3 — Trung tâm & Ga SG', tid: 'T_W01_S00', x: -1850, z: -250, dist: 720 },
        { title: 'Quận 4 — Bến Nhà Rồng', tid: 'T_E00_S01', x: 100, z: 1650, dist: 680 },
        { title: 'Quận 5 — Chợ Lớn', tid: 'T_W01_S01', x: -1850, z: 1850, dist: 720 },
        { title: 'Bắc Quận 1 — Tân Định & Thị Nghè', tid: 'T_E00_N01', x: 200, z: -1800, dist: 680 },
        { title: 'Phú Nhuận — Kênh Nhiêu Lộc', tid: 'T_W01_N01', x: -1850, z: -1850, dist: 720 },
        { title: 'Thảo Điền — Cầu Sài Gòn', tid: 'T_E02_N01', x: 3800, z: -1800, dist: 750 },
        { title: 'Thạnh Mỹ Lợi — Đảo Kim Cương', tid: 'T_E02_S01', x: 4100, z: 1900, dist: 780 },
        { title: 'Quận 8 — Kênh Đôi', tid: 'T_W01_S02', x: -1950, z: 3800, dist: 750 },
        { title: 'Kênh Tẻ — Him Lam Bắc Q7', tid: 'T_E00_S02', x: 100, z: 3600, dist: 720 },
        { title: 'Tân Thuận — Cầu Phú Mỹ', tid: 'T_E02_S02', x: 3900, z: 3800, dist: 780 },
        { title: 'Rạch Chiếc — Nút giao An Phú', tid: 'T_E03_S00', x: 5900, z: 100, dist: 780 },
        { title: 'Phú Mỹ Hưng — Nam Sài Gòn', tid: 'T_E00_S03', x: 200, z: 5800, dist: 780 },
      ];
      const fragZ = document.createDocumentFragment();
      lod3Zones.forEach(z => {
        const cnt = mbCountByParent.get(z.tid) || 0;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'item-btn';
        btn.dataset.search = stripVN(z.title + ' ' + z.tid);
        btn.innerHTML = `<span>${z.title}</span><span class="badge lod3">LOD3 · ${cnt}</span>`;
        btn.addEventListener('click', () => {
          flyTo(z.x, z.z, z.dist, 14);
          if (deviceProfile.isMobile) setPanelOpen(false);
        });
        fragZ.appendChild(btn);
      });
      lod3ZonesList.appendChild(fragZ);
    }

    const lmList = document.getElementById('landmarks-list');
    lmList.innerHTML = '';
    const mergedLms = [...(data.landmarks || [])];
    const lmIds = new Set(mergedLms.map(l => l.id));
    Object.values(EXTRA_LANDMARK_ANCHORS).forEach(ex => {
      if (!lmIds.has(ex.id) && (data.landmarks_assets || []).some(a => a.name.startsWith(ex.id))) {
        mergedLms.push(ex);
      }
    });
    const fragLm = document.createDocumentFragment();
    mergedLms.forEach(lm => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'item-btn';
      b.dataset.search = stripVN(lm.name + ' ' + (lm.tile_id || ''));
      b.innerHTML = `<span>${lm.name}</span><span class="badge ready">${lm.ring === 'RING_2' ? 'R2' : (lm.tile_id || 'R1')}</span>`;
      b.addEventListener('click', () => {
        flyTo(lm.x, lm.z, Math.max(460, (lm.height_m || 45) * 4.5), 18);
        if (deviceProfile.isMobile) setPanelOpen(false);
      });
      fragLm.appendChild(b);
    });
    lmList.appendChild(fragLm);

    const tList = document.getElementById('tiles-list');
    tList.innerHTML = '';
    const sorted = [...data.tiles].sort((a, b) => {
      const ra = a.ring === 'RING_1' ? 0 : (a.ring === 'RING_2' ? 1 : 2);
      const rb = b.ring === 'RING_1' ? 0 : (b.ring === 'RING_2' ? 1 : 2);
      if (ra !== rb) return ra - rb;
      return (a.glb_url ? 0 : 1) - (b.glb_url ? 0 : 1);
    });
    const fragT = document.createDocumentFragment();
    sorted.forEach(t => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'item-btn';
      const nMb = mbCountByParent.get(t.tile_id) || 0;
      const label = nMb > 0
        ? `LOD3 (${nMb}/16)`
        : (t.glb_url ? (t.ring === 'RING_1' ? 'R1 3D' : (t.ring === 'RING_3' ? 'R3 3D' : 'R2 3D')) : (t.status === 'locked' ? 'Đang dựng' : 'Chờ'));
      const badgeCls = nMb > 0 ? 'lod3' : t.status;
      const lod3Note = nMb > 0 ? ` · ${nMb}/16 LOD3` : '';
      b.dataset.search = stripVN(t.tile_id + ' ' + (t.ring || ''));
      b.innerHTML = `<span>${t.tile_id} <small class="muted">(${t.buildings_gis || 0} nhà${lod3Note})</small></span><span class="badge ${badgeCls}">${label}</span>`;
      b.addEventListener('click', () => {
        flyTo(t.center_x, t.center_z, 1750, 14);
        if (deviceProfile.isMobile) setPanelOpen(false);
      });
      fragT.appendChild(b);
    });
    tList.appendChild(fragT);
  }

  function updateStatsUI() {
    const readyCount = worldData ? worldData.tiles.filter(t => t.glb_url).length : 143;
    const statTiles = document.getElementById('stat-tiles');
    if (statTiles) statTiles.textContent = `${loadedTiles.size} / ${readyCount}`;
    const trfStatEl = document.getElementById('stat-traffic-tiles');
    if (trfStatEl) {
      const totalTrf = (worldData && worldData.stats && worldData.stats.traffic_tiles_count) ? worldData.stats.traffic_tiles_count : 143;
      trfStatEl.textContent = `${loadedTrafficTiles.size} / ${totalTrf}`;
    }
    const mbStatEl = document.getElementById('stat-microblocks');
    if (mbStatEl) {
      const totalMb = (worldData && worldData.microblocks) ? worldData.microblocks.length : 341;
      mbStatEl.textContent = `${loadedMicroblocks.size} / ${totalMb}`;
    }
    const lmStatEl = document.getElementById('stat-landmarks');
    if (lmStatEl) {
      const totalLm = (worldData && worldData.landmarks_assets) ? worldData.landmarks_assets.length : 122;
      lmStatEl.textContent = `${loadedLandmarks.size} / ${totalLm}`;
    }
    const satStatusEl = document.getElementById('sat-live-status');
    const satLiveTextEl = document.getElementById('sat-live-text');
    if (satStatusEl && satLiveTextEl) {
      const satSt = (pbrStudio && pbrStudio.getUltraHdSatStats)
        ? pbrStudio.getUltraHdSatStats()
        : { satUltraEnabled: true, satProvider: 'esri', satUltra4kCount: 0, satUltra2kCount: 0, satMb2kCount: 0, satPendingJobs: 0 };
      const provName = satSt.satProvider === 'google' ? 'Google 4K' : 'Esri 4K';
      const count4k = satSt.satUltra4kCount || 0;
      const count2k = (satSt.satUltra2kCount || 0) + (satSt.satMb2kCount || 0);
      satStatusEl.classList.toggle('off', !satSt.satUltraEnabled);
      satLiveTextEl.textContent = satSt.satUltraEnabled
        ? `4K: ${count4k} ô · 2K: ${count2k} ô · Nguồn: ${provName}`
        : `Tắt siêu nét · Nguồn: ${provName}`;
    }
    const callsEl = document.getElementById('stat-calls');
    if (callsEl) callsEl.textContent = renderer.info.render.calls.toLocaleString('vi-VN');
    const trisEl = document.getElementById('stat-tris');
    if (trisEl) trisEl.textContent = renderer.info.render.triangles.toLocaleString('vi-VN');
  }

  async function fetchWorldIndex(force = false) {
    const r2 = await fetch('./api/world-index.json?v=' + ASSET_CACHE_VER + (force ? '&t=' + Date.now() : ''), { cache: 'no-cache' });
    if (r2.ok) return await r2.json();
    if (location.hostname === '127.0.0.1' || location.hostname === 'localhost') {
      const r = await fetch('/api/world-index' + (force ? '?refresh=1' : ''), { cache: 'no-cache' });
      if (r.ok) return await r.json();
    }
    throw new Error('HTTP ' + r2.status);
  }

  function syncWorldIndex(force = false) {
    fetchWorldIndex(force)
      .then(data => {
        const firstLoad = !worldData;
        const sig = `${(data.tiles || []).length}|${(data.tiles || []).filter(t => t.glb_url).length}|${(data.microblocks || []).length}|${(data.landmarks_assets || []).length}`;
        worldData = data;

        landmarksById = new Map((data.landmarks || []).map(l => [l.id, l]));
        Object.values(EXTRA_LANDMARK_ANCHORS).forEach(ex => {
          if (!landmarksById.has(ex.id)) landmarksById.set(ex.id, ex);
        });

        if (data.grid_bounds) {
          worldBounds.minX = (data.grid_bounds.world_x_min ?? -11000) - 3000;
          worldBounds.maxX = (data.grid_bounds.world_x_max ?? 15000) + 3000;
          worldBounds.minZ = (data.grid_bounds.world_z_min ?? -11000) - 3000;
          worldBounds.maxZ = (data.grid_bounds.world_z_max ?? 11000) + 3000;
        }

        // Only rebuild heavy DOM & grid geometries if world-index actually changed!
        if (firstLoad || sig !== worldIndexSignature) {
          worldIndexSignature = sig;
          buildRing1GridAndSat(data);
          populateUI(data);
          buildLabels(data.landmarks || []);
        }

        if (firstLoad) {
          const ready = data.tiles.filter(t => t.glb_url);
          if (ready.length > 0) {
            // Góc nhìn mở đầu điện ảnh: ôm trọn Bến Bạch Đằng — Bitexco — Cầu Ba Son — Thủ Thiêm — Landmark 81 và vòm trời mây
            camState.target.set(820, 42, 460);
            camState.goalTarget.copy(camState.target);
            camState.dist = camState.goalDist = deviceProfile.isMobile ? 1480 : 1220;
            camState.yaw = camState.goalYaw = 0.56;
            camState.pitch = camState.goalPitch = 0.24;
            applyCameraTransform(false);
            updateSmartSunShadow(true, false);
          }
        }
        updateDynamicStreaming(true);
        updateStatsUI();
      })
      .catch(err => {
        subtitleEl.textContent = 'Lỗi kết nối dữ liệu: ' + err.message;
      });
  }

  // ==================== 8. LIGHTING, QUALITY GOVERNOR & STUDIO CONTROLS ====================
  const timeSlider = document.getElementById('time-slider');
  const fogSlider = document.getElementById('fog-slider');
  const nightSlider = document.getElementById('night-slider');
  const dampingSlider = document.getElementById('damping-slider');

  const _nightSky = new THREE.Color(0x091428);
  const _dawnSky = new THREE.Color(0xf0b884);
  const _daySky = new THREE.Color(0xbce0f5);
  const _tmpSky = new THREE.Color();

  function applyTimeOfDay(minutes, deferPmrem) {
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    document.getElementById('time-value').textContent = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
    const frac = minutes / 1440;
    const latRad = 10.77 * Math.PI / 180;
    const declRad = 14.0 * Math.PI / 180;
    const hourAngle = (frac - 0.5) * Math.PI * 2;
    const sinElev = Math.sin(latRad) * Math.sin(declRad) + Math.cos(latRad) * Math.cos(declRad) * Math.cos(hourAngle);
    const sunElev = Math.max(-1.0, Math.min(1.0, sinElev));
    const sunAzim = -Math.sin(hourAngle);
    const sunSouth = Math.cos(latRad) * Math.sin(declRad) - Math.sin(latRad) * Math.cos(declRad) * Math.cos(hourAngle);
    const dayFactor = Math.max(0, Math.min(1, sunElev * 1.4 + 0.15));

    const goldenBlend = Math.max(0, Math.min(1, 1.0 - Math.abs(sunElev - 0.16) / 0.28)) * Math.max(0, Math.min(1, (sunElev + 0.14) / 0.18));
    _tmpSky.copy(_daySky).lerp(_dawnSky, goldenBlend);
    scene.background.copy(_nightSky).lerp(_tmpSky, Math.pow(dayFactor, 0.8));
    scene.fog.color.copy(scene.background);

    sunLight.intensity = 0.16 + dayFactor * 1.62;
    const prevCastShadow = sunLight.castShadow;
    sunLight.castShadow = dayFactor >= 0.05;
    if (sunLight.castShadow !== prevCastShadow) markShadowDirty(true);
    hemiLight.intensity = 0.24 + dayFactor * 0.48;
    _tmpSky.setHex(0xd4ecff);
    hemiLight.color.setHex(goldenBlend > 0.25 ? 0xfde68a : 0xd4ecff).lerp(_tmpSky, 1.0 - goldenBlend * 0.45);
    hemiLight.groundColor.setHex(dayFactor > 0.3 ? 0x3b4858 : 0x0f172a);
    sunLight.color.setHSL(0.08 + dayFactor * 0.035, 0.54 - dayFactor * 0.40, 0.72 + dayFactor * 0.22);
    renderer.toneMappingExposure = 0.93 + (1.0 - dayFactor) * 0.14 + goldenBlend * 0.05;

    sunDirOffset.set(
      sunAzim * 2250,
      Math.max(420, Math.abs(sunElev) * 2450 + 380),
      Math.max(480, sunSouth * 1400 + 820)
    );
    if (pbrStudio) {
      pbrStudio.updateEnvironment(minutes, dayFactor, sunElev, sunAzim, currentNightFactor, Boolean(deferPmrem));
    }
    nightGlowMats.forEach(applyMaterialNightGlow);
    updateSmartSunShadow(true, false);
  }

  let pmremDebounce = null;
  timeSlider.addEventListener('input', () => {
    const mins = Number(timeSlider.value);
    applyTimeOfDay(mins, true);
    clearTimeout(pmremDebounce);
    pmremDebounce = setTimeout(() => {
      if (pbrStudio && pbrStudio.rebuildPMREM) pbrStudio.rebuildPMREM();
    }, 120);
  });

  fogSlider.addEventListener('input', e => {
    const v = Number(e.target.value);
    document.getElementById('fog-val').textContent = v + '%';
    scene.fog.density = v * 0.000012;
  });

  nightSlider.addEventListener('input', e => {
    const v = Number(e.target.value);
    document.getElementById('night-val').textContent = v + '%';
    currentNightFactor = v / 100;
    updateAllNightGlow();
  });

  if (dampingSlider) {
    dampingSlider.addEventListener('input', e => {
      const v = Number(e.target.value);
      camState.dampingStrength = 24 - (v / 100) * 17.5;
      document.getElementById('damping-val').textContent = v > 80 ? 'Êm điện ảnh' : (v < 45 ? 'Nhạy tức thì' : 'Chuẩn');
    });
  }

  function applyMoodPreset(mins, fogVal, nightVal, activeIndex) {
    timeSlider.value = mins;
    fogSlider.value = fogVal;
    nightSlider.value = nightVal;
    document.getElementById('fog-val').textContent = fogVal + '%';
    document.getElementById('night-val').textContent = nightVal + '%';
    scene.fog.density = fogVal * 0.000012;
    currentNightFactor = nightVal / 100;
    applyTimeOfDay(mins, false);
    updateAllNightGlow();

    document.querySelectorAll('.preset-btn').forEach((b, idx) => b.classList.toggle('active', idx === activeIndex));
    document.querySelectorAll('.dock-mood-btn').forEach((b, idx) => b.classList.toggle('active', idx === activeIndex));
  }

  document.querySelectorAll('.preset-btn').forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      applyMoodPreset(Number(btn.dataset.minutes), Number(btn.dataset.fog), Number(btn.dataset.night), idx);
    });
  });

  document.querySelectorAll('.dock-mood-btn').forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      applyMoodPreset(Number(btn.dataset.minutes), Number(btn.dataset.fog), Number(btn.dataset.night), idx);
    });
  });

  // Quick Jump Destinations in Bottom Dock
  document.querySelectorAll('.dock-jump-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      flyTo(Number(btn.dataset.x), Number(btn.dataset.z), Number(btn.dataset.dist) || 1050, Number(btn.dataset.y) || 20, 0.46);
    });
  });

  let timelapseOn = false;
  document.getElementById('timelapse-btn').addEventListener('click', e => {
    timelapseOn = !timelapseOn;
    e.target.textContent = timelapseOn ? '⏸ Tạm dừng' : '▶ Tua ngày đêm';
  });

  // Panel / Bottom Sheet controls
  function setPanelOpen(open) {
    controlPanel.classList.toggle('collapsed', !open);
    togglePanelBtn.classList.toggle('active', open);
    document.body.classList.toggle('panel-open', open);
    lastLabelCamKey = '';
    if (open) updateStatsUI();
  }
  togglePanelBtn.addEventListener('click', () => setPanelOpen(controlPanel.classList.contains('collapsed')));

  const panelCloseMobile = document.getElementById('panel-close-mobile');
  if (panelCloseMobile) panelCloseMobile.addEventListener('click', () => setPanelOpen(false));

  const sheetHandle = document.getElementById('sheet-drag-handle');
  if (sheetHandle) {
    let startY = 0;
    sheetHandle.addEventListener('pointerdown', e => { startY = e.clientY; });
    sheetHandle.addEventListener('pointerup', e => {
      if (e.clientY - startY > 32) setPanelOpen(false);
      else setPanelOpen(controlPanel.classList.contains('collapsed'));
    });
  }

  // On-demand Minimap Popover
  function setMinimapOpen(open) {
    minimapCard.classList.toggle('open', open);
    if (minimapFab) minimapFab.classList.toggle('active', open);
    if (open) updateMinimapHighlight();
  }
  const minimapClose = document.getElementById('minimap-close-btn');
  if (minimapFab) {
    minimapFab.addEventListener('click', e => {
      e.stopPropagation();
      setMinimapOpen(!minimapCard.classList.contains('open'));
    });
  }
  if (minimapClose) {
    minimapClose.addEventListener('click', () => setMinimapOpen(false));
  }

  // Quality Popover & Quality Tier Sync
  const perfPillBtn = document.getElementById('perf-pill-btn');
  const qualityPopover = document.getElementById('quality-popover');
  const qualityTierSelect = document.getElementById('quality-tier-select');
  const adaptiveDprToggle = document.getElementById('toggle-adaptive-dpr');

  const TIER_LABELS = { auto: 'Tự động', ultra: 'Ultra', balanced: 'Cân bằng', mobile: 'Mượt' };

  function applyQualityTier(tier) {
    qualityState.tier = tier;
    if (qualityTierSelect && qualityTierSelect.value !== tier) qualityTierSelect.value = tier;
    if (qualityPillLabel) qualityPillLabel.textContent = TIER_LABELS[tier] || 'Tự động';
    document.querySelectorAll('.q-opt').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.tier === tier);
    });
    if (pbrStudio && pbrStudio.setGraphicsOption) {
      pbrStudio.setGraphicsOption('qualityTier', tier);
    }

    const baseDpr = getTargetBaseDpr();
    setRendererDprIfNeeded(qualityState.isInteracting ? getInteractiveDpr(baseDpr) : baseDpr, true);

    const isSwGpu = Boolean(pbrStudio && pbrStudio.isSoftwareGpu);
    const nextShadow = (tier === 'mobile' || (tier === 'auto' && (deviceProfile.isMobile || isSwGpu))) ? 1024 : 2048;
    if (sunLight.shadow.mapSize.width !== nextShadow) {
      sunLight.shadow.mapSize.set(nextShadow, nextShadow);
      if (sunLight.shadow.map) {
        sunLight.shadow.map.dispose();
        sunLight.shadow.map = null;
      }
      if (shadowResLabel) shadowResLabel.textContent = `Bóng đổ thực ${nextShadow}px`;
    }
    updateSmartSunShadow(true, false);
    updateDynamicStreaming(true);
  }

  if (perfPillBtn && qualityPopover) {
    perfPillBtn.addEventListener('click', e => {
      e.stopPropagation();
      const willOpen = qualityPopover.hidden;
      qualityPopover.hidden = !willOpen;
      perfPillBtn.classList.toggle('open', willOpen);
    });
    qualityPopover.querySelectorAll('.q-opt').forEach(btn => {
      btn.addEventListener('click', () => {
        applyQualityTier(btn.dataset.tier);
        qualityPopover.hidden = true;
        perfPillBtn.classList.remove('open');
      });
    });
  }
  if (qualityTierSelect) {
    qualityTierSelect.addEventListener('change', () => applyQualityTier(qualityTierSelect.value));
  }
  if (adaptiveDprToggle) {
    adaptiveDprToggle.addEventListener('change', () => {
      qualityState.adaptiveDpr = adaptiveDprToggle.checked;
      if (!qualityState.adaptiveDpr) {
        setRendererDprIfNeeded(getTargetBaseDpr(), true);
      } else if (qualityState.isInteracting) {
        setRendererDprIfNeeded(getInteractiveDpr(getTargetBaseDpr()), true);
      }
    });
  }

  // Mobile expandable search + Smart Fuzzy Command Search
  const searchWrap = document.getElementById('search-wrap');
  const mobileSearchBtn = document.getElementById('mobile-search-btn');
  const searchCloseBtn = document.getElementById('search-close-btn');
  const searchInp = document.getElementById('search-input');
  const searchRes = document.getElementById('search-results');
  let searchActiveIdx = -1;
  let currentSearchHits = [];

  const FEATURED_SEARCH_JUMPS = [
    { label: 'Landmark 81 · Vinhomes Central Park', sub: 'Bình Thạnh', x: 2395, z: -1620, d: 960, y: 110 },
    { label: 'Bitexco Financial Tower', sub: 'Quận 1', x: 396, z: 922, d: 680, y: 75 },
    { label: 'Chợ Bến Thành', sub: 'Quận 1', x: -120, z: 820, d: 520, y: 18 },
    { label: 'Dinh Độc Lập', sub: 'Quận 1', x: -240, z: 210, d: 560, y: 18 },
    { label: 'Cầu Ba Son & Bán đảo Thủ Thiêm', sub: 'Sông Sài Gòn', x: 1180, z: -20, d: 1050, y: 24 },
    { label: 'Cảng HKQT Tân Sơn Nhất', sub: 'Tân Bình', x: -4200, z: -4485, d: 1850, y: 20 },
  ];

  function renderSearchHits(hits, sectionTitle) {
    currentSearchHits = hits;
    searchActiveIdx = -1;
    if (!hits.length) {
      searchRes.hidden = true;
      return;
    }
    searchRes.innerHTML = '';
    if (sectionTitle) {
      const hd = document.createElement('div');
      hd.className = 'search-section-label';
      hd.textContent = sectionTitle;
      searchRes.appendChild(hd);
    }
    hits.forEach((h, idx) => {
      const d = document.createElement('div');
      d.className = 'search-item';
      d.dataset.idx = idx;
      d.innerHTML = `<span>${h.label}</span><span class="search-item-sub">${h.sub}</span>`;
      d.addEventListener('click', () => {
        flyTo(h.x, h.z, h.d, h.y || 18);
        searchRes.hidden = true;
        searchWrap.classList.remove('mobile-open');
        searchInp.blur();
      });
      searchRes.appendChild(d);
    });
    searchRes.hidden = false;
  }

  function runSearchQuery() {
    const rawQ = searchInp.value.trim();
    if (!rawQ) {
      renderSearchHits(FEATURED_SEARCH_JUMPS, 'Điểm đến biểu tượng');
      return;
    }
    if (!worldData) { searchRes.hidden = true; return; }
    const q = stripVN(rawQ);
    const hits = [];
    (worldData.landmarks || []).forEach(lm => {
      if (stripVN(lm.name).includes(q) || stripVN(lm.tile_id).includes(q)) {
        hits.push({ label: lm.name, sub: lm.tile_id, x: lm.x, z: lm.z, d: Math.max(460, (lm.height_m || 40) * 4.5), y: 20 });
      }
    });
    (worldData.tiles || []).forEach(t => {
      if (stripVN(t.tile_id).includes(q)) {
        hits.push({ label: `Ô ${t.tile_id}`, sub: t.ring || t.status, x: t.center_x, z: t.center_z, d: 1550, y: 16 });
      }
    });
    renderSearchHits(hits.slice(0, 12), hits.length ? `Kết quả (${hits.length})` : '');
  }

  searchInp.addEventListener('input', runSearchQuery);
  searchInp.addEventListener('focus', runSearchQuery);
  searchInp.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      searchRes.hidden = true;
      searchWrap.classList.remove('mobile-open');
      searchInp.blur();
      return;
    }
    if (!currentSearchHits.length || searchRes.hidden) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const delta = e.key === 'ArrowDown' ? 1 : -1;
      searchActiveIdx = (searchActiveIdx + delta + currentSearchHits.length) % currentSearchHits.length;
      searchRes.querySelectorAll('.search-item').forEach((el, idx) => {
        el.classList.toggle('active', idx === searchActiveIdx);
      });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const chosen = currentSearchHits[searchActiveIdx >= 0 ? searchActiveIdx : 0];
      if (chosen) {
        flyTo(chosen.x, chosen.z, chosen.d, chosen.y || 18);
        searchRes.hidden = true;
        searchWrap.classList.remove('mobile-open');
        searchInp.blur();
      }
    }
  });

  if (mobileSearchBtn) {
    mobileSearchBtn.addEventListener('click', () => {
      searchWrap.classList.add('mobile-open');
      searchInp.focus();
    });
  }
  if (searchCloseBtn) {
    searchCloseBtn.addEventListener('click', () => {
      searchWrap.classList.remove('mobile-open');
      searchRes.hidden = true;
    });
  }

  // Instant filter inside Places tab
  const placesFilterInp = document.getElementById('places-filter-input');
  if (placesFilterInp) {
    placesFilterInp.addEventListener('input', () => {
      const q = stripVN(placesFilterInp.value.trim());
      ['traffic-zones-list', 'lod3-zones-list', 'landmarks-list', 'tiles-list'].forEach(listId => {
        const list = document.getElementById(listId);
        if (!list) return;
        const btns = list.children;
        for (let i = 0; i < btns.length; i++) {
          const btn = btns[i];
          const match = !q || (btn.dataset.search && btn.dataset.search.includes(q));
          btn.style.display = match ? '' : 'none';
        }
      });
    });
  }

  // Dismiss popovers on outside click
  window.addEventListener('click', e => {
    if (!e.target.closest('.search-wrap') && !e.target.closest('#mobile-search-btn')) {
      searchRes.hidden = true;
    }
    if (qualityPopover && !qualityPopover.hidden && !e.target.closest('.quality-pill-wrap')) {
      qualityPopover.hidden = true;
      if (perfPillBtn) perfPillBtn.classList.remove('open');
    }
    if (minimapCard.classList.contains('open') && !e.target.closest('#minimap-card') && !e.target.closest('#minimap-fab')) {
      setMinimapOpen(false);
    }
  });

  // Cinema Mode & Reset Camera
  const exitCinemaBtn = document.getElementById('exit-cinema-btn');
  function toggleCinemaMode(forceState) {
    const next = typeof forceState === 'boolean' ? forceState : !document.body.classList.contains('cinema-mode');
    document.body.classList.toggle('cinema-mode', next);
    if (exitCinemaBtn) exitCinemaBtn.hidden = !next;
  }
  const cinemaBtn = document.getElementById('cinema-btn');
  if (cinemaBtn) cinemaBtn.addEventListener('click', () => toggleCinemaMode(true));
  if (exitCinemaBtn) exitCinemaBtn.addEventListener('click', () => toggleCinemaMode(false));

  const resetCamBtn = document.getElementById('reset-cam-btn');
  if (resetCamBtn) resetCamBtn.addEventListener('click', () => flyTo(820, 460, 1220, 42, 0.24, 0.56));

  // Studio Tabs
  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab-btn').forEach(b => {
        b.classList.remove('active');
        b.setAttribute('aria-selected', 'false');
      });
      document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
      btn.classList.add('active');
      btn.setAttribute('aria-selected', 'true');
      document.getElementById('pane-' + btn.dataset.tab).classList.add('active');
    });
  });

  // Layer toggles
  document.querySelectorAll('[data-layer]').forEach(cb => {
    cb.addEventListener('change', () => {
      const k = cb.dataset.layer;
      layerVisible[k] = cb.checked;
      if (groups[k]) groups[k].visible = cb.checked;
      if (k === 'roads') {
        const trfToggle = document.getElementById('toggle-traffic-detail');
        groups.trafficDetail.visible = cb.checked && (!trfToggle || trfToggle.checked);
      }
      if (k === 'labels') lastLabelCamKey = '';
      markShadowDirty(true);
    });
  });

  const trafficDetailToggle = document.getElementById('toggle-traffic-detail');
  if (trafficDetailToggle) {
    trafficDetailToggle.addEventListener('change', () => {
      layerVisible.trafficDetail = trafficDetailToggle.checked;
      groups.trafficDetail.visible = trafficDetailToggle.checked && layerVisible.roads;
      if (pbrStudio && pbrStudio.setGraphicsOption) {
        pbrStudio.setGraphicsOption('trafficDetail', trafficDetailToggle.checked);
      }
      markShadowDirty(true);
    });
  }

  const waterShaderToggle = document.getElementById('toggle-water-shader');
  if (waterShaderToggle) {
    waterShaderToggle.addEventListener('change', () => {
      if (pbrStudio && pbrStudio.setGraphicsOption) pbrStudio.setGraphicsOption('waterShader', waterShaderToggle.checked);
    });
  }

  const atmosphereToggle = document.getElementById('toggle-atmosphere-sky');
  if (atmosphereToggle) {
    atmosphereToggle.addEventListener('change', () => {
      if (pbrStudio && pbrStudio.setGraphicsOption) {
        pbrStudio.setGraphicsOption('atmosphereSky', atmosphereToggle.checked);
        applyTimeOfDay(Number(timeSlider.value), false);
      }
    });
  }

  const cityLifeToggle = document.getElementById('toggle-city-life');
  if (cityLifeToggle) {
    cityLifeToggle.addEventListener('change', () => {
      if (pbrStudio && pbrStudio.setGraphicsOption) pbrStudio.setGraphicsOption('cityLife', cityLifeToggle.checked);
    });
  }

  const roofDetailsToggle = document.getElementById('toggle-roof-details');
  if (roofDetailsToggle) {
    roofDetailsToggle.addEventListener('change', () => {
      if (pbrStudio && pbrStudio.setGraphicsOption) {
        pbrStudio.setGraphicsOption('roofDetails', roofDetailsToggle.checked);
        markShadowDirty(true);
      }
    });
  }

  const ultraSatToggle = document.getElementById('toggle-ultra-sat');
  const satProviderSelect = document.getElementById('sat-provider-select');
  function syncUltraSatSettings() {
    if (!pbrStudio || !pbrStudio.setUltraHdSatellite) return;
    const enabled = ultraSatToggle ? ultraSatToggle.checked : true;
    const prov = satProviderSelect ? satProviderSelect.value : 'esri';
    pbrStudio.setUltraHdSatellite(enabled, prov, camState.goalTarget, loadedTiles, loadedMicroblocks);
    updateStatsUI();
  }
  if (ultraSatToggle) ultraSatToggle.addEventListener('change', syncUltraSatSettings);
  if (satProviderSelect) satProviderSelect.addEventListener('change', syncUltraSatSettings);

  // Scrollbar Autohide (Luật I18): hiện rõ thanh cuộn khi đang cuộn
  document.querySelectorAll('.panel-scroll, .search-results, .place-list').forEach(el => {
    let scrollHideTimer = null;
    el.addEventListener('scroll', () => {
      el.classList.add('is-scrolling');
      if (scrollHideTimer) clearTimeout(scrollHideTimer);
      scrollHideTimer = setTimeout(() => {
        el.classList.remove('is-scrolling');
        scrollHideTimer = null;
      }, 700);
    }, { passive: true });
  });

  function resetAllInputs() {
    keysDown.clear();
    mouseMode = null;
    isPointerDragging = false;
    zoomHoldDir = 0;
    virtualJoy.x = 0;
    virtualJoy.y = 0;
    virtualJoy.vert = 0;
    container.classList.remove('dragging');
  }
  window.addEventListener('blur', resetAllInputs);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) resetAllInputs();
  });

  // Keyboard shortcuts (S freed for WASD movement; B opens Studio Panel!)
  window.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (deviceProfile.isMobile) searchWrap.classList.add('mobile-open');
      searchInp.focus();
      return;
    }
    if (document.activeElement && (document.activeElement.tagName === 'INPUT' || document.activeElement.tagName === 'SELECT')) {
      if (e.key === 'Escape') document.activeElement.blur();
      return;
    }
    if (e.key === '/') {
      e.preventDefault();
      if (deviceProfile.isMobile) searchWrap.classList.add('mobile-open');
      searchInp.focus();
      return;
    }
    const k = e.key.toLowerCase();
    keysDown.add(k);
    if (e.repeat) return;
    if (k === 'p') takeScreenshot();
    else if (k === 'h') toggleCinemaMode();
    else if (k === 'r') flyTo(280, 320, 1650, 20, 0.46, -0.68);
    else if (k === 'b') setPanelOpen(controlPanel.classList.contains('collapsed'));
    else if (k === 'm') setMinimapOpen(!minimapCard.classList.contains('open'));
    else if (k === 'n') alignNorth();
    else if (k === 'g') toggleTilt2D3D();
    else if (k === 'k') setMeasureActive(!measureState.active);
    else if (k === 'escape') {
      if (measureState.active) setMeasureActive(false);
      else if (inspectCard && !inspectCard.hidden) inspectCard.hidden = true;
      else if (document.body.classList.contains('cinema-mode')) toggleCinemaMode(false);
      else if (!controlPanel.classList.contains('collapsed')) setPanelOpen(false);
      else if (minimapCard.classList.contains('open')) setMinimapOpen(false);
    } else if (k >= '1' && k <= '4') {
      const presets = document.querySelectorAll('.preset-btn');
      const btn = presets[Number(k) - 1];
      if (btn) btn.click();
    }
  });
  window.addEventListener('keyup', e => keysDown.delete(e.key.toLowerCase()));

  // High-Res Synchronous Screenshot (forces full sharp native DPR!)
  function takeScreenshot() {
    setInteractiveState(false);
    setRendererDprIfNeeded(getTargetBaseDpr(), true);
    updateSmartSunShadow(true, false);
    renderer.render(scene, camera);
    const link = document.createElement('a');
    link.download = `HCMC_3D_${Date.now()}.jpg`;
    link.href = renderer.domElement.toDataURL('image/jpeg', 0.95);
    link.click();
  }
  const photoBtn = document.getElementById('photo-btn');
  if (photoBtn) photoBtn.addEventListener('click', takeScreenshot);

  const refreshBtn = document.getElementById('refresh-btn');
  if (refreshBtn) refreshBtn.addEventListener('click', () => syncWorldIndex(true));

  window.addEventListener('resize', () => {
    detectDeviceProfile();
    camera.aspect = window.innerWidth / window.innerHeight;
    camera.updateProjectionMatrix();
    setRendererDprIfNeeded(getTargetBaseDpr(), true);
    renderer.setSize(window.innerWidth, window.innerHeight);
    lastLabelCamKey = '';
    markShadowDirty(true);
  });

  // ==================== 9. MAIN 60/120Hz ANIMATION & ADAPTIVE SMOOTHNESS LOOP ====================
  let frames = 0;
  let lastFpsAt = performance.now();
  let lastTime = performance.now();
  const coordsEl = document.getElementById('cursor-coords');

  function formatGpsTelemetry() {
    const wgs = (pbrStudio && pbrStudio.utm48ToWgs84)
      ? pbrStudio.utm48ToWgs84(camState.target.x, camState.target.z)
      : { lat: 10.7798 - (camState.target.z / 110612.0), lon: 106.6990 + (camState.target.x / 109375.0) };
    const alt = Math.round(camera.position.y);
    return `${wgs.lat.toFixed(3)}°N, ${wgs.lon.toFixed(3)}°E · ${alt}m`;
  }

  let lastRenderedAt = 0;

  function animate(now) {
    requestAnimationFrame(animate);
    if (qaPaused) return;
    const rawMs = now - lastTime;
    const dt = Math.min(0.08, Math.max(0.001, rawMs / 1000));
    lastTime = now;

    if (rawMs > 2) {
      const clampedMs = Math.min(450, rawMs);
      qualityState.emaFrameMs = qualityState.emaFrameMs * 0.86 + clampedMs * 0.14;
    }

    if (timelapseOn) {
      const v = (Number(timeSlider.value) + dt * 42) % 1440;
      timeSlider.value = Math.round(v);
      applyTimeOfDay(Math.round(v), true);
    }

    // Keyboard + Virtual Thumbstick + Zoom Hold movement
    const hasKeys = keysDown.size > 0;
    const hasJoy = Math.abs(virtualJoy.x) > 0.02 || Math.abs(virtualJoy.y) > 0.02 || virtualJoy.vert !== 0;
    if (hasKeys || hasJoy || zoomHoldDir !== 0) {
      cancelFlyAnim();
      noteUserInput();
      const boost = keysDown.has('shift') ? 2.2 : 1.0;
      const spd = Math.max(95, camState.goalDist * 0.72) * boost * dt;
      const fx = -Math.sin(camState.yaw);
      const fz = -Math.cos(camState.yaw);
      const rx = Math.cos(camState.yaw);
      const rz = -Math.sin(camState.yaw);

      let moveFwd = virtualJoy.y;
      let moveRight = virtualJoy.x;
      if (keysDown.has('w') || keysDown.has('arrowup')) moveFwd += 1;
      if (keysDown.has('s') || keysDown.has('arrowdown')) moveFwd -= 1;
      if (keysDown.has('d') || keysDown.has('arrowright')) moveRight += 1;
      if (keysDown.has('a') || keysDown.has('arrowleft')) moveRight -= 1;

      camState.goalTarget.x += (fx * moveFwd + rx * moveRight) * spd;
      camState.goalTarget.z += (fz * moveFwd + rz * moveRight) * spd;

      if (keysDown.has('e') || virtualJoy.vert < 0) camState.goalDist = Math.max(38, camState.goalDist - spd * 0.85);
      if (keysDown.has('q') || virtualJoy.vert > 0) camState.goalDist = Math.min(26000, camState.goalDist + spd * 0.85);
      if (keysDown.has('z')) camState.goalYaw += dt * 1.45;
      if (keysDown.has('c')) camState.goalYaw -= dt * 1.45;
      if (zoomHoldDir !== 0) {
        camState.goalDist = Math.max(38, Math.min(26000, camState.goalDist * Math.exp(zoomHoldDir * dt * 1.45)));
      }
      clampTargetBounds(camState.goalTarget);
    }
    if (measureState.active && measureState.markers.length > 0) {
      const mkScale = Math.max(1.0, camState.dist * 0.0042);
      for (let i = 0; i < measureState.markers.length; i++) {
        measureState.markers[i].scale.set(mkScale, mkScale, mkScale);
      }
    }

    // Subtle Inertial Flick Decay
    if (!isPointerDragging && !camState.flyAnim) {
      const flickDecay = Math.exp(-7.5 * dt);
      if (Math.abs(camState.velYaw) > 0.002 || Math.abs(camState.velPitch) > 0.002) {
        camState.goalYaw += camState.velYaw * dt;
        camState.goalPitch = Math.max(0.06, Math.min(1.48, camState.goalPitch + camState.velPitch * dt));
        camState.velYaw *= flickDecay;
        camState.velPitch *= flickDecay;
        lastMotionAt = now;
        if (Math.abs(camState.velYaw) > 0.06 || Math.abs(camState.velPitch) > 0.06) {
          lastInteractMotionAt = now;
        }
      } else {
        camState.velYaw = 0;
        camState.velPitch = 0;
      }
      if (Math.abs(camState.velPanX) > 1.0 || Math.abs(camState.velPanZ) > 1.0) {
        camState.goalTarget.x += camState.velPanX * dt;
        camState.goalTarget.z += camState.velPanZ * dt;
        clampTargetBounds(camState.goalTarget);
        camState.velPanX *= flickDecay;
        camState.velPanZ *= flickDecay;
        lastMotionAt = now;
        if (Math.abs(camState.velPanX) > 15 || Math.abs(camState.velPanZ) > 15) {
          lastInteractMotionAt = now;
        }
      } else {
        camState.velPanX = 0;
        camState.velPanZ = 0;
      }
    }

    let isMoving = false;
    let isSignificantlyMoving = false;
    if (camState.flyAnim) {
      const fa = camState.flyAnim;
      fa.elapsed += dt;
      const t = Math.min(1, fa.elapsed / fa.duration);
      const ease = 1 - Math.pow(1 - t, 3);
      camState.target.lerpVectors(fa.startTarget, fa.endTarget, ease);
      camState.dist = fa.startDist + (fa.endDist - fa.startDist) * ease;
      camState.pitch = fa.startPitch + (fa.endPitch - fa.startPitch) * ease;
      camState.yaw = fa.startYaw + (fa.endYaw - fa.startYaw) * ease;
      isMoving = true;
      isSignificantlyMoving = true;
      lastMotionAt = now;
      lastInteractMotionAt = now;
      if (t >= 1) camState.flyAnim = null;
    } else {
      const alpha = 1 - Math.exp(-camState.dampingStrength * dt);
      const dx = camState.goalTarget.x - camState.target.x;
      const dy = camState.goalTarget.y - camState.target.y;
      const dz = camState.goalTarget.z - camState.target.z;
      const dDist = camState.goalDist - camState.dist;
      const dYaw = camState.goalYaw - camState.yaw;
      const dPitch = camState.goalPitch - camState.pitch;

      if (Math.abs(dx) + Math.abs(dy) + Math.abs(dz) > 0.08 || Math.abs(dDist) > 0.25 || Math.abs(dYaw) > 0.0004 || Math.abs(dPitch) > 0.0004) {
        camState.target.x += dx * alpha;
        camState.target.y += dy * alpha;
        camState.target.z += dz * alpha;
        camState.dist += dDist * alpha;
        camState.yaw += dYaw * alpha;
        camState.pitch += dPitch * alpha;
        isMoving = true;
        lastMotionAt = now;
        if (Math.abs(dx) + Math.abs(dy) + Math.abs(dz) > 2.5 || Math.abs(dDist) > 6.0 || Math.abs(dYaw) > 0.004 || Math.abs(dPitch) > 0.004) {
          isSignificantlyMoving = true;
          lastInteractMotionAt = now;
        }
      }
    }

    const activeInteract =
      isPointerDragging ||
      isSignificantlyMoving ||
      (now - lastInputAt < qualityState.interactiveSettleMs) ||
      (now - lastInteractMotionAt < qualityState.interactiveSettleMs);

    // Chuyển 2 mức DPR ổn định: mượt tay khi thao tác, khôi phục 100% độ nét ngay sau ~180ms dừng tay
    setInteractiveState(activeInteract);

    // On severely constrained / software GPUs when stationary, yield breathing room between ambient frames
    // so UI clicks, panels, sliders, search, and GLB commits stay 100% instant (fast GPUs run uncapped 60/120Hz!)
    if (!activeInteract && !timelapseOn && qualityState.emaFrameMs > 75 && (now - lastRenderedAt) < 120) {
      return;
    }

    applyCameraTransform(activeInteract);
    updateTreeFrustumAndLods(now);
    if (pbrStudio) pbrStudio.tick(dt, camera.position, camState.dist, camState.target, activeInteract);
    renderer.render(scene, camera);
    lastRenderedAt = now;
    updateLabelsProjection(false, activeInteract);

    frames++;
    if (now - lastFpsAt >= 500) {
      const fps = frames > 0 ? Math.max(1, Math.round((frames * 1000) / (now - lastFpsAt))) : 0;
      if (fpsBadge) fpsBadge.textContent = `${fps} FPS`;
      if (perfDot) {
        perfDot.className = 'perf-dot ' + (fps >= 45 ? 'good' : (fps >= 24 ? 'mid' : 'low'));
      }
      if (coordsEl) coordsEl.textContent = formatGpsTelemetry();
      if (!isPointerDragging) updateDynamicStreaming(false);
      if (!controlPanel.classList.contains('collapsed')) updateStatsUI();

      frames = 0;
      lastFpsAt = now;
    }
  }

  window.__hcmcViewer = {
    setPaused(v) {
      qaPaused = Boolean(v);
      if (qaPaused) {
        qualityState.isInteracting = false;
        document.body.classList.remove('is-interacting');
        setRendererDprIfNeeded(getTargetBaseDpr(), true);
      }
    },
    renderNow() {
      qualityState.isInteracting = false;
      document.body.classList.remove('is-interacting');
      setRendererDprIfNeeded(getTargetBaseDpr(), true);
      applyCameraTransform(false);
      updateSmartSunShadow(true, false);
      updateTreeFrustumAndLods(performance.now());
      if (pbrStudio) pbrStudio.tick(0.016, camera.position, camState.dist, camState.target, false);
      renderer.render(scene, camera);
      updateLabelsProjection(true, false);
    },
    captureCanvas() {
      this.renderNow();
      return renderer.domElement.toDataURL('image/png');
    },
    setView(x, z, dist, yaw, pitch, minutes, nightPct) {
      cancelFlyAnim();
      qualityState.isInteracting = false;
      document.body.classList.remove('is-interacting');
      setRendererDprIfNeeded(getTargetBaseDpr(), true);
      camState.target.set(x, 18, z);
      camState.goalTarget.set(x, 18, z);
      camState.dist = camState.goalDist = dist;
      camState.yaw = camState.goalYaw = yaw;
      camState.pitch = camState.goalPitch = pitch;
      if (typeof nightPct === 'number') {
        currentNightFactor = nightPct / 100;
        nightSlider.value = nightPct;
        updateAllNightGlow();
      }
      if (typeof minutes === 'number') {
        timeSlider.value = minutes;
        applyTimeOfDay(minutes, false);
      }
      applyCameraTransform(false);
      updateDynamicStreaming(true);
      if (pbrStudio && pbrStudio.refreshUltraHdSatellite) {
        pbrStudio.refreshUltraHdSatellite(camState.goalTarget, loadedTiles, loadedMicroblocks, true);
      }
      updateTreeFrustumAndLods(performance.now());
      markShadowDirty(true);
    },
    getStats() {
      const satSt = (pbrStudio && pbrStudio.getUltraHdSatStats)
        ? pbrStudio.getUltraHdSatStats()
        : { satUltraEnabled: true, satProvider: 'esri', satUltra4kCount: 0, satUltra2kCount: 0, satMb2kCount: 0, satPendingJobs: 0 };
      return {
        tilesLoaded: loadedTiles.size,
        trafficTilesLoaded: loadedTrafficTiles.size,
        microblocksLoaded: loadedMicroblocks.size,
        landmarksLoaded: loadedLandmarks.size,
        pendingLoads: activeLoads + activeMbLoads + activeTrfLoads + activeLmLoads + tileQueue.length + microblockQueue.length + trafficTileQueue.length + landmarkQueue.length + commitQueue.length,
        treesLoaded: totalTreesCount,
        realTreesReady: Boolean(pbrStudio && pbrStudio.treePrototypes && pbrStudio.treePrototypes.ready),
        hasEnvMap: Boolean(scene.environment),
        drawCalls: renderer.info.render.calls,
        triangles: renderer.info.render.triangles,
        dpr: qualityState.appliedDpr,
        emaFrameMs: +qualityState.emaFrameMs.toFixed(1),
        adaptiveLodScale: qualityState.adaptiveLodScale,
        shadowFrozen: isShadowFrozen,
        isInteracting: qualityState.isInteracting,
        commitQueueLen: commitQueue.length,
        satUltraEnabled: satSt.satUltraEnabled,
        satProvider: satSt.satProvider,
        satUltra4kCount: satSt.satUltra4kCount,
        satUltra2kCount: satSt.satUltra2kCount,
        satMb2kCount: satSt.satMb2kCount,
        satPendingJobs: satSt.satPendingJobs,
      };
    },
  };

  if (pbrStudio && pbrStudio.isSoftwareGpu) applyQualityTier(qualityState.tier);
  if (scene.fog) scene.fog.density = 8 * 0.000012;
  applyTimeOfDay(570, false);
  syncWorldIndex(true);
  setInterval(() => syncWorldIndex(true), 60000);
  requestAnimationFrame(animate);
})();
