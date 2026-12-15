/* ============================================================================
 * pbr_studio_engine.js — HCMC 3D Digital Twin Photorealistic PBR Studio v7.0
 *  - Dynamic Sky Dome + Luminous Tropical Horizon + PMREMGenerator IBL
 *  - Zero-String 53-bit Spatial Hash Union-Find Whole-Building Grouping
 *  - Per-Tile Merged Roof PBR Pools (Cuts Tile Draw Calls by ~65% Zero-Loss!)
 *  - Reversible Non-Destructive Index Filtering (Zero Parent Tile Reload Flash)
 *  - 3-Tier Tropical Tree Prototypes (LOD0 / LOD1 / Ultra-Light LOD2)
 *  - Zero-GC Frame Tick + Distance-Adaptive City Life & Water Shaders
 * ============================================================================ */
(function () {
  'use strict';

  const ARCH_METRICS = {
    tube_house:     { key: 'facade_tube_house',     w: 16.0, h: 13.6, metal: 0.06, rough: 0.90, env: 0.72, emiMax: 0.92 },
    shophouse:      { key: 'facade_shophouse',      w: 20.0, h: 16.0, metal: 0.12, rough: 0.86, env: 0.84, emiMax: 1.00 },
    villa_colonial: { key: 'facade_villa_colonial', w: 18.0, h: 12.0, metal: 0.05, rough: 0.92, env: 0.68, emiMax: 0.82 },
    apartment:      { key: 'facade_apartment',      w: 28.0, h: 24.0, metal: 0.18, rough: 0.78, env: 1.02, emiMax: 1.08 },
    modern_tower:   { key: 'facade_modern_tower',   w: 28.0, h: 32.0, metal: 0.16, rough: 0.26, env: 1.45, emiMax: 1.38 },
    industrial:     { key: 'facade_industrial',     w: 24.0, h: 12.0, metal: 0.38, rough: 0.74, env: 0.86, emiMax: 0.62 },
  };

  function hash2D(x, z) {
    const h = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
    return h - Math.floor(h);
  }

  function classifyBuildingArchetype(meshName, matName) {
    const s = ((meshName || '') + ' ' + (matName || '')).toUpperCase();
    if (s.includes('TOWER') || s.includes('CURTAIN') || s.includes('SKYSCRAPER') || s.includes('CBD') || s.includes('GLASS') || s.includes('GLAZING')) return 'modern_tower';
    if (s.includes('APARTMENT') || s.includes('CONDO')) return 'apartment';
    if (s.includes('VILLA') || s.includes('COLONIAL') || s.includes('HERITAGE')) return 'villa_colonial';
    if (s.includes('SHOPHOUSE') || s.includes('COMMERCIAL')) return 'shophouse';
    if (s.includes('INDUSTRIAL') || s.includes('PORT') || s.includes('WAREHOUSE')) return 'industrial';
    return 'tube_house';
  }

  function readNormalizedColor(colAttr, idx, outArr) {
    let r = colAttr.getX(idx);
    let g = colAttr.getY(idx);
    let b = colAttr.getZ(idx);
    // Three.js r128 BufferAttribute.getX() returns raw integers for normalized Uint8/Uint16 arrays
    if (r > 1.5 || g > 1.5 || b > 1.5) {
      const denom = (colAttr.array instanceof Uint16Array) ? 65535.0 : 255.0;
      r /= denom;
      g /= denom;
      b /= denom;
    } else if (colAttr.normalized && (colAttr.array instanceof Uint8Array || colAttr.array instanceof Uint16Array)) {
      const denom = (colAttr.array instanceof Uint16Array) ? 65535.0 : 255.0;
      r /= denom;
      g /= denom;
      b /= denom;
    }
    outArr[0] = r < 0 ? 0 : (r > 1 ? 1 : r);
    outArr[1] = g < 0 ? 0 : (g > 1 ? 1 : g);
    outArr[2] = b < 0 ? 0 : (b > 1 ? 1 : b);
  }

  function pointInAnyBox(x, z, boxes) {
    if (!boxes || !boxes.length) return false;
    for (let i = 0; i < boxes.length; i++) {
      const b = boxes[i];
      if (x >= b.x_min && x <= b.x_max && z >= b.z_min && z <= b.z_max) return true;
    }
    return false;
  }

  function pointInCutout(x, z, co, scale) {
    const dx = x - co.x;
    const dz = z - co.z;
    const s = scale || 1.0;
    if (co.hx > 0 && co.hz > 0) {
      const lx = dx * co.cosR - dz * co.sinR;
      const lz = dx * co.sinR + dz * co.cosR;
      return Math.abs(lx) <= co.hx * s && Math.abs(lz) <= co.hz * s;
    }
    return dx * dx + dz * dz <= co.r2 * s * s;
  }

  function pointInAnyCutout(x, z, cutouts) {
    if (!cutouts || !cutouts.length) return false;
    for (let k = 0; k < cutouts.length; k++) {
      if (pointInCutout(x, z, cutouts[k], 1.0)) return true;
    }
    return false;
  }

  // Zero-boxing growable Float32 buffer for fast geometry building without 1M-element JS array churn
  function createFloatBuffer(initialCapacity) {
    let data = new Float32Array(Math.max(64, initialCapacity || 1024));
    let len = 0;
    function ensure(extra) {
      const need = len + extra;
      if (need <= data.length) return;
      let nextCap = data.length * 2;
      while (nextCap < need) nextCap *= 2;
      const next = new Float32Array(nextCap);
      next.set(data.subarray(0, len));
      data = next;
    }
    return {
      get length() { return len; },
      push2(a, b) {
        ensure(2);
        data[len] = a; data[len + 1] = b;
        len += 2;
      },
      push3(a, b, c) {
        ensure(3);
        data[len] = a; data[len + 1] = b; data[len + 2] = c;
        len += 3;
      },
      push6(a, b, c, d, e, f) {
        ensure(6);
        data[len] = a; data[len + 1] = b; data[len + 2] = c;
        data[len + 3] = d; data[len + 4] = e; data[len + 5] = f;
        len += 6;
      },
      push9(a, b, c, d, e, f, g, h, i) {
        ensure(9);
        data[len] = a; data[len + 1] = b; data[len + 2] = c;
        data[len + 3] = d; data[len + 4] = e; data[len + 5] = f;
        data[len + 6] = g; data[len + 7] = h; data[len + 8] = i;
        len += 9;
      },
      toFloat32Array() {
        return data.slice(0, len);
      },
    };
  }

  function createBucketBuffers(capTris) {
    const t = Math.max(32, capTris || 256);
    return {
      pos: createFloatBuffer(t * 9),
      nrm: createFloatBuffer(t * 9),
      uv: createFloatBuffer(t * 6),
      col: createFloatBuffer(t * 9),
      cent: createFloatBuffer(t * 2),
    };
  }

  function buildMeshFromBuffers(bufs, material, name, castShadow, isRoofDetail, roofDetailsVisible) {
    if (bufs.pos.length === 0) return null;
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(bufs.pos.toFloat32Array(), 3));
    g.setAttribute('normal', new THREE.BufferAttribute(bufs.nrm.toFloat32Array(), 3));
    g.setAttribute('uv', new THREE.BufferAttribute(bufs.uv.toFloat32Array(), 2));
    g.setAttribute('color', new THREE.BufferAttribute(bufs.col.toFloat32Array(), 3));
    g.computeBoundingSphere();
    const m = new THREE.Mesh(g, material);
    m.name = name;
    m.userData.triCenters = bufs.cent.toFloat32Array();
    m.userData.wasNonIndexed = true;
    m.castShadow = castShadow;
    m.receiveShadow = true;
    if (isRoofDetail) {
      m.userData.isRoofDetail = true;
      m.visible = !!roofDetailsVisible;
    }
    return m;
  }

  // Lossless 53-bit numeric spatial hash (5cm XZ precision, 10cm Y precision) — ZERO strings!
  function encodeSpatialKey(x, y, z) {
    let qx = Math.round((x + 20000.0) * 20.0);
    let qz = Math.round((z + 20000.0) * 20.0);
    let qy = Math.round((y + 100.0) * 10.0);
    if (qx < 0) qx = 0; else if (qx > 1048575) qx = 1048575;
    if (qz < 0) qz = 0; else if (qz > 1048575) qz = 1048575;
    if (qy < 0) qy = 0; else if (qy > 8191) qy = 8191;
    return (qx * 1048576 + qz) * 8192 + qy;
  }

  // Build ultra-lightweight 14-triangle procedural LOD2 canopy geometry matching each species' scale
  function buildTreeLod2Geometry(srcGeo, spIndex) {
    srcGeo.computeBoundingBox();
    const bb = srcGeo.boundingBox;
    const minY = bb ? bb.min.y : 0;
    const maxY = bb ? bb.max.y : 8;
    const h = Math.max(2.0, maxY - minY);
    const rx = bb ? Math.max(1.2, (bb.max.x - bb.min.x) * 0.48) : 2.6;
    const rz = bb ? Math.max(1.2, (bb.max.z - bb.min.z) * 0.48) : 2.6;
    const rad = 0.5 * (rx + rz);

    // Compact 5-sided low-poly tropical crown + tapered trunk (18 tris total vs 173 in LOD0!)
    const crownBaseY = minY + h * 0.34;
    const crownMidY = minY + h * 0.68;
    const crownTopY = maxY;
    const sides = 5;
    const pos = [];
    const nrm = [];
    const col = [];

    const foliagePalette = [
      [0.13, 0.31, 0.17], // Sao Den
      [0.19, 0.39, 0.20], // Me Tay
      [0.15, 0.35, 0.22], // Co Dau
      [0.23, 0.43, 0.22], // Ban Duoc
    ];
    const fc = foliagePalette[spIndex % 4];
    const tc = [0.27, 0.20, 0.14];

    function addTri(ax, ay, az, bx, by, bz, cx, cy, cz, cr, cg, cb) {
      const e1x = bx - ax, e1y = by - ay, e1z = bz - az;
      const e2x = cx - ax, e2y = cy - ay, e2z = cz - az;
      let nx = e1y * e2z - e1z * e2y;
      let ny = e1z * e2x - e1x * e2z;
      let nz = e1x * e2y - e1y * e2x;
      const l = Math.hypot(nx, ny, nz) || 1;
      nx /= l; ny /= l; nz /= l;
      pos.push(ax, ay, az, bx, by, bz, cx, cy, cz);
      nrm.push(nx, ny, nz, nx, ny, nz, nx, ny, nz);
      col.push(cr, cg, cb, cr, cg, cb, cr, cg, cb);
    }

    for (let i = 0; i < sides; i++) {
      const a0 = (i / sides) * Math.PI * 2;
      const a1 = ((i + 1) / sides) * Math.PI * 2;
      const c0 = Math.cos(a0), s0 = Math.sin(a0);
      const c1 = Math.cos(a1), s1 = Math.sin(a1);
      // Upper crown pyramid
      addTri(c0 * rad, crownMidY, s0 * rad, 0, crownTopY, 0, c1 * rad, crownMidY, s1 * rad, fc[0] * 1.12, fc[1] * 1.12, fc[2] * 1.08);
      // Lower crown skirt
      addTri(c0 * rad * 0.72, crownBaseY, s0 * rad * 0.72, c0 * rad, crownMidY, s0 * rad, c1 * rad, crownMidY, s1 * rad, fc[0] * 0.82, fc[1] * 0.85, fc[2] * 0.82);
    }
    // Simple 3-sided trunk prism (3 tris)
    const tr = rad * 0.14;
    for (let i = 0; i < 3; i++) {
      const a0 = (i / 3) * Math.PI * 2;
      const a1 = ((i + 1) / 3) * Math.PI * 2;
      addTri(Math.cos(a0) * tr, minY, Math.sin(a0) * tr, 0, crownBaseY + h * 0.1, 0, Math.cos(a1) * tr, minY, Math.sin(a1) * tr, tc[0], tc[1], tc[2]);
    }

    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute('normal', new THREE.Float32BufferAttribute(nrm, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
    g.computeBoundingSphere();
    return g;
  }

  function createPbrStudio(renderer, scene, gltfLoader) {
    const texLoader = new THREE.TextureLoader();
    const maxAniso = Math.min(16, renderer.capabilities.getMaxAnisotropy ? renderer.capabilities.getMaxAnisotropy() : 8);
    const maxTexSize = (renderer.capabilities && renderer.capabilities.maxTextureSize) || 4096;
    const pmremGenerator = new THREE.PMREMGenerator(renderer);
    pmremGenerator.compileEquirectangularShader();

    function loadRepeatTex(url, isSRGB) {
      const tex = texLoader.load(url);
      tex.wrapS = THREE.RepeatWrapping;
      tex.wrapT = THREE.RepeatWrapping;
      tex.anisotropy = maxAniso;
      tex.encoding = isSRGB ? THREE.sRGBEncoding : THREE.LinearEncoding;
      return tex;
    }

    // 1. Dynamic Procedural Rayleigh/Mie Optical Sky + Multi-Layer 3D Perspective Clouds + Stars + PMREM IBL
    const skyCanvas = document.createElement('canvas');
    skyCanvas.width = 512;
    skyCanvas.height = 256;
    const skyCtx = skyCanvas.getContext('2d');
    const skyTex = new THREE.CanvasTexture(skyCanvas);
    skyTex.mapping = THREE.EquirectangularReflectionMapping;
    skyTex.encoding = THREE.sRGBEncoding;

    const skyShaderUniforms = {
      uSunDir: { value: new THREE.Vector3(0.42, 0.72, 0.35).normalize() },
      uSkyTop: { value: new THREE.Color(0x1f62b8) },
      uSkyHor: { value: new THREE.Color(0xd2ecfc) },
      uSkyGnd: { value: new THREE.Color(0x6b8aa6) },
      uDayFactor: { value: 0.88 },
      uGoldenBlend: { value: 0.0 },
      uNightFactor: { value: 0.15 },
      uSkyTime: { value: 0.0 },
      uAtmosSky: { value: 1.0 },
    };

    const visibleSkyMat = new THREE.ShaderMaterial({
      uniforms: skyShaderUniforms,
      side: THREE.BackSide,
      depthWrite: false,
      fog: false,
      vertexShader: [
        'varying vec3 vSkyLocalDir;',
        'void main() {',
        '  vSkyLocalDir = normalize(position);',
        '  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);',
        '}',
      ].join('\n'),
      fragmentShader: [
        'varying vec3 vSkyLocalDir;',
        'uniform vec3 uSunDir;',
        'uniform vec3 uSkyTop;',
        'uniform vec3 uSkyHor;',
        'uniform vec3 uSkyGnd;',
        'uniform float uDayFactor;',
        'uniform float uGoldenBlend;',
        'uniform float uNightFactor;',
        'uniform float uSkyTime;',
        'uniform float uAtmosSky;',
        '',
        'float sHash(vec2 p) {',
        '  p = fract(p * vec2(123.34, 456.21));',
        '  p += dot(p, p + 45.32);',
        '  return fract(p.x * p.y);',
        '}',
        'float sNoise(vec2 p) {',
        '  vec2 i = floor(p);',
        '  vec2 f = fract(p);',
        '  vec2 u = f * f * (3.0 - 2.0 * f);',
        '  return mix(',
        '    mix(sHash(i), sHash(i + vec2(1.0, 0.0)), u.x),',
        '    mix(sHash(i + vec2(0.0, 1.0)), sHash(i + vec2(1.0, 1.0)), u.x),',
        '    u.y',
        '  );',
        '}',
        'float sFbm(vec2 p) {',
        '  float v = 0.0;',
        '  float a = 0.5;',
        '  mat2 rot = mat2(0.80, -0.60, 0.60, 0.80);',
        '  for (int i = 0; i < 4; i++) {',
        '    v += a * sNoise(p);',
        '    p = rot * p * 2.04 + vec2(17.1, 31.7);',
        '    a *= 0.5;',
        '  }',
        '  return v;',
        '}',
        '',
        'void main() {',
        '  vec3 dir = normalize(vSkyLocalDir);',
        '  float elev = dir.y;',
        '  float up = clamp(elev, 0.0, 1.0);',
        '  float down = clamp(-elev, 0.0, 1.0);',
        '',
        '  vec3 zenCol = mix(vec3(0.025, 0.055, 0.125), mix(vec3(0.09, 0.34, 0.76), vec3(0.16, 0.34, 0.62), uGoldenBlend), pow(uDayFactor, 0.82));',
        '  vec3 midCol = mix(vec3(0.045, 0.095, 0.19), mix(vec3(0.28, 0.60, 0.90), vec3(0.68, 0.55, 0.64), uGoldenBlend), pow(uDayFactor, 0.85));',
        '  vec3 horCol = mix(vec3(0.075, 0.135, 0.24), mix(vec3(0.76, 0.89, 0.98), vec3(0.98, 0.68, 0.44), uGoldenBlend), pow(uDayFactor, 0.75));',
        '',
        '  vec3 skyCol = mix(horCol, midCol, smoothstep(0.0, 0.22, up));',
        '  skyCol = mix(skyCol, zenCol, smoothstep(0.16, 0.78, up));',
        '  if (elev < 0.0) {',
        '    skyCol = mix(horCol, uSkyGnd * 0.78, smoothstep(0.0, 0.25, down));',
        '  }',
        '',
        '  vec3 sunN = normalize(uSunDir);',
        '  float sunCos = max(dot(dir, sunN), 0.0);',
        '  float sunVis = smoothstep(0.05, 0.45, uDayFactor);',
        '  vec3 sunWarm = mix(vec3(1.0, 0.95, 0.85), vec3(1.0, 0.58, 0.24), uGoldenBlend);',
        '  skyCol += sunWarm * (pow(sunCos, 9.0) * 0.24 + pow(sunCos, 64.0) * 0.45 + pow(sunCos, 380.0) * 0.95) * sunVis;',
        '',
        '  if (uNightFactor > 0.12 && elev > 0.01) {',
        '    float nStr = smoothstep(0.12, 0.65, uNightFactor) * (1.0 - smoothstep(0.15, 0.65, uDayFactor));',
        '    vec2 starGrid = floor((dir.xz / (elev + 0.35)) * 220.0);',
        '    float starSeed = sHash(starGrid);',
        '    float starDot = step(0.9945, starSeed) * smoothstep(0.05, 0.35, elev);',
        '    skyCol += vec3(0.82, 0.90, 1.0) * starDot * nStr * 0.78;',
        '    float cityGlow = exp(-abs(elev) * 14.0) * (0.55 + 0.45 * sNoise(dir.xz * 3.0));',
        '    skyCol += vec3(0.24, 0.16, 0.10) * cityGlow * nStr;',
        '  }',
        '',
        '  if (uAtmosSky > 0.5 && elev > 0.003) {',
        '    vec2 cUv = (dir.xz / (elev + 0.24)) * 0.85 + vec2(uSkyTime * 0.012, uSkyTime * 0.005);',
        '    vec2 warp = vec2(sFbm(cUv * 0.55 + vec2(3.1, 7.4)), sFbm(cUv * 0.55 + vec2(8.6, 2.3)));',
        '    float cDens = sFbm(cUv + warp * 0.52);',
        '    float cFine = sFbm(cUv * 2.15 - vec2(uSkyTime * 0.008, 0.0));',
        '    float cov = smoothstep(0.37, 0.69, cDens * 0.75 + cFine * 0.25);',
        '    float litSample = sFbm(cUv + warp * 0.52 + sunN.xz * 0.14);',
        '    float selfShadow = clamp(0.62 + (cDens - litSample) * 2.2, 0.32, 1.15);',
        '    vec3 cloudLit = mix(vec3(0.14, 0.20, 0.30), mix(vec3(1.0, 1.0, 1.0), vec3(1.0, 0.78, 0.56), uGoldenBlend), pow(uDayFactor, 0.75));',
        '    vec3 cloudShade = mix(vec3(0.06, 0.10, 0.18), mix(vec3(0.62, 0.73, 0.86), vec3(0.56, 0.44, 0.54), uGoldenBlend), pow(uDayFactor, 0.75));',
        '    vec3 cloudCol = mix(cloudShade, cloudLit, selfShadow);',
        '    cloudCol += sunWarm * pow(sunCos, 14.0) * 0.35 * sunVis * (1.0 - cov * 0.45);',
        '    float horizonFade = smoothstep(0.003, 0.042, elev) * (1.0 - smoothstep(0.75, 0.99, elev) * 0.35);',
        '    float cloudVis = cov * horizonFade * mix(0.30, 0.94, clamp(uDayFactor + uGoldenBlend * 0.35, 0.0, 1.0));',
        '    skyCol = mix(skyCol, cloudCol, cloudVis);',
        '  }',
        '',
        '  gl_FragColor = vec4(skyCol, 1.0);',
        '}',
      ].join('\n'),
    });
    const visibleSkyDome = new THREE.Mesh(new THREE.SphereGeometry(38000, 40, 24), visibleSkyMat);
    visibleSkyDome.frustumCulled = false;
    visibleSkyDome.renderOrder = -10;
    scene.add(visibleSkyDome);

    // Lightweight dummy cloudDome reference kept synced for backward compatibility
    const cloudMat = new THREE.MeshBasicMaterial({
      color: new THREE.Color(0xffffff),
      transparent: true,
      opacity: 0.0,
      depthWrite: false,
    });
    const cloudDome = new THREE.Mesh(new THREE.SphereGeometry(36500, 12, 8), cloudMat);
    cloudDome.visible = false;
    cloudDome.frustumCulled = false;
    scene.add(cloudDome);

    // Selective Iconic Night Beacons (0% impact in daytime; soft additive glow on Ba Son Bridge & supertall spires at night)
    const glowCanvas = document.createElement('canvas');
    glowCanvas.width = 64;
    glowCanvas.height = 64;
    const gCtx = glowCanvas.getContext('2d');
    const gGrad = gCtx.createRadialGradient(32, 32, 1, 32, 32, 31);
    gGrad.addColorStop(0.0, 'rgba(255,255,255,1.0)');
    gGrad.addColorStop(0.22, 'rgba(255,244,218,0.65)');
    gGrad.addColorStop(0.55, 'rgba(255,220,160,0.18)');
    gGrad.addColorStop(1.0, 'rgba(255,200,120,0.0)');
    gCtx.fillStyle = gGrad;
    gCtx.fillRect(0, 0, 64, 64);
    const nightGlowTex = new THREE.CanvasTexture(glowCanvas);
    nightGlowTex.encoding = THREE.sRGBEncoding;

    const beaconColors = {
      gold: new THREE.Color(0xffc966),
      amber: new THREE.Color(0xff9d47),
      cyan: new THREE.Color(0x52d1ff),
      crimson: new THREE.Color(0xff5268),
    };
    const beaconMats = {
      gold: new THREE.SpriteMaterial({ map: nightGlowTex, color: beaconColors.gold, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: 0, fog: false }),
      amber: new THREE.SpriteMaterial({ map: nightGlowTex, color: beaconColors.amber, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: 0, fog: false }),
      cyan: new THREE.SpriteMaterial({ map: nightGlowTex, color: beaconColors.cyan, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: 0, fog: false }),
      crimson: new THREE.SpriteMaterial({ map: nightGlowTex, color: beaconColors.crimson, blending: THREE.AdditiveBlending, depthWrite: false, transparent: true, opacity: 0, fog: false }),
    };
    const nightBeaconGroup = new THREE.Group();
    nightBeaconGroup.name = 'SAIGON_NIGHT_BEACONS';
    nightBeaconGroup.visible = false;
    const beaconSpecs = [
      { x: 2395, y: 465, z: -1620, s: 120, k: 'cyan' },    // Landmark 81 Spire
      { x: 396,  y: 266, z: 922,   s: 88,  k: 'gold' },    // Bitexco Financial Tower
      { x: 682,  y: 210, z: 610,   s: 72,  k: 'cyan' },    // Vietcombank Tower
      { x: 915,  y: 245, z: -185,  s: 78,  k: 'amber' },   // Marina Central Tower
      { x: 1212.6, y: 117, z: 7.5,   s: 64, k: 'gold' },    // Ba Son Bridge Leaning Pylon Top
      { x: 1175,   y: 44,  z: -6,    s: 42, k: 'amber' },   // Ba Son Bridge Cables W
      { x: 1198,   y: 48,  z: 4,     s: 42, k: 'cyan' },    // Ba Son Bridge Cables E
      { x: 2090.6, y: 24,  z: -698.9, s: 48, k: 'gold' },   // Thu Thiem 1 Bridge
      { x: 3137.8, y: 26,  z: -2132.4, s: 54, k: 'cyan' },  // Saigon Bridges 1 & 2
      { x: 5130.2, y: 148, z: 3765.1, s: 66, k: 'gold' },   // Phu My Bridge Pylon East
      { x: 4797.4, y: 148, z: 3926.8, s: 66, k: 'gold' },   // Phu My Bridge Pylon West
      { x: 2045, y: 345, z: -180,  s: 85,  k: 'crimson' }, // Empire City Thu Thiem
    ];
    beaconSpecs.forEach(bs => {
      const sp = new THREE.Sprite(beaconMats[bs.k]);
      sp.position.set(bs.x, bs.y, bs.z);
      sp.scale.set(bs.s, bs.s, 1);
      nightBeaconGroup.add(sp);
    });
    scene.add(nightBeaconGroup);

    let envRT = null;
    let lastPmremMinutes = -999;
    let lastDayFactor = 0.85;
    let lastNightSlider = 0.38;

    // Pre-allocated color scratch objects (Zero per-call GC in updateEnvironment!)
    const _topNight = new THREE.Color(0x030a18);
    const _topDay = new THREE.Color(0x2878cc);
    const _topGolden = new THREE.Color(0x2e64a8);
    const _horNight = new THREE.Color(0x0b1c36);
    const _horDay = new THREE.Color(0xc5e6f8);
    const _horGolden = new THREE.Color(0xf6be8b);
    const _gndNight = new THREE.Color(0x050b16);
    const _gndDay = new THREE.Color(0x7c96ad);
    const _gndGolden = new THREE.Color(0x7c706a);
    const _sunDay = new THREE.Color(0xfff7e8);
    const _sunGolden = new THREE.Color(0xffca82);
    const _waterNight = new THREE.Color(0x071a32);
    const _waterDay = new THREE.Color(0x164652);
    const _waterGolden = new THREE.Color(0x284b56);
    const _white = new THREE.Color(0xffffff);
    const _cTop = new THREE.Color();
    const _cHor = new THREE.Color();
    const _cGnd = new THREE.Color();
    const _cDayTop = new THREE.Color();
    const _cDayHor = new THREE.Color();
    const _cDayGnd = new THREE.Color();
    const _cSun = new THREE.Color();

    function computeEffectiveNightFactor(sliderVal, dayF) {
      const t = Math.max(0.0, Math.min(1.0, (0.62 - dayF) / 0.40));
      const twilightWeight = t * t * (3.0 - 2.0 * t);
      const manualPreview = sliderVal > 0.65 ? ((sliderVal - 0.65) / 0.35) * 0.45 : 0.0;
      const weight = Math.max(twilightWeight, manualPreview);
      return sliderVal * (0.04 + 0.96 * weight);
    }

    function paintEquirectSky(topHex, horHex, gndHex, sunHex, sunU, sunV, sunGlow, isAtmosAAA) {
      const w = skyCanvas.width;
      const h = skyCanvas.height;
      const grad = skyCtx.createLinearGradient(0, 0, 0, h);
      grad.addColorStop(0.00, topHex);
      grad.addColorStop(0.30, topHex);
      grad.addColorStop(0.49, horHex);
      grad.addColorStop(0.56, gndHex);
      grad.addColorStop(1.00, gndHex);
      skyCtx.fillStyle = grad;
      skyCtx.fillRect(0, 0, w, h);

      if (sunGlow > 0.04) {
        const sx = sunU * w;
        const sy = sunV * h;
        const outerR = isAtmosAAA ? w * 0.34 : w * 0.22;
        const rg = skyCtx.createRadialGradient(sx, sy, 1, sx, sy, outerR);
        rg.addColorStop(0.0, '#ffffff');
        rg.addColorStop(0.035, sunHex);
        rg.addColorStop(0.18, sunHex + (isAtmosAAA ? 'cc' : 'aa'));
        rg.addColorStop(0.52, sunHex + (isAtmosAAA ? '44' : '28'));
        rg.addColorStop(1.0, sunHex + '00');
        skyCtx.fillStyle = rg;
        skyCtx.fillRect(0, 0, w, h);
      }
      skyTex.needsUpdate = true;
    }

    function rebuildPMREM() {
      const nextRT = pmremGenerator.fromEquirectangular(skyTex);
      scene.environment = nextRT.texture;
      if (envRT) envRT.dispose();
      envRT = nextRT;
    }

    // 2. Shared Saigon 1024x1024 Photorealistic PBR Materials (Zero Checkerboard, Zero VRAM Duplication!)
    const PBR_VER = '?v=6';
    const sharedWallMats = {};
    const sharedRoofPool = {
      concrete: new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_ROOF_CONCRETE',
        color: new THREE.Color(0xffffff),
        map: loadRepeatTex('./assets/pbr/roof_concrete_albedo.jpg' + PBR_VER, true),
        normalMap: loadRepeatTex('./assets/pbr/roof_concrete_normal.jpg' + PBR_VER, false),
        normalScale: new THREE.Vector2(0.55, 0.55),
        roughnessMap: loadRepeatTex('./assets/pbr/roof_concrete_rough.jpg' + PBR_VER, false),
        roughness: 0.90,
        metalness: 0.05,
        vertexColors: true,
        envMapIntensity: 0.62,
      }),
      terracotta: new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_ROOF_TERRACOTTA',
        color: new THREE.Color(0xffffff),
        map: loadRepeatTex('./assets/pbr/roof_terracotta_albedo.jpg' + PBR_VER, true),
        normalMap: loadRepeatTex('./assets/pbr/roof_terracotta_normal.jpg' + PBR_VER, false),
        normalScale: new THREE.Vector2(0.85, 0.85),
        roughnessMap: loadRepeatTex('./assets/pbr/roof_terracotta_rough.jpg' + PBR_VER, false),
        roughness: 0.86,
        metalness: 0.04,
        vertexColors: true,
        envMapIntensity: 0.65,
      }),
      metal: new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_ROOF_METAL',
        color: new THREE.Color(0xffffff),
        map: loadRepeatTex('./assets/pbr/roof_metal_albedo.jpg' + PBR_VER, true),
        normalMap: loadRepeatTex('./assets/pbr/roof_metal_normal.jpg' + PBR_VER, false),
        normalScale: new THREE.Vector2(0.70, 0.70),
        roughnessMap: loadRepeatTex('./assets/pbr/roof_metal_rough.jpg' + PBR_VER, false),
        roughness: 0.56,
        metalness: 0.34,
        vertexColors: true,
        envMapIntensity: 0.88,
      }),
    };
    Object.values(sharedRoofPool).forEach(m => { m.userData = { isStudioShared: true }; });
    const sharedRoofMats = {
      tube_house: sharedRoofPool.terracotta,
      shophouse: sharedRoofPool.terracotta,
      villa_colonial: sharedRoofPool.terracotta,
      apartment: sharedRoofPool.concrete,
      modern_tower: sharedRoofPool.concrete,
      industrial: sharedRoofPool.metal,
    };

    const contactAoUniform = { value: 1.0 };

    Object.keys(ARCH_METRICS).forEach(arch => {
      const cfg = ARCH_METRICS[arch];
      const base = './assets/pbr/' + cfg.key;
      const wallMat = new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_WALL_' + arch.toUpperCase(),
        map: loadRepeatTex(base + '_albedo.jpg' + PBR_VER, true),
        normalMap: loadRepeatTex(base + '_normal.jpg' + PBR_VER, false),
        normalScale: new THREE.Vector2(0.78, 0.78),
        roughnessMap: loadRepeatTex(base + '_rough.jpg' + PBR_VER, false),
        roughness: cfg.rough,
        metalness: cfg.metal,
        emissive: new THREE.Color(0xffffff),
        emissiveMap: loadRepeatTex(base + '_emissive.jpg' + PBR_VER, true),
        emissiveIntensity: 0.03 * cfg.emiMax,
        vertexColors: true,
        envMapIntensity: cfg.env,
      });
      wallMat.onBeforeCompile = function (shader) {
        shader.uniforms.uWallHScale = { value: cfg.h };
        shader.uniforms.uContactAoEnabled = contactAoUniform;
        shader.vertexShader = 'varying float vWallHeightM;\nuniform float uWallHScale;\n' + shader.vertexShader.replace(
          '#include <uv_vertex>',
          '#include <uv_vertex>\n  vWallHeightM = uv.y * uWallHScale;'
        );
        shader.fragmentShader = 'varying float vWallHeightM;\nuniform float uContactAoEnabled;\n' + shader.fragmentShader.replace(
          '#include <map_fragment>',
          `#include <map_fragment>
          if (uContactAoEnabled > 0.5) {
            float contactAo = mix(0.56, 1.0, smoothstep(0.0, 8.5, vWallHeightM));
            float topAccent = mix(0.92, 1.12, smoothstep(10.0, 56.0, vWallHeightM));
            diffuseColor.rgb *= contactAo * topAccent;
          }`
        );
      };
      wallMat.customProgramCacheKey = () => 'hcmc-wall-ao-' + arch;
      wallMat.userData = { isStudioShared: true, emiMax: cfg.emiMax };
      sharedWallMats[arch] = wallMat;
    });

    // Shared Animated Saigon River PBR Water Material (Non-periodic FBM Domain-Warped Ripples, Zero Diagonal Stripes!)
    const waterNormalTex = loadRepeatTex('./assets/pbr/water_normal.png', false);
    const waterUniforms = {
      uWaterTime: { value: 0.0 },
      uWaterNightFactor: { value: 0.25 },
      uWaterDayFactor: { value: 0.85 },
      uWaterSunDir: { value: new THREE.Vector3(0.4, 0.7, 0.4) },
      uWaterSkyColor: { value: new THREE.Color(0x6ab4d8) },
      uWaterEnabled: { value: 1.0 },
    };
    const sharedWaterMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_SAIGON_RIVER_WATER',
      color: new THREE.Color(0x164652),
      roughness: 0.11,
      metalness: 0.42,
      envMapIntensity: 1.45,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    sharedWaterMat.onBeforeCompile = function (shader) {
      shader.uniforms.uWaterTime = waterUniforms.uWaterTime;
      shader.uniforms.uWaterNightFactor = waterUniforms.uWaterNightFactor;
      shader.uniforms.uWaterDayFactor = waterUniforms.uWaterDayFactor;
      shader.uniforms.uWaterSunDir = waterUniforms.uWaterSunDir;
      shader.uniforms.uWaterSkyColor = waterUniforms.uWaterSkyColor;
      shader.uniforms.uWaterEnabled = waterUniforms.uWaterEnabled;

      shader.vertexShader = 'varying vec3 vWaterWorldPos;\n' + shader.vertexShader.replace(
        '#include <worldpos_vertex>',
        '#include <worldpos_vertex>\n  vWaterWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;'
      );

      const waterNoiseHeader = [
        'varying vec3 vWaterWorldPos;',
        'uniform float uWaterTime;',
        'uniform float uWaterNightFactor;',
        'uniform float uWaterDayFactor;',
        'uniform vec3 uWaterSunDir;',
        'uniform vec3 uWaterSkyColor;',
        'uniform float uWaterEnabled;',
        'float wHash2(vec2 p) {',
        '  p = fract(p * vec2(127.1, 311.7));',
        '  p += dot(p, p + 34.23);',
        '  return fract(p.x * p.y);',
        '}',
        'float wNoise2(vec2 p) {',
        '  vec2 i = floor(p);',
        '  vec2 f = fract(p);',
        '  vec2 u = f * f * (3.0 - 2.0 * f);',
        '  return mix(',
        '    mix(wHash2(i), wHash2(i + vec2(1.0, 0.0)), u.x),',
        '    mix(wHash2(i + vec2(0.0, 1.0)), wHash2(i + vec2(1.0, 1.0)), u.x),',
        '    u.y',
        '  );',
        '}',
        'float wFbm3(vec2 p) {',
        '  float s = 0.0;',
        '  float a = 0.5;',
        '  mat2 rotW = mat2(0.80, -0.60, 0.60, 0.80);',
        '  for (int i = 0; i < 3; i++) {',
        '    s += a * wNoise2(p);',
        '    p = rotW * p * 2.07 + vec2(11.3, 27.9);',
        '    a *= 0.5;',
        '  }',
        '  return s;',
        '}',
      ].join('\n');

      shader.fragmentShader = waterNoiseHeader + '\n' + shader.fragmentShader.replace(
        '#include <normal_fragment_maps>',
        `#include <normal_fragment_maps>
        if (uWaterEnabled > 0.5) {
          vec2 wp = vWaterWorldPos.xz;
          float camDistW = length(cameraPosition - vWaterWorldPos);
          float macroFade = 1.0 - smoothstep(480.0, 2600.0, camDistW);
          float microFade = 1.0 - smoothstep(120.0, 720.0, camDistW);
          float tW = uWaterTime;
          vec2 warpW = vec2(
            wFbm3(wp * 0.024 + vec2(tW * 0.07, -tW * 0.05)),
            wFbm3(wp * 0.024 + vec2(-tW * 0.06, tW * 0.08) + vec2(4.7, 9.2))
          );
          vec2 pBase = wp * 0.068 + warpW * 1.45 + vec2(tW * 0.11, tW * 0.06);
          float h0 = wFbm3(pBase);
          float hX = wFbm3(pBase + vec2(0.085, 0.0));
          float hZ = wFbm3(pBase + vec2(0.0, 0.085));
          vec2 gradM = vec2(h0 - hX, h0 - hZ) * (1.85 * macroFade);
          vec2 pMicro = wp * 0.29 - warpW * 0.85 + vec2(-tW * 0.19, tW * 0.15);
          float wMicro0 = wNoise2(pMicro);
          float wMicroX = wNoise2(pMicro + vec2(0.18, 0.0));
          float wMicroZ = wNoise2(pMicro + vec2(0.0, 0.18));
          vec2 gradS = vec2(wMicro0 - wMicroX, wMicro0 - wMicroZ) * (0.95 * microFade);
          normal = normalize(normal + vec3(gradM.x + gradS.x, 0.0, gradM.y + gradS.y));
        }`
      ).replace(
        '#include <tonemapping_fragment>',
        `if (uWaterEnabled > 0.5) {
          vec3 viewDirW = normalize(cameraPosition - vWaterWorldPos);
          float camDistF = length(cameraPosition - vWaterWorldPos);
          float macroFadeF = 1.0 - smoothstep(480.0, 2600.0, camDistF);
          vec2 wpF = vWaterWorldPos.xz;
          float tF = uWaterTime;
          float dayW = clamp(uWaterDayFactor, 0.0, 1.0);

          vec2 warpF = vec2(
            wFbm3(wpF * 0.024 + vec2(tF * 0.07, -tF * 0.05)),
            wFbm3(wpF * 0.024 + vec2(-tF * 0.06, tF * 0.08) + vec2(4.7, 9.2))
          );
          float swell = wFbm3(wpF * 0.048 + warpF * 1.35 + vec2(tF * 0.08, 0.0));
          float fineR = wFbm3(wpF * 0.21 - warpF * 0.75 + vec2(-tF * 0.15, tF * 0.11));
          float dxW = (swell - wFbm3(wpF * 0.048 + warpF * 1.35 + vec2(0.10, 0.0))) * 2.2;
          float dzW = (swell - wFbm3(wpF * 0.048 + warpF * 1.35 + vec2(0.0, 0.10))) * 2.2;
          float ampW = mix(0.32, 0.52, dayW) * max(macroFadeF, 0.25);
          vec3 waveN = normalize(vec3(dxW * ampW, 1.0, dzW * ampW));

          float ndv = clamp(dot(waveN, viewDirW), 0.0, 1.0);
          float fresnel = pow(1.0 - ndv, 3.0);

          float channelMask = smoothstep(140.0, 920.0, abs(wpF.x - 1060.0));
          vec3 deepRiverDay = vec3(0.014, 0.054, 0.078);
          vec3 siltDay = vec3(0.044, 0.082, 0.074);
          vec3 riverDayCol = mix(deepRiverDay, siltDay, channelMask * 0.42) * mix(0.84, 1.18, swell);

          vec3 deepRiverNight = vec3(0.003, 0.010, 0.024);
          vec3 nightMidWater = vec3(0.007, 0.020, 0.042);
          vec3 riverNightCol = mix(deepRiverNight, nightMidWater, swell * 0.75);
          vec3 baseRiver = mix(riverNightCol, riverDayCol, dayW);

          vec3 nightSkyRefl = mix(vec3(0.010, 0.026, 0.058), uWaterSkyColor * 0.34, 0.42);
          vec3 daySkyRefl = mix(uWaterSkyColor * 0.54, uWaterSkyColor * 0.84, fresnel);
          vec3 skyRefl = mix(nightSkyRefl, daySkyRefl, dayW);
          vec3 targetWater = mix(baseRiver, skyRefl, fresnel * mix(0.64, 0.84, dayW));
          gl_FragColor.rgb = mix(gl_FragColor.rgb, targetWater, mix(0.84, 0.68, dayW));

          vec3 sunDirN = normalize(uWaterSunDir);
          vec3 halfV = normalize(sunDirN + viewDirW);
          float ndh = max(dot(waveN, halfV), 0.0);
          float sunCore = pow(ndh, 190.0);
          float sunHalo = pow(ndh, 28.0);
          float sunVis = dayW * (1.0 - uWaterNightFactor * 0.85);
          gl_FragColor.rgb += vec3(1.0, 0.94, 0.80) * (sunCore * 0.90 + sunHalo * 0.14) * sunVis;

          if (uWaterNightFactor > 0.08) {
            float nightStr = smoothstep(0.08, 0.45, uWaterNightFactor);
            float sparkleOrg = pow(clamp(fineR * 0.68 + swell * 0.38, 0.0, 1.0), 2.8);
            float softOrganic = mix(0.24, 0.26 + sparkleOrg * 0.95, max(macroFadeF, 0.22));

            float q1Shore = exp(-abs(wpF.x - 920.0) * 0.0020) * smoothstep(2300.0, 850.0, abs(wpF.y - 450.0));
            float ttShore = exp(-abs(wpF.x - 1380.0) * 0.0018) * smoothstep(2300.0, 850.0, abs(wpF.y - 350.0));
            float bridgeGlow = exp(-abs(wpF.y) * 0.0075) * 0.85
              + exp(-abs(wpF.y + 700.0) * 0.0068) * 0.72
              + exp(-abs(wpF.y + 2132.0) * 0.0058) * 0.65
              + exp(-abs(wpF.y - 3845.0) * 0.0052) * 0.75;
            float shoreMask = clamp(q1Shore * 0.98 + ttShore * 0.68 + bridgeGlow * 0.88, 0.0, 1.45);

            float hueMix = clamp(wFbm3(wpF * 0.015 + vec2(1.9, 6.4)), 0.0, 1.0);
            vec3 warmCity = mix(vec3(1.0, 0.70, 0.32), vec3(0.95, 0.36, 0.45), smoothstep(0.65, 0.92, hueMix));
            vec3 coolCity = vec3(0.32, 0.72, 1.0);
            vec3 cityTint = mix(coolCity, warmCity, smoothstep(0.25, 0.75, swell));
            gl_FragColor.rgb += cityTint * (nightStr * shoreMask * softOrganic * (0.048 + 0.088 * fresnel));

            vec3 moonDir = normalize(vec3(-0.35, 0.42, -0.55));
            vec3 moonHalf = normalize(moonDir + viewDirW);
            float moonSpec = pow(max(dot(waveN, moonHalf), 0.0), 84.0) * 0.16
              + pow(max(dot(waveN, moonHalf), 0.0), 18.0) * 0.025;
            gl_FragColor.rgb += vec3(0.45, 0.66, 0.98) * (nightStr * moonSpec * (0.55 + 0.45 * softOrganic));
          }
        }
        #include <tonemapping_fragment>`
      );
    };
    sharedWaterMat.customProgramCacheKey = () => 'hcmc-saigon-water-v6';
    sharedWaterMat.userData = { isStudioShared: true };

    // Shared Materials for 3D Traffic Detail Tiles (TF_<TILE_ID>.glb)
    const trafficNightUniform = { value: 0.25 };
    const trafficTimeUniform = { value: 0.0 };

    // Shared Tropical Saigon Asphalt Road Material (Real Asphalt PBR + Night Streetlight Wash + Anti-Z-Fighting polygonOffset)
    const roadAlbedoTex = loadRepeatTex('./assets/pbr/road_asphalt_albedo.jpg?v=7', true);
    const roadNormalTex = loadRepeatTex('./assets/pbr/road_asphalt_normal.jpg?v=7', false);
    const roadRoughTex  = loadRepeatTex('./assets/pbr/road_asphalt_rough.jpg?v=7', false);
    const sharedRoadMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_SAIGON_ASPHALT_ROAD',
      color: new THREE.Color(0xc8cdd4),
      map: roadAlbedoTex,
      normalMap: roadNormalTex,
      normalScale: new THREE.Vector2(0.45, 0.45),
      roughnessMap: roadRoughTex,
      roughness: 0.88,
      metalness: 0.04,
      envMapIntensity: 0.34,
      emissive: new THREE.Color(0xffb86c),
      emissiveIntensity: 0.004,
      polygonOffset: true,
      polygonOffsetFactor: -3,
      polygonOffsetUnits: -3,
    });
    sharedRoadMat.onBeforeCompile = function (shader) {
      shader.uniforms.uRoadNightFactor = trafficNightUniform;
      shader.vertexShader = 'varying vec3 vRoadWorldPos;\n' + shader.vertexShader.replace(
        '#include <worldpos_vertex>',
        '#include <worldpos_vertex>\n  vRoadWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;'
      );
      shader.fragmentShader = 'varying vec3 vRoadWorldPos;\nuniform float uRoadNightFactor;\n' + shader.fragmentShader.replace(
        '#include <emissivemap_fragment>',
        `#include <emissivemap_fragment>
        if (uRoadNightFactor > 0.1) {
          float lampBand = 0.5 + 0.5 * sin(vRoadWorldPos.x * 0.11 + vRoadWorldPos.z * 0.09) * cos(vRoadWorldPos.z * 0.13);
          float lampPool = pow(smoothstep(0.35, 0.98, lampBand), 3.0) * 0.042;
          totalEmissiveRadiance += vec3(1.0, 0.72, 0.38) * (uRoadNightFactor * lampPool);
        }`
      );
    };
    sharedRoadMat.customProgramCacheKey = () => 'hcmc-road-night-v4';
    sharedRoadMat.userData = { isStudioShared: true, isRoad: true };

    const sharedTrafficMarkingMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_TRAFFIC_MARKINGS_MAT',
      color: new THREE.Color(0xffffff),
      vertexColors: true,
      roughness: 0.56,
      metalness: 0.06,
      envMapIntensity: 0.45,
      emissive: new THREE.Color(0xfff0c8),
      emissiveIntensity: 0.03,
      polygonOffset: true,
      polygonOffsetFactor: -5,
      polygonOffsetUnits: -5,
    });
    sharedTrafficMarkingMat.userData = { isStudioShared: true };

    const sharedTrafficInfraMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_TRAFFIC_INFRA_MAT',
      color: new THREE.Color(0xdbe2ea),
      vertexColors: true,
      roughness: 0.78,
      metalness: 0.14,
      envMapIntensity: 0.45,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    sharedTrafficInfraMat.userData = { isStudioShared: true };

    const sharedTrafficSignMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_TRAFFIC_SIGN_MAT',
      color: new THREE.Color(0xffffff),
      vertexColors: true,
      roughness: 0.44,
      metalness: 0.25,
      envMapIntensity: 0.75,
    });
    sharedTrafficSignMat.onBeforeCompile = function (shader) {
      shader.uniforms.uTrafficNight = trafficNightUniform;
      shader.vertexShader = 'varying vec2 vTrfUv;\n' + shader.vertexShader.replace(
        '#include <uv_vertex>',
        '#include <uv_vertex>\n  vTrfUv = uv;'
      );
      shader.fragmentShader = 'varying vec2 vTrfUv;\nuniform float uTrafficNight;\n' + shader.fragmentShader.replace(
        '#include <emissivemap_fragment>',
        `#include <emissivemap_fragment>
        if (vTrfUv.x > 0.72) {
          float sBoost = (vTrfUv.x > 0.92) ? (0.45 + 1.35 * uTrafficNight) : (0.12 + 0.55 * uTrafficNight);
          totalEmissiveRadiance += diffuseColor.rgb * sBoost;
        }`
      );
    };
    sharedTrafficSignMat.customProgramCacheKey = () => 'hcmc-traffic-sign-v1';
    sharedTrafficSignMat.userData = { isStudioShared: true };

    // 3. Load Real Saigon Tropical 3D Tree Prototypes (4 authentic species, 3-Tier LOD0 / LOD1 / LOD2!)
    const treePrototypes = {
      ready: false,
      geometries: [null, null, null, null],
      geometriesLOD0: [null, null, null, null],
      geometriesLOD1: [null, null, null, null],
      geometriesLOD2: [null, null, null, null],
      material: null,
      materialLOD2: new THREE.MeshLambertMaterial({
        name: 'STUDIO_TREE_LOD2_SHARED',
        vertexColors: true,
      }),
      speciesScaleBias: [0.46, 0.72, 0.85, 0.92],
      onReadyCallbacks: [],
    };
    treePrototypes.materialLOD2.userData = { isStudioShared: true };

    const windUniforms = {
      uWindTime: { value: 0.0 },
      uWindEnabled: { value: 1.0 },
    };

    function sanitizeTreeAtlasTexture(tex) {
      if (!tex || !tex.image || (tex.userData && tex.userData._greenSanitized)) return;
      const img = tex.image;
      const w = img.width || img.naturalWidth || 0;
      const h = img.height || img.naturalHeight || 0;
      if (w <= 0 || h <= 0) return;
      try {
        const c = document.createElement('canvas');
        c.width = w;
        c.height = h;
        const cctx = c.getContext('2d');
        cctx.drawImage(img, 0, 0, w, h);
        const idata = cctx.getImageData(0, 0, w, h);
        const d = idata.data;
        let replaced = 0;
        for (let i = 0; i < d.length; i += 4) {
          const r = d[i], g = d[i + 1], b = d[i + 2];
          // Chuyển toàn bộ pixel hoa cam/đỏ/vàng rực trên atlas sang xanh lá nhiệt đới hài hòa
          if (r > g * 1.12 && r > b * 1.25 && r > 90) {
            d[i] = Math.max(22, Math.min(130, Math.round(g * 0.62 + 12)));
            d[i + 1] = Math.max(46, Math.min(170, Math.round(g * 0.92 + r * 0.24)));
            d[i + 2] = Math.max(20, Math.min(115, Math.round(b * 0.72 + 22)));
            replaced++;
          } else if (g > 155 && r > 130 && b < 95) {
            d[i] = Math.round(r * 0.76);
            d[i + 1] = Math.round(g * 0.88);
            d[i + 2] = Math.round(b * 0.85 + 10);
          }
        }
        if (replaced > 0) {
          cctx.putImageData(idata, 0, 0);
          tex.image = c;
          tex.needsUpdate = true;
        }
        tex.userData = tex.userData || {};
        tex.userData._greenSanitized = true;
      } catch (_) {}
    }

    if (gltfLoader) {
      gltfLoader.load(
        './assets/archetypes/saigon_trees_lod_prototypes.glb',
        gltf => {
          const found0 = [null, null, null, null];
          const found1 = [null, null, null, null];
          let sharedMat = null;
          gltf.scene.traverse(obj => {
            if (!obj.isMesh || !obj.geometry) return;
            const nm = (obj.name || (obj.parent && obj.parent.name) || '').toUpperCase();
            const isLod0 = nm.includes('LOD0');
            const isLod1 = nm.includes('LOD1');
            if (!isLod0 && !isLod1) return;
            let sp = -1;
            if (nm.includes('SPECIES_0') || nm.includes('SAO_DEN')) sp = 0;
            else if (nm.includes('SPECIES_1') || nm.includes('ME_TAY')) sp = 1;
            else if (nm.includes('SPECIES_2') || nm.includes('CO_DAU')) sp = 2;
            else if (nm.includes('SPECIES_3') || nm.includes('BAN_DUOC')) sp = 3;
            if (sp >= 0) {
              const geo = obj.geometry.clone();
              geo.computeBoundingBox();
              if (isLod0) found0[sp] = geo;
              else if (isLod1) found1[sp] = geo;
              if (!sharedMat && obj.material) {
                sharedMat = Array.isArray(obj.material) ? obj.material[0].clone() : obj.material.clone();
                if (sharedMat.map) sanitizeTreeAtlasTexture(sharedMat.map);
                sharedMat.metalness = 0.04;
                sharedMat.roughness = 0.86;
                sharedMat.envMapIntensity = 0.55;
                sharedMat.onBeforeCompile = function (shader) {
                  shader.uniforms.uWindTime = windUniforms.uWindTime;
                  shader.uniforms.uWindEnabled = windUniforms.uWindEnabled;
                  shader.vertexShader = 'uniform float uWindTime;\nuniform float uWindEnabled;\n' + shader.vertexShader.replace(
                    '#include <begin_vertex>',
                    `#include <begin_vertex>
                    #ifdef USE_INSTANCING
                      float crownWeight = smoothstep(1.2, 4.6, transformed.y);
                      float wx = instanceMatrix[3].x;
                      float wz = instanceMatrix[3].z;
                      float gust = sin(uWindTime * 1.65 + wx * 0.14 + wz * 0.11) * 0.65 + cos(uWindTime * 2.55 - wx * 0.23 + wz * 0.19) * 0.35;
                      transformed.x += gust * 0.22 * crownWeight * uWindEnabled;
                      transformed.z += sin(uWindTime * 1.35 + wz * 0.16) * 0.14 * crownWeight * uWindEnabled;
                    #endif`
                  );
                };
                sharedMat.customProgramCacheKey = () => 'hcmc-tree-wind-v1';
                sharedMat.userData = { isStudioShared: true };
              }
            }
          });
          if (found0.every(Boolean) && sharedMat) {
            treePrototypes.geometriesLOD0 = found0;
            treePrototypes.geometriesLOD1 = found1.every(Boolean) ? found1 : found0;
            treePrototypes.geometriesLOD2 = treePrototypes.geometriesLOD1.map((g, sp) => buildTreeLod2Geometry(g, sp));
            treePrototypes.geometries = found0;
            treePrototypes.material = sharedMat;
            treePrototypes.ready = true;
            const cbs = treePrototypes.onReadyCallbacks.splice(0);
            cbs.forEach(fn => { try { fn(treePrototypes); } catch (_) {} });
          }
        },
        undefined,
        () => {}
      );
    }

    // 4. Reversible Non-Destructive Index Filtering (Fast Linear Scan + Zero Parent Tile Reload!)
    const _v0 = new THREE.Vector3();
    const _v1 = new THREE.Vector3();
    const _v2 = new THREE.Vector3();

    function ensureOrigCentroids(mesh) {
      const geo = mesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return null;
      if (mesh.userData.triCenters) return mesh.userData.triCenters;

      const posAttr = geo.attributes.position;
      const origIdx = mesh.userData.origIndex || geo.index;
      if (origIdx && !mesh.userData.origIndex) {
        mesh.userData.origIndex = origIdx;
      }
      mesh.updateWorldMatrix(true, false);
      const mat4 = mesh.matrixWorld;
      const e = mat4.elements;
      const isIdentity =
        e[0] === 1 && e[5] === 1 && e[10] === 1 &&
        e[12] === 0 && e[13] === 0 && e[14] === 0;

      const triCount = Math.floor(origIdx ? (origIdx.count / 3) : (posAttr.count / 3));
      const centers = new Float32Array(triCount * 2);
      for (let t = 0; t < triCount; t++) {
        const i0 = origIdx ? origIdx.getX(t * 3) : t * 3;
        const i1 = origIdx ? origIdx.getX(t * 3 + 1) : t * 3 + 1;
        const i2 = origIdx ? origIdx.getX(t * 3 + 2) : t * 3 + 2;
        _v0.fromBufferAttribute(posAttr, i0);
        _v1.fromBufferAttribute(posAttr, i1);
        _v2.fromBufferAttribute(posAttr, i2);
        if (!isIdentity) {
          _v0.applyMatrix4(mat4);
          _v1.applyMatrix4(mat4);
          _v2.applyMatrix4(mat4);
        }
        centers[t * 2] = (_v0.x + _v1.x + _v2.x) * 0.33333333;
        centers[t * 2 + 1] = (_v0.z + _v1.z + _v2.z) * 0.33333333;
      }
      mesh.userData.triCenters = centers;
      return centers;
    }

    function syncMeshBoxFilter(mesh, excludeBoxes, excludeCutouts) {
      const geo = mesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return true;
      const hasBoxes = Boolean(excludeBoxes && excludeBoxes.length > 0);
      const hasCutouts = Boolean(excludeCutouts && excludeCutouts.length > 0);
      const isRoofDetailHidden = Boolean(mesh.userData.isRoofDetail && !graphicsOptions.roofDetails);

      if (!hasBoxes && !hasCutouts) {
        if (mesh.userData.origIndex) {
          geo.setIndex(mesh.userData.origIndex);
        } else if (mesh.userData.wasNonIndexed && geo.index) {
          geo.setIndex(null);
        }
        geo.setDrawRange(0, Infinity);
        mesh.visible = !isRoofDetailHidden;
        return true;
      }

      const centers = ensureOrigCentroids(mesh);
      if (!centers) return true;
      const origIdx = mesh.userData.origIndex || (mesh.userData.wasNonIndexed ? null : geo.index);
      if (origIdx && !mesh.userData.origIndex) mesh.userData.origIndex = origIdx;

      const posCount = geo.attributes.position.count;
      const triCount = centers.length >> 1;

      let filterAttr = mesh.userData.filterIndexAttr;
      if (!filterAttr || filterAttr.array.length < triCount * 3) {
        const arr = posCount > 65535 ? new Uint32Array(triCount * 3) : new Uint16Array(triCount * 3);
        filterAttr = new THREE.BufferAttribute(arr, 1);
        mesh.userData.filterIndexAttr = filterAttr;
      }

      const outArr = filterAttr.array;
      const origArr = origIdx ? origIdx.array : null;
      let writePos = 0;
      let removed = 0;

      for (let t = 0; t < triCount; t++) {
        const cx = centers[t * 2];
        const cz = centers[t * 2 + 1];
        if ((hasBoxes && pointInAnyBox(cx, cz, excludeBoxes)) || (hasCutouts && pointInAnyCutout(cx, cz, excludeCutouts))) {
          removed++;
          continue;
        }
        const t3 = t * 3;
        if (origArr) {
          outArr[writePos] = origArr[t3];
          outArr[writePos + 1] = origArr[t3 + 1];
          outArr[writePos + 2] = origArr[t3 + 2];
        } else {
          outArr[writePos] = t3;
          outArr[writePos + 1] = t3 + 1;
          outArr[writePos + 2] = t3 + 2;
        }
        writePos += 3;
      }

      if (removed === 0) {
        if (origIdx) geo.setIndex(origIdx);
        else if (mesh.userData.wasNonIndexed && geo.index) geo.setIndex(null);
        geo.setDrawRange(0, Infinity);
        mesh.visible = !isRoofDetailHidden;
        return true;
      }
      if (writePos === 0) {
        mesh.visible = false;
        return false;
      }
      geo.setIndex(filterAttr);
      filterAttr.needsUpdate = true;
      geo.setDrawRange(0, writePos);
      mesh.visible = !isRoofDetailHidden;
      return true;
    }

    // Legacy compatibility wrapper used by microblock cutout filtering
    function filterMeshTrianglesInPlace(mesh, excludeBoxes, excludeCutouts) {
      return syncMeshBoxFilter(mesh, excludeBoxes, excludeCutouts);
    }

    // 4B. Whole-Building Microblock Group Cutout + Stray Triangle Cleaner (Zero Half-Cut Buildings / Piercing Roofs)
    function filterMicroblockBuildingGroup(bldgMeshes, nearbyCutouts) {
      if (!bldgMeshes || !bldgMeshes.length) return [];
      const hasCutouts = Boolean(nearbyCutouts && nearbyCutouts.length > 0);
      const meshEntries = [];
      let totalTris = 0;

      for (let m = 0; m < bldgMeshes.length; m++) {
        const mesh = bldgMeshes[m];
        const geo = mesh && mesh.geometry;
        if (!geo || !geo.attributes || !geo.attributes.position) continue;
        const posAttr = geo.attributes.position;
        const vCount = posAttr.count;
        const origIdx = geo.index;
        const triCount = Math.floor(origIdx ? (origIdx.count / 3) : (vCount / 3));
        if (triCount <= 0) continue;

        mesh.updateWorldMatrix(true, false);
        const mat4 = mesh.matrixWorld;
        const me = mat4.elements;
        const isId =
          me[0] === 1 && me[5] === 1 && me[10] === 1 &&
          me[12] === 0 && me[13] === 0 && me[14] === 0;

        const wVerts = new Float32Array(vCount * 3);
        if (isId && posAttr.array instanceof Float32Array && !posAttr.isInterleavedBufferAttribute) {
          wVerts.set(posAttr.array.subarray(0, vCount * 3));
        } else {
          for (let i = 0; i < vCount; i++) {
            _tmpV.fromBufferAttribute(posAttr, i);
            if (!isId) _tmpV.applyMatrix4(mat4);
            const i3 = i * 3;
            wVerts[i3] = _tmpV.x;
            wVerts[i3 + 1] = _tmpV.y;
            wVerts[i3 + 2] = _tmpV.z;
          }
        }

        const mn = (mesh.name || '').toUpperCase();
        meshEntries.push({
          mesh,
          geo,
          origIdx,
          origArr: origIdx ? origIdx.array : null,
          vCount,
          triCount,
          triOffset: totalTris,
          wVerts,
          isRoof: mn.includes('ROOF') || mn.includes('SUPERSTRUCTURE'),
        });
        totalTris += triCount;
      }

      if (totalTris === 0) return [];

      // Fast 2D Spatial Hash Union-Find (0.5m resolution) across walls + roofs of the entire microblock
      const parent = new Int32Array(totalTris);
      for (let i = 0; i < totalTris; i++) parent[i] = i;
      function findRoot(x) {
        while (parent[x] !== x) {
          parent[x] = parent[parent[x]];
          x = parent[x];
        }
        return x;
      }

      const vMap = new Map();
      for (let m = 0; m < meshEntries.length; m++) {
        const me = meshEntries[m];
        const wv = me.wVerts;
        const oa = me.origArr;
        const base = me.triOffset;
        for (let t = 0; t < me.triCount; t++) {
          const t3 = t * 3;
          const i0 = (oa ? oa[t3] : t3) * 3;
          const i1 = (oa ? oa[t3 + 1] : t3 + 1) * 3;
          const i2 = (oa ? oa[t3 + 2] : t3 + 2) * 3;
          let r = findRoot(base + t);

          const pts = [i0, i1, i2];
          for (let p = 0; p < 3; p++) {
            const vi = pts[p];
            let qx = Math.round((wv[vi] + 20000.0) * 2.0);
            let qz = Math.round((wv[vi + 2] + 20000.0) * 2.0);
            if (qx < 0) qx = 0; else if (qx > 131071) qx = 131071;
            if (qz < 0) qz = 0; else if (qz > 131071) qz = 131071;
            const key = qx * 131072 + qz;
            const prev = vMap.get(key);
            if (prev === undefined) {
              vMap.set(key, r);
            } else {
              const pr = findRoot(prev);
              if (pr !== r) {
                parent[pr] = r;
                r = findRoot(r);
              }
            }
          }
        }
      }
      vMap.clear();

      const cInit = new Uint8Array(totalTris);
      const cMinX = new Float32Array(totalTris);
      const cMaxX = new Float32Array(totalTris);
      const cMinZ = new Float32Array(totalTris);
      const cMaxZ = new Float32Array(totalTris);
      const cTotalTris = new Int32Array(totalTris);
      const cTouchTris = new Int32Array(totalTris);
      const cHasCoreVert = new Uint8Array(totalTris);
      const triDrop = new Uint8Array(totalTris);

      for (let m = 0; m < meshEntries.length; m++) {
        const me = meshEntries[m];
        const wv = me.wVerts;
        const oa = me.origArr;
        const base = me.triOffset;
        for (let t = 0; t < me.triCount; t++) {
          const gIdx = base + t;
          const r = findRoot(gIdx);
          const t3 = t * 3;
          const i0 = (oa ? oa[t3] : t3) * 3;
          const i1 = (oa ? oa[t3 + 1] : t3 + 1) * 3;
          const i2 = (oa ? oa[t3 + 2] : t3 + 2) * 3;

          const x0 = wv[i0], y0 = wv[i0 + 1], z0 = wv[i0 + 2];
          const x1 = wv[i1], y1 = wv[i1 + 1], z1 = wv[i1 + 2];
          const x2 = wv[i2], y2 = wv[i2 + 1], z2 = wv[i2 + 2];

          const minX = Math.min(x0, x1, x2);
          const maxX = Math.max(x0, x1, x2);
          const minZ = Math.min(z0, z1, z2);
          const maxZ = Math.max(z0, z1, z2);

          if (!cInit[r]) {
            cInit[r] = 1;
            cMinX[r] = minX; cMaxX[r] = maxX;
            cMinZ[r] = minZ; cMaxZ[r] = maxZ;
          } else {
            if (minX < cMinX[r]) cMinX[r] = minX;
            if (maxX > cMaxX[r]) cMaxX[r] = maxX;
            if (minZ < cMinZ[r]) cMinZ[r] = minZ;
            if (maxZ > cMaxZ[r]) cMaxZ[r] = maxZ;
          }
          cTotalTris[r]++;

          let anyVertCutout = false;
          if (hasCutouts) {
            const cx = (x0 + x1 + x2) / 3.0;
            const cz = (z0 + z1 + z2) / 3.0;
            let touched = false;
            for (let k = 0; k < nearbyCutouts.length; k++) {
              const co = nearbyCutouts[k];
              if (
                pointInCutout(x0, z0, co, 0.86) ||
                pointInCutout(x1, z1, co, 0.86) ||
                pointInCutout(x2, z2, co, 0.86)
              ) {
                cHasCoreVert[r] = 1;
              }
              if (
                pointInCutout(x0, z0, co, 1.0) ||
                pointInCutout(x1, z1, co, 1.0) ||
                pointInCutout(x2, z2, co, 1.0)
              ) {
                anyVertCutout = true;
                touched = true;
              } else if (pointInCutout(cx, cz, co, 1.0)) {
                touched = true;
              }
            }
            if (touched) cTouchTris[r]++;
          }

          if (me.isRoof) {
            const e0x = x1 - x0, e0y = y1 - y0, e0z = z1 - z0;
            const e1x = x2 - x1, e1y = y2 - y1, e1z = z2 - z1;
            const e2x = x0 - x2, e2y = y0 - y2, e2z = z0 - z2;
            const d01 = e0x * e0x + e0y * e0y + e0z * e0z;
            const d12 = e1x * e1x + e1y * e1y + e1z * e1z;
            const d20 = e2x * e2x + e2y * e2y + e2z * e2z;
            const emax = Math.sqrt(Math.max(d01, d12, d20));
            const emin = Math.sqrt(Math.max(1e-6, Math.min(d01, d12, d20)));
            const ux = x2 - x0, uy = y2 - y0, uz = z2 - z0;
            const cxN = e0y * uz - e0z * uy;
            const cyN = e0z * ux - e0x * uz;
            const czN = e0x * uy - e0y * ux;
            const area2 = Math.hypot(cxN, cyN, czN) || 1e-6;
            const absNy = Math.abs(cyN) / area2;
            if ((absNy > 0.75 && emax > 78.0 && (emax / Math.max(0.1, emin)) > 9.5) || (emax > 65.0 && anyVertCutout)) {
              triDrop[gIdx] = 1;
            }
          } else {
            // Runtime spike filter: strip acute tilted sliver spikes at 500m microblock seams (e.g. Q4 z=1500)
            const cx = (x0 + x1 + x2) / 3.0;
            const cz = (z0 + z1 + z2) / 3.0;
            const distSeamX = Math.abs(cx - Math.round(cx / 500.0) * 500.0);
            const distSeamZ = Math.abs(cz - Math.round(cz / 500.0) * 500.0);
            if (distSeamX < 18.0 || distSeamZ < 18.0) {
              const e0x = x1 - x0, e0y = y1 - y0, e0z = z1 - z0;
              const e1x = x2 - x1, e1y = y2 - y1, e1z = z2 - z1;
              const e2x = x0 - x2, e2y = y0 - y2, e2z = z0 - z2;
              const d01 = e0x * e0x + e0y * e0y + e0z * e0z;
              const d12 = e1x * e1x + e1y * e1y + e1z * e1z;
              const d20 = e2x * e2x + e2y * e2y + e2z * e2z;
              const emax = Math.sqrt(Math.max(d01, d12, d20));
              const emin = Math.sqrt(Math.max(1e-6, Math.min(d01, d12, d20)));
              const ySpan = Math.max(y0, y1, y2) - Math.min(y0, y1, y2);
              if (emax > 7.5 && ySpan > 5.5) {
                const ux = x2 - x0, uy = y2 - y0, uz = z2 - z0;
                const cxN = e0y * uz - e0z * uy;
                const cyN = e0z * ux - e0x * uz;
                const czN = e0x * uy - e0y * ux;
                const area2 = Math.hypot(cxN, cyN, czN) || 1e-6;
                const absNy = Math.abs(cyN) / area2;
                const hMin = area2 / emax;
                if (absNy > 0.06 && absNy < 0.75 && ((hMin / emax) < 0.26 || (emin / emax) < 0.34)) {
                  triDrop[gIdx] = 1;
                }
              }
            }
          }
        }
      }

      const compRemove = new Uint8Array(totalTris);
      if (hasCutouts) {
        for (let r = 0; r < totalTris; r++) {
          if (!cInit[r]) continue;
          const cx = 0.5 * (cMinX[r] + cMaxX[r]);
          const cz = 0.5 * (cMinZ[r] + cMaxZ[r]);
          if (pointInAnyCutout(cx, cz, nearbyCutouts) || cHasCoreVert[r] || (cTouchTris[r] / Math.max(1, cTotalTris[r])) >= 0.15) {
            compRemove[r] = 1;
          }
        }
      }

      const keptMeshes = [];
      for (let m = 0; m < meshEntries.length; m++) {
        const me = meshEntries[m];
        const oa = me.origArr;
        const base = me.triOffset;
        let removed = 0;
        for (let t = 0; t < me.triCount; t++) {
          const gIdx = base + t;
          if (triDrop[gIdx] || compRemove[findRoot(gIdx)]) removed++;
        }
        if (removed === 0) {
          keptMeshes.push(me.mesh);
          continue;
        }
        const keepCount = me.triCount - removed;
        if (keepCount <= 0) {
          me.geo.dispose();
          if (me.mesh.material) {
            const ms = Array.isArray(me.mesh.material) ? me.mesh.material : [me.mesh.material];
            ms.forEach(mt => mt && !(mt.userData && mt.userData.isStudioShared) && mt.dispose());
          }
          continue;
        }
        const arr = me.vCount > 65535 ? new Uint32Array(keepCount * 3) : new Uint16Array(keepCount * 3);
        let wp = 0;
        for (let t = 0; t < me.triCount; t++) {
          const gIdx = base + t;
          if (triDrop[gIdx] || compRemove[findRoot(gIdx)]) continue;
          const t3 = t * 3;
          if (oa) {
            arr[wp++] = oa[t3];
            arr[wp++] = oa[t3 + 1];
            arr[wp++] = oa[t3 + 2];
          } else {
            arr[wp++] = t3;
            arr[wp++] = t3 + 1;
            arr[wp++] = t3 + 2;
          }
        }
        me.geo.setIndex(new THREE.BufferAttribute(arr, 1));
        me.geo.setDrawRange(0, wp);
        me.geo.computeBoundingSphere();
        me.mesh.visible = true;
        keptMeshes.push(me.mesh);
      }
      return keptMeshes;
    }

    // 4C. Per-Tile River & Canal Water Mask Carving (Zero Terrain Z-Fighting / Canal Bisection)
    const tileWaterMasks = new Map();
    const WATER_GRID_N = 384;

    function registerTileWaterMask(tileId, waterMeshes, bounds) {
      if (!tileId || !waterMeshes || !waterMeshes.length) return;
      let xMin = Infinity, xMax = -Infinity, zMin = Infinity, zMax = -Infinity;
      if (bounds && typeof bounds.x_min === 'number' && typeof bounds.x_max === 'number') {
        xMin = bounds.x_min; xMax = bounds.x_max;
        zMin = bounds.z_min; zMax = bounds.z_max;
      }
      let ySum = 0;
      let yCnt = 0;
      const worldTris = [];

      for (let m = 0; m < waterMeshes.length; m++) {
        const mesh = waterMeshes[m];
        const geo = mesh && mesh.geometry;
        if (!geo || !geo.attributes || !geo.attributes.position) continue;
        const pos = geo.attributes.position;
        const idx = geo.index;
        const triCount = Math.floor(idx ? idx.count / 3 : pos.count / 3);
        if (triCount <= 0) continue;
        mesh.updateWorldMatrix(true, false);
        const mat4 = mesh.matrixWorld;
        const me = mat4.elements;
        const isId =
          me[0] === 1 && me[5] === 1 && me[10] === 1 &&
          me[12] === 0 && me[13] === 0 && me[14] === 0;

        const wv = new Float32Array(pos.count * 3);
        for (let i = 0; i < pos.count; i++) {
          _tmpV.fromBufferAttribute(pos, i);
          if (!isId) _tmpV.applyMatrix4(mat4);
          const i3 = i * 3;
          wv[i3] = _tmpV.x;
          wv[i3 + 1] = _tmpV.y;
          wv[i3 + 2] = _tmpV.z;
          if (!bounds) {
            if (_tmpV.x < xMin) xMin = _tmpV.x;
            if (_tmpV.x > xMax) xMax = _tmpV.x;
            if (_tmpV.z < zMin) zMin = _tmpV.z;
            if (_tmpV.z > zMax) zMax = _tmpV.z;
          }
          if (i % 4 === 0) {
            ySum += _tmpV.y;
            yCnt++;
          }
        }
        worldTris.push({ wv, oa: idx ? idx.array : null, triCount });
      }

      if (!worldTris.length || !(xMax > xMin) || !(zMax > zMin)) return;
      const waterY = yCnt > 0 ? Math.max(-1.5, Math.min(4.0, ySum / yCnt)) : 0.40;
      const N = WATER_GRID_N;
      const grid = new Uint8Array(N * N);
      const invW = (N - 1) / (xMax - xMin);
      const invH = (N - 1) / (zMax - zMin);

      for (let w = 0; w < worldTris.length; w++) {
        const wt = worldTris[w];
        const wv = wt.wv;
        const oa = wt.oa;
        for (let t = 0; t < wt.triCount; t++) {
          const t3 = t * 3;
          const i0 = (oa ? oa[t3] : t3) * 3;
          const i1 = (oa ? oa[t3 + 1] : t3 + 1) * 3;
          const i2 = (oa ? oa[t3 + 2] : t3 + 2) * 3;

          const ax = (wv[i0] - xMin) * invW, az = (wv[i0 + 2] - zMin) * invH;
          const bx = (wv[i1] - xMin) * invW, bz = (wv[i1 + 2] - zMin) * invH;
          const cx = (wv[i2] - xMin) * invW, cz = (wv[i2 + 2] - zMin) * invH;

          const ix0 = Math.max(0, Math.floor(Math.min(ax, bx, cx)));
          const ix1 = Math.min(N - 1, Math.ceil(Math.max(ax, bx, cx)));
          const iz0 = Math.max(0, Math.floor(Math.min(az, bz, cz)));
          const iz1 = Math.min(N - 1, Math.ceil(Math.max(az, bz, cz)));

          const area = (bx - ax) * (cz - az) - (bz - az) * (cx - ax);
          if (Math.abs(area) < 1e-6) continue;
          const sign = area > 0 ? 1 : -1;
          const margin0 = Math.hypot(bx - ax, bz - az) * 0.15;
          const margin1 = Math.hypot(cx - bx, cz - bz) * 0.15;
          const margin2 = Math.hypot(ax - cx, az - cz) * 0.15;

          for (let iz = iz0; iz <= iz1; iz++) {
            const pz = iz + 0.5;
            const row = iz * N;
            for (let ix = ix0; ix <= ix1; ix++) {
              const px = ix + 0.5;
              const e0 = ((bx - ax) * (pz - az) - (bz - az) * (px - ax)) * sign;
              const e1 = ((cx - bx) * (pz - bz) - (cz - bz) * (px - bx)) * sign;
              const e2 = ((ax - cx) * (pz - cz) - (az - cz) * (px - cx)) * sign;
              if (e0 >= -margin0 && e1 >= -margin1 && e2 >= -margin2) {
                grid[row + ix] = 2;
              }
            }
          }
        }
      }

      // Dilate 1 cell around core water for smooth canal bank transition
      for (let iz = 0; iz < N; iz++) {
        const row = iz * N;
        for (let ix = 0; ix < N; ix++) {
          if (grid[row + ix] !== 2) continue;
          if (ix > 0 && grid[row + ix - 1] === 0) grid[row + ix - 1] = 1;
          if (ix < N - 1 && grid[row + ix + 1] === 0) grid[row + ix + 1] = 1;
          if (iz > 0 && grid[(iz - 1) * N + ix] === 0) grid[(iz - 1) * N + ix] = 1;
          if (iz < N - 1 && grid[(iz + 1) * N + ix] === 0) grid[(iz + 1) * N + ix] = 1;
        }
      }

      tileWaterMasks.set(tileId, { grid, N, xMin, xMax, zMin, zMax, invW, invH, waterY });
    }

    function carveTerrainMeshForWater(terrainMesh, tileId) {
      if (!terrainMesh || !terrainMesh.isMesh || !tileId) return false;
      if (terrainMesh.userData && terrainMesh.userData._waterCarved) return false;
      const mask = tileWaterMasks.get(tileId);
      if (!mask) return false;
      const geo = terrainMesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return false;

      terrainMesh.updateWorldMatrix(true, false);
      const mat4 = terrainMesh.matrixWorld;
      const me = mat4.elements;
      const isId =
        me[0] === 1 && me[5] === 1 && me[10] === 1 &&
        me[12] === 0 && me[13] === 0 && me[14] === 0;
      const pos = geo.attributes.position;
      const N = mask.N;
      const grid = mask.grid;
      const wY = mask.waterY;
      let modified = 0;

      for (let i = 0; i < pos.count; i++) {
        _tmpV.fromBufferAttribute(pos, i);
        if (!isId) _tmpV.applyMatrix4(mat4);
        const wx = _tmpV.x;
        const wy = _tmpV.y;
        const wz = _tmpV.z;
        if (wx < mask.xMin || wx > mask.xMax || wz < mask.zMin || wz > mask.zMax) continue;

        // Vá liền mạch bờ sông Thủ Thiêm qua biên z=1000 (bao gồm cả cạnh vát đất liền bờ Đông z=955..1095)
        if (wx >= 1095.0 && wx <= 1385.0 && wz >= 955.0 && wz <= 1098.0) {
          const shoreX = 1136.0 - (wz - 1000.0) * 0.46;
          if (wx >= shoreX) {
            if (wy < 1.46) {
              pos.setY(i, pos.getY(i) + (1.46 - wy));
              modified++;
            }
            continue;
          }
        }

        // Preserve raised bank vertices near tile seams so adjacent coarse/fine grids never form 90-deg notches
        const nearSeam =
          (wx - mask.xMin) < 18.0 || (mask.xMax - wx) < 18.0 ||
          (wz - mask.zMin) < 18.0 || (mask.zMax - wz) < 18.0;
        if (nearSeam && wy >= wY + 0.35) continue;

        const ix = Math.max(0, Math.min(N - 1, Math.round((wx - mask.xMin) * mask.invW)));
        const iz = Math.max(0, Math.min(N - 1, Math.round((wz - mask.zMin) * mask.invH)));
        const cell = grid[iz * N + ix];
        if (cell === 2 && wy < wY + 0.95) {
          const targetWy = Math.min(wy, wY - 0.65);
          if (targetWy < wy - 0.01) {
            pos.setY(i, pos.getY(i) - (wy - targetWy));
            modified++;
          }
        } else if (cell === 1 && wy < wY + 0.45) {
          const targetWy = Math.min(wy, wY - 0.25);
          if (targetWy < wy - 0.01) {
            pos.setY(i, pos.getY(i) - (wy - targetWy));
            modified++;
          }
        }
      }

      if (!terrainMesh.userData) terrainMesh.userData = {};
      terrainMesh.userData._waterCarved = true;
      if (modified > 0) {
        pos.needsUpdate = true;
        geo.computeVertexNormals();
        geo.computeBoundingSphere();
        return true;
      }
      return false;
    }

    function carveRoadMeshOverWater(roadMesh, tileId) {
      if (!roadMesh || !roadMesh.isMesh || !tileId) return false;
      if (roadMesh.userData && roadMesh.userData._roadWaterCarved) return false;
      const mask = tileWaterMasks.get(tileId);
      if (!mask) return false;
      const geo = roadMesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return false;

      roadMesh.updateWorldMatrix(true, false);
      const mat4 = roadMesh.matrixWorld;
      const me = mat4.elements;
      const isId =
        me[0] === 1 && me[5] === 1 && me[10] === 1 &&
        me[12] === 0 && me[13] === 0 && me[14] === 0;
      const pos = geo.attributes.position;
      const idx = geo.index;
      const rawTriCount = Math.floor(
        idx ? (geo.drawRange && geo.drawRange.count > 0 && geo.drawRange.count < idx.count ? geo.drawRange.count : idx.count) / 3 : pos.count / 3
      );
      if (rawTriCount <= 0) return false;

      const N = mask.N;
      const grid = mask.grid;
      const wY = mask.waterY;
      const xMin = mask.xMin, zMin = mask.zMin;
      const invW = mask.invW, invH = mask.invH;
      const kept = [];
      let removed = 0;

      const isCoreWater = (wx, wz) => {
        if (wx < xMin || wx > mask.xMax || wz < zMin || wz > mask.zMax) return false;
        const ix = Math.max(0, Math.min(N - 1, Math.round((wx - xMin) * invW)));
        const iz = Math.max(0, Math.min(N - 1, Math.round((wz - zMin) * invH)));
        return grid[iz * N + ix] === 2;
      };

      const oa = idx ? idx.array : null;
      for (let t = 0; t < rawTriCount; t++) {
        const t3 = t * 3;
        const i0 = oa ? oa[t3] : t3;
        const i1 = oa ? oa[t3 + 1] : t3 + 1;
        const i2 = oa ? oa[t3 + 2] : t3 + 2;

        _tmpV.fromBufferAttribute(pos, i0);
        if (!isId) _tmpV.applyMatrix4(mat4);
        const x0 = _tmpV.x, y0 = _tmpV.y, z0 = _tmpV.z;

        _tmpV.fromBufferAttribute(pos, i1);
        if (!isId) _tmpV.applyMatrix4(mat4);
        const x1 = _tmpV.x, y1 = _tmpV.y, z1 = _tmpV.z;

        _tmpV.fromBufferAttribute(pos, i2);
        if (!isId) _tmpV.applyMatrix4(mat4);
        const x2 = _tmpV.x, y2 = _tmpV.y, z2 = _tmpV.z;

        // Strip vertical end-cap faces inside baked road ribbons as backup
        const e1x = x1 - x0, e1y = y1 - y0, e1z = z1 - z0;
        const e2x = x2 - x0, e2y = y2 - y0, e2z = z2 - z0;
        const nx = e1y * e2z - e1z * e2y;
        const ny = e1z * e2x - e1x * e2z;
        const nz = e1x * e2y - e1y * e2x;
        const nLen = Math.hypot(nx, ny, nz);
        if (nLen > 1e-6 && (Math.abs(ny) / nLen) < 0.38) {
          removed++;
          continue;
        }

        const avgY = (y0 + y1 + y2) / 3.0;
        if (avgY < wY + 18.0) {
          const cx = (x0 + x1 + x2) / 3.0;
          const cz = (z0 + z1 + z2) / 3.0;
          const cHit = isCoreWater(cx, cz);
          const vtxHits = (isCoreWater(x0, z0) ? 1 : 0) + (isCoreWater(x1, z1) ? 1 : 0) + (isCoreWater(x2, z2) ? 1 : 0);
          const midHits =
            (isCoreWater(0.5 * (x0 + x1), 0.5 * (z0 + z1)) ? 1 : 0) +
            (isCoreWater(0.5 * (x1 + x2), 0.5 * (z1 + z2)) ? 1 : 0) +
            (isCoreWater(0.5 * (x2 + x0), 0.5 * (z2 + z0)) ? 1 : 0);
          if (cHit && (vtxHits >= 2 || midHits >= 2)) {
            removed++;
            continue;
          }
          if (avgY < wY + 4.3 && (cHit || vtxHits >= 2 || midHits >= 2 || (vtxHits >= 1 && midHits >= 1))) {
            removed++;
            continue;
          }
        }
        kept.push(i0, i1, i2);
      }

      if (!roadMesh.userData) roadMesh.userData = {};
      roadMesh.userData._roadWaterCarved = true;
      if (removed > 0) {
        const idxArr = pos.count > 65535 ? new Uint32Array(kept) : new Uint16Array(kept);
        const keptAttr = new THREE.BufferAttribute(idxArr, 1);
        geo.setIndex(keptAttr);
        geo.setDrawRange(0, idxArr.length);
        roadMesh.userData.origIndex = keptAttr;
        roadMesh.userData.triCenters = null;
        roadMesh.userData.wasNonIndexed = false;
        geo.computeBoundingSphere();
        return true;
      }
      return false;
    }

    function clearTileWaterMask(tileId) {
      if (tileId) tileWaterMasks.delete(tileId);
    }

    // 5. Fast Whole-Building Connected-Component Re-UV + Shared Tile Roof Merging (Zero Strings, ~65% Fewer Draw Calls!)
    const _tmpV = new THREE.Vector3();
    const _nc = [1, 1, 1];
    const ROT_COS = [1, 0, -1, 0];
    const ROT_SIN = [0, 1, 0, -1];

    function pushTechBox(bk, cx, y0, cz, hx, hy, hz, rCol, gCol, bCol, bx, bz) {
      const y1 = y0 + hy;
      const xA = cx - hx, xB = cx + hx, zA = cz - hz, zB = cz + hz;
      // 5 visible faces (+Y, +Z, -Z, +X, -X)
      const fPos = bk.pos, fNrm = bk.nrm, fUv = bk.uv, fCol = bk.col, fCent = bk.cent;
      // Top (+Y)
      fPos.push9(xA, y1, zB, xB, y1, zB, xB, y1, zA);
      fPos.push9(xA, y1, zB, xB, y1, zA, xA, y1, zA);
      fNrm.push9(0, 1, 0, 0, 1, 0, 0, 1, 0); fNrm.push9(0, 1, 0, 0, 1, 0, 0, 1, 0);
      // +Z
      fPos.push9(xA, y0, zB, xB, y0, zB, xB, y1, zB);
      fPos.push9(xA, y0, zB, xB, y1, zB, xA, y1, zB);
      fNrm.push9(0, 0, 1, 0, 0, 1, 0, 0, 1); fNrm.push9(0, 0, 1, 0, 0, 1, 0, 0, 1);
      // -Z
      fPos.push9(xB, y0, zA, xA, y0, zA, xA, y1, zA);
      fPos.push9(xB, y0, zA, xA, y1, zA, xB, y1, zA);
      fNrm.push9(0, 0, -1, 0, 0, -1, 0, 0, -1); fNrm.push9(0, 0, -1, 0, 0, -1, 0, 0, -1);
      // +X
      fPos.push9(xB, y0, zB, xB, y0, zA, xB, y1, zA);
      fPos.push9(xB, y0, zB, xB, y1, zA, xB, y1, zB);
      fNrm.push9(1, 0, 0, 1, 0, 0, 1, 0, 0); fNrm.push9(1, 0, 0, 1, 0, 0, 1, 0, 0);
      // -X
      fPos.push9(xA, y0, zA, xA, y0, zB, xA, y1, zB);
      fPos.push9(xA, y0, zA, xA, y1, zB, xA, y1, zA);
      fNrm.push9(-1, 0, 0, -1, 0, 0, -1, 0, 0); fNrm.push9(-1, 0, 0, -1, 0, 0, -1, 0, 0);

      for (let f = 0; f < 5; f++) {
        fCol.push9(rCol, gCol, bCol, rCol, gCol, bCol, rCol, gCol, bCol);
        fCol.push9(rCol, gCol, bCol, rCol, gCol, bCol, rCol, gCol, bCol);
        fUv.push6(0, 0, 0.25, 0, 0.25, 0.25);
        fUv.push6(0, 0, 0.25, 0.25, 0, 0.25);
        fCent.push2(bx, bz);
        fCent.push2(bx, bz);
      }
    }

    function processBuildingIntoBuckets(origMesh, nearbyCutouts, coveredBoxes, wallBuf, rBuckets, techConc, techMetal) {
      const geo = origMesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return false;

      const matName = origMesh.material ? (Array.isArray(origMesh.material) ? origMesh.material[0].name : origMesh.material.name) : '';
      const arch = classifyBuildingArchetype(origMesh.name, matName);
      const cfg = ARCH_METRICS[arch];
      const posAttr = geo.attributes.position;
      const colAttr = geo.attributes.color || null;
      const idxAttr = geo.index;

      origMesh.updateWorldMatrix(true, false);
      const mat4 = origMesh.matrixWorld;
      const me = mat4.elements;
      const isIdentity =
        me[0] === 1 && me[5] === 1 && me[10] === 1 &&
        me[12] === 0 && me[13] === 0 && me[14] === 0;

      const vCount = posAttr.count;
      const triCount = Math.floor(idxAttr ? (idxAttr.count / 3) : (vCount / 3));
      if (triCount <= 0) return false;

      // Pre-transform vertices once into flat Float32Array
      const wVerts = new Float32Array(vCount * 3);
      if (isIdentity && posAttr.array instanceof Float32Array && !posAttr.isInterleavedBufferAttribute) {
        wVerts.set(posAttr.array.subarray(0, vCount * 3));
      } else {
        for (let i = 0; i < vCount; i++) {
          _tmpV.fromBufferAttribute(posAttr, i);
          if (!isIdentity) _tmpV.applyMatrix4(mat4);
          const i3 = i * 3;
          wVerts[i3] = _tmpV.x;
          wVerts[i3 + 1] = _tmpV.y;
          wVerts[i3 + 2] = _tmpV.z;
        }
      }

      // Fast Union-Find with ZERO string allocations (lossless 53-bit integer key)
      const parent = new Int32Array(triCount);
      for (let t = 0; t < triCount; t++) parent[t] = t;
      function findRoot(x) {
        while (parent[x] !== x) {
          parent[x] = parent[parent[x]];
          x = parent[x];
        }
        return x;
      }

      const idxArr = idxAttr ? idxAttr.array : null;
      const vMap = new Map();
      for (let t = 0; t < triCount; t++) {
        const t3 = t * 3;
        const i0 = idxArr ? idxArr[t3] : t3;
        const i1 = idxArr ? idxArr[t3 + 1] : t3 + 1;
        const i2 = idxArr ? idxArr[t3 + 2] : t3 + 2;
        const r = findRoot(t);

        let vi = i0 * 3;
        let key = encodeSpatialKey(wVerts[vi], wVerts[vi + 1], wVerts[vi + 2]);
        let prev = vMap.get(key);
        if (prev === undefined) vMap.set(key, r);
        else { const pr = findRoot(prev); if (pr !== r) parent[pr] = r; }

        vi = i1 * 3;
        key = encodeSpatialKey(wVerts[vi], wVerts[vi + 1], wVerts[vi + 2]);
        prev = vMap.get(key);
        if (prev === undefined) vMap.set(key, r);
        else { const pr = findRoot(prev); if (pr !== r) parent[pr] = r; }

        vi = i2 * 3;
        key = encodeSpatialKey(wVerts[vi], wVerts[vi + 1], wVerts[vi + 2]);
        prev = vMap.get(key);
        if (prev === undefined) vMap.set(key, r);
        else { const pr = findRoot(prev); if (pr !== r) parent[pr] = r; }
      }
      vMap.clear();

      // Accumulate exact world-space bounding box & best flat-roof anchor per building component
      const cInit = new Uint8Array(triCount);
      const cMinX = new Float32Array(triCount);
      const cMaxX = new Float32Array(triCount);
      const cMinY = new Float32Array(triCount);
      const cMaxY = new Float32Array(triCount);
      const cMinZ = new Float32Array(triCount);
      const cMaxZ = new Float32Array(triCount);
      const cTopArea = new Float32Array(triCount);
      const cTopX = new Float32Array(triCount);
      const cTopY = new Float32Array(triCount);
      const cTopZ = new Float32Array(triCount);

      for (let t = 0; t < triCount; t++) {
        const r = findRoot(t);
        const t3 = t * 3;
        const i0 = (idxArr ? idxArr[t3] : t3) * 3;
        const i1 = (idxArr ? idxArr[t3 + 1] : t3 + 1) * 3;
        const i2 = (idxArr ? idxArr[t3 + 2] : t3 + 2) * 3;
        const x0 = wVerts[i0], y0 = wVerts[i0 + 1], z0 = wVerts[i0 + 2];
        const x1 = wVerts[i1], y1 = wVerts[i1 + 1], z1 = wVerts[i1 + 2];
        const x2 = wVerts[i2], y2 = wVerts[i2 + 1], z2 = wVerts[i2 + 2];

        const lxMin = x0 < x1 ? (x0 < x2 ? x0 : x2) : (x1 < x2 ? x1 : x2);
        const lxMax = x0 > x1 ? (x0 > x2 ? x0 : x2) : (x1 > x2 ? x1 : x2);
        const lyMin = y0 < y1 ? (y0 < y2 ? y0 : y2) : (y1 < y2 ? y1 : y2);
        const lyMax = y0 > y1 ? (y0 > y2 ? y0 : y2) : (y1 > y2 ? y1 : y2);
        const lzMin = z0 < z1 ? (z0 < z2 ? z0 : z2) : (z1 < z2 ? z1 : z2);
        const lzMax = z0 > z1 ? (z0 > z2 ? z0 : z2) : (z1 > z2 ? z1 : z2);

        if (!cInit[r]) {
          cInit[r] = 1;
          cMinX[r] = lxMin; cMaxX[r] = lxMax;
          cMinY[r] = lyMin; cMaxY[r] = lyMax;
          cMinZ[r] = lzMin; cMaxZ[r] = lzMax;
        } else {
          if (lxMin < cMinX[r]) cMinX[r] = lxMin;
          if (lxMax > cMaxX[r]) cMaxX[r] = lxMax;
          if (lyMin < cMinY[r]) cMinY[r] = lyMin;
          if (lyMax > cMaxY[r]) cMaxY[r] = lyMax;
          if (lzMin < cMinZ[r]) cMinZ[r] = lzMin;
          if (lzMax > cMaxZ[r]) cMaxZ[r] = lzMax;
        }
        const e1x = x1 - x0, e1y = y1 - y0, e1z = z1 - z0;
        const e2x = x2 - x0, e2y = y2 - y0, e2z = z2 - z0;
        const nxT = e1y * e2z - e1z * e2y;
        const nyT = e1z * e2x - e1x * e2z;
        const nzT = e1x * e2y - e1y * e2x;
        const area2 = Math.hypot(nxT, nyT, nzT);
        if (area2 > 1e-4 && (nyT / area2) > 0.85) {
          const avgY = (y0 + y1 + y2) * 0.33333333;
          const triArea = area2 * 0.5;
          if (avgY >= cTopY[r] - 0.5 && triArea > cTopArea[r]) {
            cTopArea[r] = triArea;
            cTopX[r] = (x0 + x1 + x2) * 0.33333333;
            cTopY[r] = avgY;
            cTopZ[r] = (z0 + z1 + z2) * 0.33333333;
          }
        }
      }

      // Permanent cutout ONLY for Hero Landmarks; microblock boxes are handled dynamically via reversible syncMeshBoxFilter!
      const hasCutouts = Boolean(nearbyCutouts && nearbyCutouts.length > 0);
      const cCulled = new Uint8Array(triCount);
      if (hasCutouts) {
        for (let r = 0; r < triCount; r++) {
          if (!cInit[r]) continue;
          const bx = 0.5 * (cMinX[r] + cMaxX[r]);
          const bz = 0.5 * (cMinZ[r] + cMaxZ[r]);
          if (pointInAnyCutout(bx, bz, nearbyCutouts)) {
            cCulled[r] = 1;
          }
        }
      }

      const invW = 1.0 / cfg.w;
      const invH = 1.0 / cfg.h;

      for (let t = 0; t < triCount; t++) {
        const r = findRoot(t);
        if (cCulled[r]) continue;

        const t3 = t * 3;
        const vi0 = idxArr ? idxArr[t3] : t3;
        const vi1 = idxArr ? idxArr[t3 + 1] : t3 + 1;
        const vi2 = idxArr ? idxArr[t3 + 2] : t3 + 2;
        const x0 = wVerts[vi0 * 3], y0 = wVerts[vi0 * 3 + 1], z0 = wVerts[vi0 * 3 + 2];
        const x1 = wVerts[vi1 * 3], y1 = wVerts[vi1 * 3 + 1], z1 = wVerts[vi1 * 3 + 2];
        const x2 = wVerts[vi2 * 3], y2 = wVerts[vi2 * 3 + 1], z2 = wVerts[vi2 * 3 + 2];

        const e1x = x1 - x0, e1y = y1 - y0, e1z = z1 - z0;
        const e2x = x2 - x0, e2y = y2 - y0, e2z = z2 - z0;
        let fnx = e1y * e2z - e1z * e2y;
        let fny = e1z * e2x - e1x * e2z;
        let fnz = e1x * e2y - e1y * e2x;
        const flen = Math.hypot(fnx, fny, fnz);
        if (flen < 1e-6) continue;
        fnx /= flen; fny /= flen; fnz /= flen;

        const bx = 0.5 * (cMinX[r] + cMaxX[r]);
        const bz = 0.5 * (cMinZ[r] + cMaxZ[r]);
        const bMinY = cMinY[r];
        const h1 = hash2D(Math.round(bx * 0.5), Math.round(bz * 0.5));
        const h2 = hash2D(Math.round(bx * 0.37 + 17.1), Math.round(bz * 0.43 + 31.7));

        let cr = 0.88 + h1 * 0.13;
        let cg = 0.88 + ((h1 * 5.73 + h2 * 0.4) % 1) * 0.12;
        let cb = 0.87 + ((h2 * 7.19 + h1 * 0.3) % 1) * 0.13;

        if (colAttr) {
          readNormalizedColor(colAttr, vi0, _nc);
          cr *= (0.78 + 0.22 * _nc[0]);
          cg *= (0.78 + 0.22 * _nc[1]);
          cb *= (0.78 + 0.22 * _nc[2]);
        }

        if (Math.abs(fny) > 0.65) {
          let bIdx = 0;
          let rr = cr, rg = cg, rb = cb;
          if (arch === 'villa_colonial') {
            bIdx = 1;
            rr *= 1.04; rg *= 0.96; rb *= 0.92;
          } else if (arch === 'industrial') {
            bIdx = 2;
            if (h2 < 0.45) { rr *= 0.62; rg *= 0.74; rb *= 0.88; }
            else { rr *= 0.84; rg *= 0.87; rb *= 0.90; }
          } else if (arch === 'tube_house' || arch === 'shophouse') {
            if (h1 < 0.38) {
              bIdx = 1;
              rr *= 1.04; rg *= 0.95; rb *= 0.90;
            } else if (h1 < 0.72) {
              bIdx = 2;
              if (h2 < 0.40) { rr *= 0.56; rg *= 0.74; rb *= 0.88; }
              else if (h2 < 0.70) { rr *= 0.88; rg *= 0.54; rb *= 0.48; }
              else { rr *= 0.86; rg *= 0.89; rb *= 0.91; }
            } else {
              bIdx = 0;
              rr *= 0.94; rg *= 0.94; rb *= 0.92;
            }
          } else {
            bIdx = 0;
            rr *= 0.92; rg *= 0.93; rb *= 0.94;
          }

          const bk = rBuckets[bIdx];
          const rotIdx = Math.floor(h2 * 4) & 3;
          const rCos = ROT_COS[rotIdx], rSin = ROT_SIN[rotIdx];
          const invS = bk.invScale;
          const dx0 = x0 - bx, dz0 = z0 - bz;
          const dx1 = x1 - bx, dz1 = z1 - bz;
          const dx2 = x2 - bx, dz2 = z2 - bz;

          bk.buf.pos.push9(x0, y0, z0, x1, y1, z1, x2, y2, z2);
          bk.buf.nrm.push9(fnx, fny, fnz, fnx, fny, fnz, fnx, fny, fnz);
          bk.buf.uv.push6(
            (dx0 * rCos - dz0 * rSin) * invS + h1, (dx0 * rSin + dz0 * rCos) * invS + h2,
            (dx1 * rCos - dz1 * rSin) * invS + h1, (dx1 * rSin + dz1 * rCos) * invS + h2,
            (dx2 * rCos - dz2 * rSin) * invS + h1, (dx2 * rSin + dz2 * rCos) * invS + h2
          );
          bk.buf.col.push9(rr, rg, rb, rr, rg, rb, rr, rg, rb);
          bk.buf.cent.push2(bx, bz);
        } else {
          let tx = -fnz, tz = fnx;
          const tlen = Math.hypot(tx, tz) || 1.0;
          tx /= tlen; tz /= tlen;
          const u0 = ((x0 - bx) * tx + (z0 - bz) * tz) * invW + h1;
          const u1 = ((x1 - bx) * tx + (z1 - bz) * tz) * invW + h1;
          const u2 = ((x2 - bx) * tx + (z2 - bz) * tz) * invW + h1;
          const uvY0 = (y0 > bMinY ? y0 - bMinY : 0) * invH;
          const uvY1 = (y1 > bMinY ? y1 - bMinY : 0) * invH;
          const uvY2 = (y2 > bMinY ? y2 - bMinY : 0) * invH;

          wallBuf.pos.push9(x0, y0, z0, x1, y1, z1, x2, y2, z2);
          wallBuf.nrm.push9(fnx, fny, fnz, fnx, fny, fnz, fnx, fny, fnz);
          wallBuf.uv.push6(u0, uvY0, u1, uvY1, u2, uvY2);
          wallBuf.col.push9(cr, cg, cb, cr, cg, cb, cr, cg, cb);
          wallBuf.cent.push2(bx, bz);
        }
      }

      if (arch === 'apartment' || arch === 'modern_tower' || arch === 'shophouse') {
        for (let r = 0; r < triCount; r++) {
          if (!cInit[r] || cCulled[r]) continue;
          const bH = cMaxY[r] - cMinY[r];
          const spanMin = Math.min(cMaxX[r] - cMinX[r], cMaxZ[r] - cMinZ[r]);
          if (bH < 12.0 || spanMin < 8.5 || cTopArea[r] < 24.0) continue;
          if (Math.abs(cTopY[r] - cMaxY[r]) > 4.5) continue;
          const bx = 0.5 * (cMinX[r] + cMaxX[r]);
          const bz = 0.5 * (cMinZ[r] + cMaxZ[r]);
          const hSeed = hash2D(Math.round(bx * 0.7), Math.round(bz * 0.7));
          const halfW = Math.max(1.1, Math.min(3.1, Math.sqrt(cTopArea[r]) * 0.22));
          const pentH = Math.min(3.2, Math.max(1.7, bH * 0.08));
          pushTechBox(techConc.buf, cTopX[r], cTopY[r] - 0.1, cTopZ[r], halfW, pentH, halfW * 0.85, 0.82, 0.83, 0.85, bx, bz);
          if (spanMin >= 11.0 && cTopArea[r] >= 42.0) {
            const offSign = hSeed > 0.5 ? 1 : -1;
            const cOff = halfW + 0.9;
            pushTechBox(techMetal.buf, cTopX[r] + offSign * cOff * 0.45, cTopY[r] - 0.1, cTopZ[r] + offSign * 0.35, halfW * 0.48, pentH * 0.58, halfW * 0.48, 0.76, 0.80, 0.84, bx, bz);
          }
        }
      }

      geo.dispose();
      if (origMesh.material) {
        const oms = Array.isArray(origMesh.material) ? origMesh.material : [origMesh.material];
        oms.forEach(m => {
          if (!m) return;
          ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap'].forEach(k => m[k] && m[k].dispose());
          m.dispose();
        });
      }
      return true;
    }

    // Batched per-tile building upgrade: merges shared roof & tech pools across all archetypes of a tile!
    function upgradeTileBuildingMeshes(origMeshes, tileId, nearbyCutouts, coveredBoxes) {
      const rBuckets = [
        { key: 'concrete',   mat: sharedRoofPool.concrete,   invScale: 1.0 / 16.0, buf: createBucketBuffers(2048) },
        { key: 'terracotta', mat: sharedRoofPool.terracotta, invScale: 1.0 / 7.5,  buf: createBucketBuffers(2048) },
        { key: 'metal',      mat: sharedRoofPool.metal,      invScale: 1.0 / 8.5,  buf: createBucketBuffers(2048) },
      ];
      const techConc = { key: 'tech_concrete', mat: sharedRoofPool.concrete, buf: createBucketBuffers(256) };
      const techMetal = { key: 'tech_metal', mat: sharedRoofPool.metal, buf: createBucketBuffers(256) };
      const wallByArch = {};

      for (let i = 0; i < origMeshes.length; i++) {
        const origMesh = origMeshes[i];
        const geo = origMesh.geometry;
        if (!geo || !geo.attributes || !geo.attributes.position) continue;
        const matName = origMesh.material ? (Array.isArray(origMesh.material) ? origMesh.material[0].name : origMesh.material.name) : '';
        const arch = classifyBuildingArchetype(origMesh.name, matName);
        if (!wallByArch[arch]) {
          const estTris = Math.max(512, Math.floor((geo.index ? geo.index.count : geo.attributes.position.count) / 3));
          wallByArch[arch] = createBucketBuffers(estTris);
        }
        processBuildingIntoBuckets(origMesh, nearbyCutouts, coveredBoxes, wallByArch[arch], rBuckets, techConc, techMetal);
      }

      const outMeshes = [];
      Object.keys(wallByArch).forEach(arch => {
        const wm = buildMeshFromBuffers(wallByArch[arch], sharedWallMats[arch], tileId + '_' + arch + '_WALL', true, false, true);
        if (wm) outMeshes.push(wm);
      });
      for (let bIdx = 0; bIdx < rBuckets.length; bIdx++) {
        const bk = rBuckets[bIdx];
        const rm = buildMeshFromBuffers(bk.buf, bk.mat, tileId + '_ROOF_' + bk.key.toUpperCase(), true, false, true);
        if (rm) outMeshes.push(rm);
      }
      // Rooftop micro-HVAC/penthouse boxes skip shadow-casting (sub-texel at 3.1m shadow res -> saves ~120 shadow draw calls!)
      [techConc, techMetal].forEach(bk => {
        const tm = buildMeshFromBuffers(bk.buf, bk.mat, tileId + '_' + bk.key.toUpperCase(), false, true, graphicsOptions.roofDetails);
        if (tm) outMeshes.push(tm);
      });

      if (coveredBoxes && coveredBoxes.length > 0) {
        for (let i = 0; i < outMeshes.length; i++) {
          syncMeshBoxFilter(outMeshes[i], coveredBoxes, null);
        }
      }
      return outMeshes;
    }

    function upgradeBuildingMesh(origMesh, nearbyCutouts, coveredBoxes) {
      return upgradeTileBuildingMeshes([origMesh], origMesh.name || 'BLDG', nearbyCutouts, coveredBoxes);
    }

    function upgradeWaterMesh(mesh) {
      const geo = mesh.geometry;
      if (geo && geo.attributes && geo.attributes.position) {
        mesh.updateWorldMatrix(true, false);
        const mat4 = mesh.matrixWorld;
        const me = mat4.elements;
        const isId =
          me[0] === 1 && me[5] === 1 && me[10] === 1 &&
          me[12] === 0 && me[13] === 0 && me[14] === 0;
        const pos = geo.attributes.position;
        if (!geo.boundingBox) geo.computeBoundingBox();
        const bb = geo.boundingBox;
        const bbCx = bb ? 0.5 * (bb.min.x + bb.max.x) : 0;
        const bbCz = bb ? 0.5 * (bb.min.z + bb.max.z) : 0;
        let seamSkirtApplied = false;
        const uvs = new Float32Array(pos.count * 2);
        for (let i = 0; i < pos.count; i++) {
          let lx = pos.getX(i);
          const ly = pos.getY(i);
          let lz = pos.getZ(i);
          _tmpV.set(lx, ly, lz);
          if (!isId) _tmpV.applyMatrix4(mat4);
          const wx = _tmpV.x;
          const wz = _tmpV.z;

          // Dìm đỉnh nước kẹt trong vùng đất bờ Thủ Thiêm quanh biên z=1000
          if (wx >= 1100.0 && wx <= 1385.0 && wz >= 955.0 && wz <= 1098.0) {
            const shoreX = 1136.0 - (wz - 1000.0) * 0.46;
            if (wx >= shoreX + 6.0) {
              pos.setY(i, ly - 1.35);
              seamSkirtApplied = true;
            }
          }

          // Seal 5.1cm inter-tile water gaps at 2000m tile borders (e.g. x=1000 between T_E00_S00 & T_E01_S00)
          const nearestSeamX = Math.round((wx - 1000.0) / 2000.0) * 2000.0 + 1000.0;
          const nearestSeamZ = Math.round((wz - 1000.0) / 2000.0) * 2000.0 + 1000.0;
          let shifted = false;
          if (Math.abs(wx - nearestSeamX) < 0.20) {
            const dirX = lx >= bbCx ? 0.25 : -0.25;
            if (isId) {
              lx += dirX;
              pos.setX(i, lx);
              shifted = true;
            }
          }
          if (Math.abs(wz - nearestSeamZ) < 0.20) {
            const dirZ = lz >= bbCz ? 0.25 : -0.25;
            if (isId) {
              lz += dirZ;
              pos.setZ(i, lz);
              shifted = true;
            }
          }
          if (shifted) seamSkirtApplied = true;

          uvs[i * 2] = lx / 58.0;
          uvs[i * 2 + 1] = lz / 58.0;
        }
        if (seamSkirtApplied) {
          pos.needsUpdate = true;
          geo.computeBoundingBox();
          geo.computeBoundingSphere();
        }
        geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
      }
      if (mesh.material) {
        const ms = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        ms.forEach(m => m && m.dispose());
      }
      mesh.material = sharedWaterMat;
      mesh.castShadow = false;
      mesh.receiveShadow = true;
      return mesh;
    }

    function upgradeRoadMesh(mesh, isMicroblock) {
      const geo = mesh.geometry;
      if (geo && geo.attributes && geo.attributes.position) {
        const pos = geo.attributes.position;
        const uvs = new Float32Array(pos.count * 2);
        for (let i = 0; i < pos.count; i++) {
          uvs[i * 2] = pos.getX(i) / 14.0;
          uvs[i * 2 + 1] = pos.getZ(i) / 14.0;
          if (isMicroblock) pos.setY(i, pos.getY(i) + 0.02);
        }
        if (isMicroblock) pos.needsUpdate = true;
        geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));

        // Remove baked vertical end-cap faces inside segmented road ribbons (fixes transverse bright stripes)
        const idx = geo.index;
        const triCount = Math.floor((idx ? idx.count : pos.count) / 3);
        const oa = idx ? idx.array : null;
        const kept = [];
        let stripped = 0;
        for (let t = 0; t < triCount; t++) {
          const t3 = t * 3;
          const i0 = oa ? oa[t3] : t3;
          const i1 = oa ? oa[t3 + 1] : t3 + 1;
          const i2 = oa ? oa[t3 + 2] : t3 + 2;
          const x0 = pos.getX(i0), y0 = pos.getY(i0), z0 = pos.getZ(i0);
          const x1 = pos.getX(i1), y1 = pos.getY(i1), z1 = pos.getZ(i1);
          const x2 = pos.getX(i2), y2 = pos.getY(i2), z2 = pos.getZ(i2);
          const e1x = x1 - x0, e1y = y1 - y0, e1z = z1 - z0;
          const e2x = x2 - x0, e2y = y2 - y0, e2z = z2 - z0;
          const nx = e1y * e2z - e1z * e2y;
          const ny = e1z * e2x - e1x * e2z;
          const nz = e1x * e2y - e1y * e2x;
          const nLen = Math.hypot(nx, ny, nz);
          if (nLen > 1e-6 && (Math.abs(ny) / nLen) < 0.38) {
            stripped++;
            continue;
          }
          kept.push(i0, i1, i2);
        }
        if (stripped > 0) {
          const idxArr = pos.count > 65535 ? new Uint32Array(kept) : new Uint16Array(kept);
          const cleanAttr = new THREE.BufferAttribute(idxArr, 1);
          geo.setIndex(cleanAttr);
          geo.setDrawRange(0, idxArr.length);
          if (!mesh.userData) mesh.userData = {};
          mesh.userData.origIndex = cleanAttr;
          mesh.userData.triCenters = null;
          mesh.userData.wasNonIndexed = false;
          geo.computeBoundingSphere();
        }
      }
      if (mesh.material) {
        const ms = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        ms.forEach(m => m && !(m.userData && m.userData.isStudioShared) && m.dispose());
      }
      mesh.material = sharedRoadMat;
      mesh.castShadow = false;
      mesh.receiveShadow = true;
      return mesh;
    }

    function enhanceTrafficTileMesh(mesh) {
      if (!mesh || !mesh.isMesh) return mesh;
      const mn = (mesh.name || '').toUpperCase();
      if (mesh.material) {
        const ms = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        ms.forEach(m => m && !(m.userData && m.userData.isStudioShared) && m.dispose());
      }
      if (mn.includes('MARKING')) {
        mesh.material = sharedTrafficMarkingMat;
        mesh.castShadow = false;
        mesh.receiveShadow = true;
      } else if (mn.includes('BRIDGE_DECK') || mn.includes('ASPHALT')) {
        const geo = mesh.geometry;
        if (geo && geo.attributes && geo.attributes.position) {
          const pos = geo.attributes.position;
          const uvs = new Float32Array(pos.count * 2);
          for (let i = 0; i < pos.count; i++) {
            uvs[i * 2] = pos.getX(i) / 14.0;
            uvs[i * 2 + 1] = pos.getZ(i) / 14.0;
          }
          geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
        }
        mesh.material = sharedRoadMat;
        mesh.castShadow = false;
        mesh.receiveShadow = true;
      } else if (mn.includes('SIGN') || mn.includes('FURNITURE') || mn.includes('GANTR')) {
        mesh.material = sharedTrafficSignMat;
        mesh.castShadow = false;
        mesh.receiveShadow = true;
      } else {
        mesh.material = sharedTrafficInfraMat;
        mesh.castShadow = false;
        mesh.receiveShadow = true;
      }
      return mesh;
    }

    function ensureBoxUVsOnGeometry(geo, scaleW, scaleH, forceRebuild) {
      if (!geo || !geo.attributes || !geo.attributes.position) return;
      const pos = geo.attributes.position;
      const existingUv = geo.attributes.uv;
      let needBuild = Boolean(forceRebuild) || !existingUv;
      if (!needBuild && existingUv && existingUv.count > 0) {
        let uMin = Infinity, uMax = -Infinity, vMin = Infinity, vMax = -Infinity;
        const step = Math.max(1, Math.floor(existingUv.count / 24));
        for (let i = 0; i < existingUv.count; i += step) {
          const u = existingUv.getX(i), v = existingUv.getY(i);
          if (u < uMin) uMin = u;
          if (u > uMax) uMax = u;
          if (v < vMin) vMin = v;
          if (v > vMax) vMax = v;
        }
        if ((uMax - uMin) < 1e-4 && (vMax - vMin) < 1e-4) needBuild = true;
      }
      if (!needBuild) return;
      const nrm = geo.attributes.normal;
      const uvs = new Float32Array(pos.count * 2);
      const sw = scaleW || 16.0;
      const sh = scaleH || 16.0;
      for (let i = 0; i < pos.count; i++) {
        const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
        const nx = nrm ? Math.abs(nrm.getX(i)) : 0;
        const ny = nrm ? Math.abs(nrm.getY(i)) : 0;
        const nz = nrm ? Math.abs(nrm.getZ(i)) : 1;
        if (ny > 0.65) {
          uvs[i * 2] = x / sw; uvs[i * 2 + 1] = z / sh;
        } else if (nx > nz) {
          uvs[i * 2] = z / sw; uvs[i * 2 + 1] = y / sh;
        } else {
          uvs[i * 2] = x / sw; uvs[i * 2 + 1] = y / sh;
        }
      }
      geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
    }

    const isMobileHint = (typeof window !== 'undefined') && (Math.min(window.innerWidth, window.innerHeight) < 540 || window.innerWidth < 768);

    function downscaleTextureIfNeeded(tex, maxDim) {
      if (!tex || !tex.image || (tex.userData && tex.userData._downscaledTo && tex.userData._downscaledTo <= maxDim)) return;
      const img = tex.image;
      const w = img.width || img.naturalWidth || 0;
      const h = img.height || img.naturalHeight || 0;
      if (w <= maxDim && h <= maxDim) return;
      if (w <= 0 || h <= 0) return;
      try {
        const scale = maxDim / Math.max(w, h);
        const nw = Math.max(64, Math.round(w * scale));
        const nh = Math.max(64, Math.round(h * scale));
        const c = document.createElement('canvas');
        c.width = nw;
        c.height = nh;
        const ctx = c.getContext('2d');
        ctx.drawImage(img, 0, 0, nw, nh);
        tex.image = c;
        tex.needsUpdate = true;
        if (!tex.userData) tex.userData = {};
        tex.userData._downscaledTo = maxDim;
      } catch (_) {}
    }

    function applyMaterialTextureBudget(m, mapMax, auxMax) {
      if (!m) return;
      if (m.map) downscaleTextureIfNeeded(m.map, mapMax);
      if (m.normalMap) downscaleTextureIfNeeded(m.normalMap, auxMax);
      if (m.roughnessMap) downscaleTextureIfNeeded(m.roughnessMap, auxMax);
      if (m.metalnessMap) downscaleTextureIfNeeded(m.metalnessMap, auxMax);
      if (m.emissiveMap) downscaleTextureIfNeeded(m.emissiveMap, auxMax);
      if (m.aoMap) downscaleTextureIfNeeded(m.aoMap, auxMax);
    }

    const HERO_PBR_VER = '?v=20261215b';
    const heroPbrPacks = {};
    function loadHeroPbrPack(key) {
      if (heroPbrPacks[key]) return heroPbrPacks[key];
      const base = './assets/pbr/hero_' + key;
      const pack = {
        map: loadRepeatTex(base + '_albedo.jpg' + HERO_PBR_VER, true),
        normalMap: loadRepeatTex(base + '_normal.jpg' + HERO_PBR_VER, false),
        roughnessMap: loadRepeatTex(base + '_rough.jpg' + HERO_PBR_VER, false),
        emissiveMap: key === 'glass_curtain' ? loadRepeatTex(base + '_emissive.jpg' + HERO_PBR_VER, true) : null,
      };
      heroPbrPacks[key] = pack;
      return pack;
    }

    function computeMaterialLuminance(m, geo) {
      let matLum = m && m.color ? (0.2126 * m.color.r + 0.7152 * m.color.g + 0.0722 * m.color.b) : 1.0;
      let vtxLum = 1.0;
      if (m && m.vertexColors && geo && geo.attributes && geo.attributes.color) {
        const colAttr = geo.attributes.color;
        const cnt = colAttr.count || 0;
        if (cnt > 0) {
          const step = Math.max(1, Math.floor(cnt / 24));
          let sum = 0;
          let samples = 0;
          for (let i = 0; i < cnt; i += step) {
            readNormalizedColor(colAttr, i, _nc);
            sum += 0.2126 * _nc[0] + 0.7152 * _nc[1] + 0.0722 * _nc[2];
            samples++;
          }
          if (samples > 0) vtxLum = sum / samples;
        }
      }
      return { lum: Math.min(matLum, matLum * vtxLum), matLum, vtxLum };
    }

    function isTowerOrGlassName(objName, matName) {
      const s = ((objName || '') + ' ' + (matName || '')).toUpperCase();
      return s.includes('MODERN_TOWER') || s.includes('GLASS') || s.includes('CURTAIN') ||
        s.includes('GLAZING') || s.includes('WINDOW') || s.includes('SKYSCRAPER') ||
        s.includes('TOWER') || s.includes('CBD');
    }

    function upgradeMaterialToGlassCurtain(m, geo, registerNightFn, isLandmark) {
      if (!m || (m.userData && m.userData.isStudioShared)) return;
      ensureBoxUVsOnGeometry(geo, 24.0, 22.0, false);
      const gk = loadHeroPbrPack('glass_curtain');
      m.map = gk.map;
      m.normalMap = gk.normalMap;
      m.normalScale = new THREE.Vector2(0.72, 0.72);
      m.roughnessMap = gk.roughnessMap;
      if (!m.emissiveMap && gk.emissiveMap) {
        m.emissiveMap = gk.emissiveMap;
        m.emissive = new THREE.Color(0xffe0a8);
      }
      if (m.color) m.color.setHex(0xe6f2fc);
      if (m.vertexColors) m.vertexColors = false;
      m.metalness = 0.16;
      m.roughness = 0.26;
      m.envMapIntensity = Math.max(1.45, m.envMapIntensity || 0);
      m.needsUpdate = true;
      if (registerNightFn) registerNightFn(m, isLandmark);
    }

    function liftDarkVertexColorsIfAny(geo) {
      if (!geo || !geo.attributes || !geo.attributes.color) return;
      if (geo.userData && geo.userData._darkVtxLifted) return;
      const colAttr = geo.attributes.color;
      const arr = colAttr.array;
      const cnt = colAttr.count || 0;
      if (!arr || cnt === 0) return;
      const itemSize = colAttr.itemSize || 3;
      const isUint8 = arr instanceof Uint8Array;
      const isUint16 = arr instanceof Uint16Array;
      const denom = isUint16 ? 65535.0 : (isUint8 ? 255.0 : 1.0);
      let changed = false;
      for (let i = 0; i < cnt; i++) {
        const base = i * itemSize;
        const r = arr[base] / denom;
        const g = arr[base + 1] / denom;
        const b = arr[base + 2] / denom;
        const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        if (lum < 0.16) {
          const targetR = 0.56, targetG = 0.63, targetB = 0.72;
          arr[base] = denom === 1.0 ? targetR : Math.round(targetR * denom);
          arr[base + 1] = denom === 1.0 ? targetG : Math.round(targetG * denom);
          arr[base + 2] = denom === 1.0 ? targetB : Math.round(targetB * denom);
          changed = true;
        }
      }
      if (changed) colAttr.needsUpdate = true;
      geo.userData = geo.userData || {};
      geo.userData._darkVtxLifted = true;
    }

    function pickHeroPackKey(objName, matName) {
      const s = (objName + ' ' + matName).toUpperCase();
      if (s.includes('ASPHALT') || s.includes('EXPRESSWAY_ASPHALT') || s.includes('HIGHWAY_DECK')) return 'road_asphalt';
      if (s.includes('TERRACOTTA') || s.includes('MANSARD') || s.includes('TILE') || s.includes('CLAY') || s.includes('YINYANG') || s.includes('ROOF')) return 'terracotta_roof';
      if (s.includes('GLASS') || s.includes('CURTAIN') || s.includes('WINDOW') || s.includes('GLAZING') || s.includes('SPANDREL') || s.includes('BALCONY')) return 'glass_curtain';
      if (s.includes('STEEL') || s.includes('ALU') || s.includes('MULLION') || s.includes('FIN') || s.includes('TITANIUM') || s.includes('BRONZE') || s.includes('COPPER') || s.includes('CRANE') || s.includes('CANOPY') || s.includes('METAL')) return 'metal_cladding';
      if (s.includes('GRANITE') || s.includes('PLINTH') || s.includes('PLAZA') || s.includes('PODIUM') || s.includes('WALKWAY') || s.includes('COURTYARD') || s.includes('ASHLAR') || s.includes('TERRAZZO') || s.includes('STONE')) return 'granite_plaza';
      if (s.includes('LIMESTONE') || s.includes('MARBLE') || s.includes('TRAVERTINE') || s.includes('SANDSTONE') || s.includes('CERAMIC')) return 'limestone_marble';
      if (s.includes('CONCRETE') || s.includes('PIER') || s.includes('GIRDER') || s.includes('BRUTALIST') || s.includes('QUAY') || s.includes('VIADUCT') || s.includes('PARK') || s.includes('PROMENADE')) return 'bridge_concrete';
      return 'colonial_stucco';
    }

    function attachWaterlineShader(mat, archTintHex) {
      if (mat.userData && mat.userData._waterlineAttached) return;
      mat.userData = mat.userData || {};
      mat.userData._waterlineAttached = true;
      mat.onBeforeCompile = function (shader) {
        shader.vertexShader = 'varying vec3 vBridgeWorldPos;\n' + shader.vertexShader.replace(
          '#include <worldpos_vertex>',
          '#include <worldpos_vertex>\n  vBridgeWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;'
        );
        shader.fragmentShader = 'varying vec3 vBridgeWorldPos;\n' + shader.fragmentShader.replace(
          '#include <map_fragment>',
          `#include <map_fragment>
          float wetBand = 1.0 - smoothstep(0.15, 2.55, vBridgeWorldPos.y);
          diffuseColor.rgb = mix(diffuseColor.rgb, diffuseColor.rgb * vec3(0.44, 0.48, 0.42), wetBand * 0.72);`
        );
      };
      mat.customProgramCacheKey = () => 'hcmc-bridge-pier-waterline-v1-' + (archTintHex || 'std');
    }

    function attachAnhSaoLedShader(mat, isDeckSurface) {
      if (mat.userData && mat.userData._anhSaoAttached) return;
      mat.userData = mat.userData || {};
      mat.userData._anhSaoAttached = true;
      const gain = isDeckSurface ? 0.28 : 1.55;
      const baseGlow = isDeckSurface ? 0.05 : 0.28;
      mat.onBeforeCompile = function (shader) {
        shader.uniforms.uTimeAS = waterUniforms.uWaterTime;
        shader.uniforms.uNightAS = trafficNightUniform;
        shader.vertexShader = 'varying vec3 vAnhSaoPos;\n' + shader.vertexShader.replace(
          '#include <worldpos_vertex>',
          '#include <worldpos_vertex>\n  vAnhSaoPos = (modelMatrix * vec4(transformed, 1.0)).xyz;'
        );
        shader.fragmentShader = 'varying vec3 vAnhSaoPos;\nuniform float uTimeAS;\nuniform float uNightAS;\n' + shader.fragmentShader.replace(
          '#include <emissivemap_fragment>',
          `#include <emissivemap_fragment>
          float phaseAS = vAnhSaoPos.x * 0.035 + vAnhSaoPos.z * 0.035 - uTimeAS * 1.45;
          vec3 rainbowAS = 0.55 + 0.45 * cos(phaseAS + vec3(0.0, 2.094, 4.188));
          totalEmissiveRadiance += rainbowAS * (${baseGlow.toFixed(2)} + ${gain.toFixed(2)} * uNightAS);`
        );
      };
      mat.customProgramCacheKey = () => 'hcmc-anhsao-led-v2-' + (isDeckSurface ? 'deck' : 'trim');
    }

    // 6. Enhance Hero Landmarks & Iconic Bridges (1K-2K Real PBR Textures + Waterline + Glass IBL)
    function enhanceLandmarkScene(gltfScene, registerNightFn, landmarkId) {
      const isSmoothTier = graphicsOptions.qualityTier === 'mobile';
      const lmMapCap = (isMobileHint || isSmoothTier) ? 1024 : 2048;
      const lmAuxCap = (isMobileHint || isSmoothTier) ? 512 : 1024;
      const isBridgeLm = Boolean(landmarkId && landmarkId.startsWith('cau_'));
      const isAirfieldLm = landmarkId === 'tansonnhhat_airfield_full';

      gltfScene.traverse(obj => {
        if (!obj.isMesh) return;
        const objName = (obj.name || '').toUpperCase();

        if (objName.includes('AIRFIELD_GRADED_TURF_PAD')) {
          obj.visible = false;
          return;
        }

        if (objName === 'BRIDGE_DECK_ASPHALT' && landmarkId !== 'cau_mong_heritage' && landmarkId !== 'cau_anh_sao') {
          ensureBoxUVsOnGeometry(obj.geometry, 14.0, 14.0, true);
          if (obj.material) {
            const oldMs = Array.isArray(obj.material) ? obj.material : [obj.material];
            oldMs.forEach(m => m && !(m.userData && m.userData.isStudioShared) && m.dispose());
          }
          obj.material = sharedRoadMat;
          obj.castShadow = false;
          obj.receiveShadow = true;
          return;
        }

        const isFlatGroundMesh =
          objName === 'BRIDGE_MARKINGS' ||
          objName.includes('RUNWAYS_') ||
          objName.includes('APRONS_') ||
          objName.includes('RWY_MARKINGS_') ||
          objName.includes('GREEN_CAMPUS_BASE') ||
          objName.includes('GREEN_PAD') ||
          objName.includes('DEPOT_30_TRACKS') ||
          objName.includes('XA_LO_HA_NOI') ||
          (isBridgeLm && objName === 'BRIDGE_DECK_ASPHALT');

        obj.castShadow = !isFlatGroundMesh;
        obj.receiveShadow = true;

        const mats = Array.isArray(obj.material) ? obj.material : (obj.material ? [obj.material] : []);
        mats.forEach(m => {
          if (!m) return;
          const nm = (m.name || '').toUpperCase();
          const hasNativePbr = Boolean(m.map && m.normalMap);

          applyMaterialTextureBudget(m, lmMapCap, lmAuxCap);

          if (isFlatGroundMesh) {
            m.polygonOffset = true;
            const po = (objName === 'BRIDGE_MARKINGS' || objName.includes('RWY_MARKINGS_'))
              ? -5
              : ((objName.includes('RUNWAYS_') || objName.includes('APRONS_')) ? -3 : -2);
            m.polygonOffsetFactor = po;
            m.polygonOffsetUnits = po;
          }

          if (isBridgeLm) {
            if (objName === 'BRIDGE_PIERS_GIRDERS_ABUTMENTS') {
              const pk = loadHeroPbrPack('bridge_concrete');
              ensureBoxUVsOnGeometry(obj.geometry, 16.0, 12.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.85, 0.85);
              m.roughnessMap = pk.roughnessMap;
              m.roughness = 0.84;
              m.metalness = 0.05;
              m.envMapIntensity = 0.58;
              const cHex = landmarkId === 'cau_ba_son' ? 0xeef2f6 : (landmarkId === 'cau_phu_my' ? 0xdde3e9 : 0xd2d7dc);
              if (m.color) m.color.setHex(cHex);
              attachWaterlineShader(m, landmarkId);
            } else if (objName === 'BRIDGE_RAILINGS_CABLES') {
              const pk = loadHeroPbrPack('bridge_steel');
              ensureBoxUVsOnGeometry(obj.geometry, 8.0, 8.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.55, 0.55);
              m.roughnessMap = pk.roughnessMap;
              if (landmarkId === 'cau_mong_heritage') {
                if (m.color) m.color.setHex(0x2d8678);
                m.metalness = 0.66;
                m.roughness = 0.36;
                m.envMapIntensity = 1.25;
              } else if (landmarkId === 'cau_ba_son' || landmarkId === 'cau_phu_my') {
                if (m.color) m.color.setHex(0xeaf0f6);
                m.metalness = 0.88;
                m.roughness = 0.22;
                m.envMapIntensity = 1.75;
              } else {
                if (m.color) m.color.setHex(0xe2e7ec);
                m.metalness = 0.80;
                m.roughness = 0.28;
                m.envMapIntensity = 1.50;
              }
            } else if (objName === 'BRIDGE_DECK_ASPHALT') {
              const pk = loadHeroPbrPack('granite_plaza');
              ensureBoxUVsOnGeometry(obj.geometry, 10.0, 10.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.75, 0.75);
              m.roughnessMap = pk.roughnessMap;
              m.roughness = 0.72;
              m.metalness = 0.08;
              m.envMapIntensity = 0.75;
              if (m.color) m.color.setHex(landmarkId === 'cau_anh_sao' ? 0xcfd6de : 0xaeb4ba);
              if (landmarkId === 'cau_anh_sao') attachAnhSaoLedShader(m, true);
            } else if (objName === 'BRIDGE_NIGHT_LIGHTS') {
              m.emissive = m.emissive || new THREE.Color(0xffe099);
              m.emissiveIntensity = Math.max(m.emissiveIntensity || 0.8, 0.9);
              if (landmarkId === 'cau_anh_sao') attachAnhSaoLedShader(m, false);
            }
            m.needsUpdate = true;
            if (registerNightFn) registerNightFn(m, true);
            return;
          }

          if (isAirfieldLm) {
            if (objName.includes('RUNWAYS_')) {
              obj.position.y += 0.22;
              const pk = loadHeroPbrPack('airfield_runway');
              ensureBoxUVsOnGeometry(obj.geometry, 36.0, 36.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.65, 0.65);
              m.roughnessMap = pk.roughnessMap;
              m.roughness = 0.86;
              m.metalness = 0.04;
              m.envMapIntensity = 0.35;
              if (m.color) m.color.setHex(0xc4c8cc);
            } else if (objName.includes('RWY_MARKINGS_')) {
              obj.position.y += 0.30;
            } else if (objName.includes('APRONS_')) {
              obj.position.y += 0.10;
              const pk = loadHeroPbrPack('airfield_apron');
              ensureBoxUVsOnGeometry(obj.geometry, 28.0, 28.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.65, 0.65);
              m.roughnessMap = pk.roughnessMap;
              m.roughness = 0.86;
              m.metalness = 0.04;
              m.envMapIntensity = 0.34;
              if (m.color) m.color.setHex(0x828890);
            } else if (objName.includes('HANGARS')) {
              const pk = loadHeroPbrPack('metal_cladding');
              ensureBoxUVsOnGeometry(obj.geometry, 18.0, 18.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.65, 0.65);
              m.roughnessMap = pk.roughnessMap;
              m.metalness = 0.64;
              m.roughness = 0.36;
              m.envMapIntensity = 1.25;
              if (m.color) m.color.setHex(0x3a526e);
            } else if (objName.includes('AERO_ROOFS')) {
              const pk = loadHeroPbrPack('metal_cladding');
              ensureBoxUVsOnGeometry(obj.geometry, 18.0, 18.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.65, 0.65);
              m.roughnessMap = pk.roughnessMap;
              m.metalness = 0.56;
              m.roughness = 0.34;
              m.envMapIntensity = 1.45;
              if (m.color) m.color.setHex(0x8294a8);
            } else if (objName.includes('CURTAINWALL')) {
              const pk = loadHeroPbrPack('glass_curtain');
              ensureBoxUVsOnGeometry(obj.geometry, 16.0, 14.0, true);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(0.65, 0.65);
              m.roughnessMap = pk.roughnessMap;
              if (!m.emissiveMap && pk.emissiveMap) {
                m.emissiveMap = pk.emissiveMap;
                m.emissive = new THREE.Color(0xffe0a8);
              }
              m.metalness = 0.38;
              m.roughness = 0.16;
              m.envMapIntensity = 1.75;
              if (m.color) m.color.setHex(0x6da6d4);
            }
            m.needsUpdate = true;
            if (registerNightFn) registerNightFn(m, true);
            return;
          }

          if (hasNativePbr) {
            if (m.map) m.map.anisotropy = maxAniso;
            if (m.normalMap) m.normalMap.anisotropy = maxAniso;
            const lumInfo = computeMaterialLuminance(m, obj.geometry);
            if (isTowerOrGlassName(objName, nm)) {
              if (lumInfo.lum < 0.14) {
                if (m.color) m.color.setHex(0xe6f2fc);
                if (lumInfo.vtxLum < 0.14) m.vertexColors = false;
              }
              m.metalness = Math.min(m.metalness ?? 0.16, 0.16);
              m.roughness = Math.min(m.roughness ?? 0.24, 0.24);
              m.envMapIntensity = 1.65;
            } else if (nm.includes('STEEL') || nm.includes('ALU') || nm.includes('BRONZE') || nm.includes('METAL') || nm.includes('SPIRE')) {
              m.envMapIntensity = 1.45;
            } else {
              m.envMapIntensity = 0.78;
            }
          } else if (m.map) {
            m.map.anisotropy = maxAniso;
            const packKey = pickHeroPackKey(objName, nm);
            const lumInfo = computeMaterialLuminance(m, obj.geometry);
            if (packKey !== 'road_asphalt') {
              const pk = loadHeroPbrPack(packKey);
              ensureBoxUVsOnGeometry(obj.geometry, 22.0, 22.0, false);
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(packKey === 'glass_curtain' ? 0.65 : 0.70, packKey === 'glass_curtain' ? 0.65 : 0.70);
              m.roughnessMap = pk.roughnessMap;
            }
            if (isTowerOrGlassName(objName, nm)) {
              if (lumInfo.lum < 0.14) {
                if (m.color) m.color.setHex(0xe6f2fc);
                if (lumInfo.vtxLum < 0.14) m.vertexColors = false;
              }
              m.roughness = Math.min(m.roughness ?? 0.24, 0.24);
              m.metalness = Math.min(m.metalness ?? 0.16, 0.16);
              m.envMapIntensity = 1.65;
              if (!m.emissiveMap) {
                const gk = loadHeroPbrPack('glass_curtain');
                m.emissiveMap = gk.emissiveMap;
                m.emissive = new THREE.Color(0xffe0a8);
              }
            } else if (nm.includes('STEEL') || nm.includes('ALU') || nm.includes('MULLION') || nm.includes('METAL') || nm.includes('FIN')) {
              m.roughness = Math.min(m.roughness ?? 0.34, 0.28);
              m.metalness = Math.max(m.metalness ?? 0.65, 0.78);
              m.envMapIntensity = 1.45;
            } else if (nm.includes('WATER') || nm.includes('RIVER') || nm.includes('LAKE')) {
              m.normalMap = waterNormalTex;
              m.normalScale = new THREE.Vector2(0.55, 0.55);
              m.roughness = 0.18;
              m.metalness = 0.42;
              m.envMapIntensity = 1.15;
            } else {
              m.envMapIntensity = 0.76;
            }
          } else if (nm.includes('WATER') || nm.includes('RIVER') || nm.includes('LAKE') || nm.includes('CANAL')) {
            m.normalMap = waterNormalTex;
            m.normalScale = new THREE.Vector2(0.55, 0.55);
            m.roughness = 0.18;
            m.metalness = 0.42;
            m.envMapIntensity = 1.15;
            m.polygonOffset = true;
            m.polygonOffsetFactor = -1;
            m.polygonOffsetUnits = -1;
          } else {
            const lumInfo = computeMaterialLuminance(m, obj.geometry);
            const isRoofLike = objName.includes('ROOF') || nm.includes('ROOF') || nm.includes('TERRACOTTA') || nm.includes('MANSARD');
            let packKey = pickHeroPackKey(objName, nm);
            if (!isRoofLike && packKey !== 'road_asphalt' && (lumInfo.lum < 0.14 || isTowerOrGlassName(objName, nm))) {
              packKey = 'glass_curtain';
            }
            if (packKey === 'road_asphalt') {
              ensureBoxUVsOnGeometry(obj.geometry, 14.0, 14.0, false);
              m.map = roadAlbedoTex;
              m.normalMap = roadNormalTex;
              m.normalScale = new THREE.Vector2(0.50, 0.50);
              m.roughnessMap = roadRoughTex;
              m.roughness = 0.86;
              m.metalness = 0.04;
              m.envMapIntensity = 0.36;
            } else if (packKey === 'glass_curtain') {
              upgradeMaterialToGlassCurtain(m, obj.geometry, null, true);
              if (m.color) {
                if (nm.includes('SAPPHIRE') || nm.includes('OPERA')) m.color.setHex(0x6ca4d6);
                else if (nm.includes('CRYSTAL') || nm.includes('CYAN') || nm.includes('HALLMARK')) m.color.setHex(0x7cc8db);
                else m.color.setHex(0x9bc4e6);
              }
              m.envMapIntensity = 1.80;
            } else {
              const pk = loadHeroPbrPack(packKey);
              const uvScale = packKey === 'terracotta_roof' ? 10.0 : (packKey === 'granite_plaza' || packKey === 'limestone_marble' ? 12.0 : 18.0);
              ensureBoxUVsOnGeometry(obj.geometry, uvScale, uvScale, false);
              m.map = pk.map;
              m.normalMap = pk.normalMap;
              m.normalScale = new THREE.Vector2(packKey === 'terracotta_roof' ? 0.90 : 0.72, packKey === 'terracotta_roof' ? 0.90 : 0.72);
              m.roughnessMap = pk.roughnessMap;
              if (nm.includes('PALM') || nm.includes('FOLIAGE') || nm.includes('PARK') || nm.includes('TURF') || nm.includes('GREEN')) {
                if (m.color) m.color.setHex(0x3a6a38);
                m.roughness = 0.90;
                m.metalness = 0.02;
                m.envMapIntensity = 0.45;
              } else if (packKey === 'metal_cladding') {
                m.roughness = Math.min(m.roughness ?? 0.34, 0.28);
                m.metalness = Math.max(m.metalness ?? 0.65, 0.74);
                m.envMapIntensity = 1.45;
                if (m.color) {
                  if (nm.includes('COPPER') || nm.includes('BRONZE') || nm.includes('CHAMPAGNE') || nm.includes('GILDED')) m.color.setHex(0xc89e6c);
                  else if (nm.includes('CHARCOAL') || nm.includes('DARK')) m.color.setHex(0x4c5866);
                  else m.color.setHex(0xa8b6c4);
                }
              } else if (packKey === 'granite_plaza' || packKey === 'limestone_marble') {
                m.roughness = 0.62;
                m.metalness = 0.06;
                m.envMapIntensity = 0.72;
                if (m.color) {
                  if (nm.includes('LIMESTONE') || nm.includes('CREAM') || nm.includes('MARBLE')) m.color.setHex(0xd8c9ae);
                  else m.color.setHex(0xa6a29a);
                }
              } else if (packKey === 'terracotta_roof') {
                m.roughness = 0.84;
                m.metalness = 0.04;
                m.envMapIntensity = 0.58;
                if (m.color) {
                  if (nm.includes('SLATE') || nm.includes('MANSARD')) m.color.setHex(0x485d74);
                  else if (nm.includes('JADE') || nm.includes('GLAZED')) m.color.setHex(0x367562);
                  else m.color.setHex(0xb8593c);
                }
              } else {
                m.roughness = Math.max(m.roughness ?? 0.76, 0.78);
                m.metalness = Math.min(m.metalness ?? 0.10, 0.08);
                m.envMapIntensity = 0.60;
                if (m.color) {
                  if (nm.includes('CRIMSON') || nm.includes('IRONWOOD')) m.color.setHex(0x8e3226);
                  else if (nm.includes('OCHRE') || nm.includes('YELLOW') || nm.includes('CREAM') || nm.includes('PAGODA') || nm.includes('COLONIAL')) m.color.setHex(0xd8bd86);
                  else if (m.color.r > 0.92 && m.color.g > 0.92 && m.color.b > 0.92) m.color.setHex(0xc4bfb6);
                }
              }
            }
          }
          m.needsUpdate = true;
          if (registerNightFn) registerNightFn(m, true);
        });
      });
    }

    // 7. Enhance LOD3 Q1 Microblocks
    function enhanceMicroblockMesh(mesh, layer, nearbyCutouts, registerNightFn, skipCutoutFilter) {
      if (!skipCutoutFilter && layer === 'buildings' && nearbyCutouts && nearbyCutouts.length > 0) {
        const kept = syncMeshBoxFilter(mesh, null, nearbyCutouts);
        if (!kept) return false;
      }
      if (layer === 'water') {
        upgradeWaterMesh(mesh);
        return true;
      }
      if (layer === 'roads') {
        upgradeRoadMesh(mesh, true);
        return true;
      }
      mesh.castShadow = layer === 'buildings';
      mesh.receiveShadow = true;
      const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
      const isSmoothTier = graphicsOptions.qualityTier === 'mobile';
      const mapCap = layer === 'terrain' ? ((isMobileHint || isSmoothTier) ? 512 : 1024) : ((isMobileHint || isSmoothTier) ? 256 : 512);
      const auxCap = 256;
      mats.forEach(m => {
        if (!m) return;
        applyMaterialTextureBudget(m, mapCap, auxCap);
        if (m.map) m.map.anisotropy = maxAniso;
        if (m.normalMap) m.normalMap.anisotropy = maxAniso;
        if (layer === 'terrain') {
          // Vá sụt lún bờ sông Thủ Thiêm tại biên z=1000 trên địa hình tiểu khu
          const tGeo = mesh.geometry;
          if (tGeo && tGeo.attributes && tGeo.attributes.position && !(tGeo.userData && tGeo.userData._ttShorePatched)) {
            mesh.updateWorldMatrix(true, false);
            const tPos = tGeo.attributes.position;
            const mat4 = mesh.matrixWorld;
            let changed = false;
            for (let vi = 0; vi < tPos.count; vi++) {
              _tmpV.fromBufferAttribute(tPos, vi).applyMatrix4(mat4);
              if (_tmpV.x >= 1100.0 && _tmpV.x <= 1385.0 && _tmpV.z >= 955.0 && _tmpV.z <= 1030.0) {
                const shoreX = 1136.0 - (_tmpV.z - 1000.0) * 0.46;
                if (_tmpV.x >= shoreX && _tmpV.y < 1.46) {
                  tPos.setY(vi, tPos.getY(vi) + (1.46 - _tmpV.y));
                  changed = true;
                }
              }
            }
            if (changed) {
              tPos.needsUpdate = true;
              tGeo.computeVertexNormals();
              tGeo.computeBoundingBox();
            }
            tGeo.userData = tGeo.userData || {};
            tGeo.userData._ttShorePatched = true;
          }
          m.roughness = 0.94;
          m.metalness = 0.0;
          m.envMapIntensity = 0.42;
        } else if (layer === 'roads') {
          m.polygonOffset = true;
          m.polygonOffsetFactor = -3;
          m.polygonOffsetUnits = -3;
          m.roughness = Math.max(m.roughness ?? 0.85, 0.85);
          m.envMapIntensity = 0.36;
          if (registerNightFn) registerNightFn(m, false);
        } else {
          const objName = (mesh.name || '').toUpperCase();
          const matName = (m.name || '').toUpperCase();
          const isRoof = objName.includes('ROOF') || matName.includes('ROOF') || matName.includes('SLAB') || matName.includes('TERRACOTTA');
          if (!isRoof && m.vertexColors) liftDarkVertexColorsIfAny(mesh.geometry);
          const lumInfo = computeMaterialLuminance(m, mesh.geometry);
          const isModern = isTowerOrGlassName(objName, matName);
          const isLod3Wall = !isRoof && (objName.includes('BLDG_') || matName.includes('MAT_WALL_'));
          const isLod3Roof = isRoof && (objName.includes('ROOF_') || matName.includes('MAT_ROOF_'));
          if (isLod3Roof) {
            const roofKey = matName.includes('TERRACOTTA') ? 'terracotta' : (matName.includes('METAL') ? 'metal' : 'concrete');
            const rp = sharedRoofPool[roofKey] || sharedRoofPool.concrete;
            ensureBoxUVsOnGeometry(mesh.geometry, roofKey === 'terracotta' ? 8.5 : 16.0, roofKey === 'terracotta' ? 8.5 : 16.0, false);
            m.map = rp.map;
            m.normalMap = rp.normalMap;
            m.roughnessMap = rp.roughnessMap;
            m.roughness = rp.roughness;
            m.metalness = rp.metalness;
            m.envMapIntensity = 0.65;
            if (m.color && roofKey === 'concrete') m.color.setHex(0x9ca6b2);
            m.needsUpdate = true;
          } else if (isLod3Wall && isModern) {
            upgradeMaterialToGlassCurtain(m, mesh.geometry, registerNightFn, true);
          } else if (isLod3Wall) {
            const arch = classifyBuildingArchetype(objName, matName);
            const wm = sharedWallMats[arch] || sharedWallMats.apartment;
            const cfgA = ARCH_METRICS[arch] || ARCH_METRICS.apartment;
            ensureBoxUVsOnGeometry(mesh.geometry, cfgA.w, cfgA.h, false);
            if (wm) {
              m.map = wm.map;
              m.normalMap = wm.normalMap;
              m.normalScale = new THREE.Vector2(0.88, 0.88);
              m.roughnessMap = wm.roughnessMap;
              if (wm.emissiveMap) {
                m.emissiveMap = wm.emissiveMap;
                m.emissive = new THREE.Color(0xffe0a8);
              }
            }
            if (m.color) {
              if (arch === 'apartment') m.color.setHex(0xaec0d1);
              else if (arch === 'shophouse') m.color.setHex(0xcbd5df);
              else if (arch === 'villa_colonial') m.color.setHex(0xe3d2b4);
              else m.color.setHex(0xc6d0db);
            }
            m.roughness = cfgA.rough;
            m.metalness = cfgA.metal;
            m.envMapIntensity = cfgA.env;
            m.needsUpdate = true;
            if (registerNightFn) registerNightFn(m, false);
          } else if (!isRoof && !m.map && (lumInfo.lum < 0.14 || isModern)) {
            upgradeMaterialToGlassCurtain(m, mesh.geometry, registerNightFn, true);
          } else if (isRoof && !m.map && lumInfo.lum < 0.14) {
            ensureBoxUVsOnGeometry(mesh.geometry, 16.0, 16.0, false);
            m.map = sharedRoofPool.concrete.map;
            m.normalMap = sharedRoofPool.concrete.normalMap;
            m.roughnessMap = sharedRoofPool.concrete.roughnessMap;
            if (m.color) m.color.setHex(0x8d959e);
            if (lumInfo.vtxLum < 0.14) m.vertexColors = false;
            m.roughness = 0.88;
            m.metalness = 0.05;
            m.envMapIntensity = 0.62;
            m.needsUpdate = true;
            if (registerNightFn) registerNightFn(m, false);
          } else if (!isRoof && m.map && isModern) {
            if (lumInfo.lum < 0.14) {
              if (m.color) m.color.setHex(0xe6f2fc);
              if (lumInfo.vtxLum < 0.14) m.vertexColors = false;
            } else if (m.color) {
              m.color.setHex(0xe6f2fc);
            }
            if (!m.emissiveMap) {
              const gk = loadHeroPbrPack('glass_curtain');
              m.emissiveMap = gk.emissiveMap;
              m.emissive = new THREE.Color(0xffe0a8);
            }
            m.metalness = Math.min(m.metalness ?? 0.16, 0.16);
            m.roughness = Math.min(m.roughness ?? 0.25, 0.26);
            m.envMapIntensity = Math.max(1.45, m.envMapIntensity || 0);
            m.needsUpdate = true;
            if (registerNightFn) registerNightFn(m, true);
          } else {
            if (!isRoof && !m.map && !m.normalMap) {
              ensureBoxUVsOnGeometry(mesh.geometry, 24.0, 22.0, false);
              const aptMat = sharedWallMats.apartment;
              if (aptMat) {
                m.map = aptMat.map;
                m.normalMap = aptMat.normalMap;
                m.roughnessMap = aptMat.roughnessMap;
                if (!m.emissiveMap && aptMat.emissiveMap) {
                  m.emissiveMap = aptMat.emissiveMap;
                  m.emissive = new THREE.Color(0xffe0a8);
                }
              }
              m.needsUpdate = true;
            }
            m.envMapIntensity = Math.max(m.envMapIntensity || 0, isModern ? 1.45 : 0.85);
            if (registerNightFn) registerNightFn(m, true);
          }
        }
      });
      return true;
    }

    // 8. Time-of-Day Sky, Water, PMREM & Night Emissive Sync (Luminous Tropical Saigon Palette)
    function updateEnvironment(minutes, dayFactor, sunElev, sunAzim, nightFactor, deferPmrem) {
      // Smooth golden-hour blend factor (peaks near low sun without turning horizon muddy brown)
      const goldenBlend = Math.max(0, Math.min(1, 1.0 - Math.abs(sunElev - 0.16) / 0.28)) * Math.max(0, Math.min(1, (sunElev + 0.14) / 0.18));
      const skyWeight = Math.pow(Math.max(0, Math.min(1, dayFactor)), 0.78);

      _cDayTop.copy(_topDay).lerp(_topGolden, goldenBlend);
      _cDayHor.copy(_horDay).lerp(_horGolden, goldenBlend);
      _cDayGnd.copy(_gndDay).lerp(_gndGolden, goldenBlend);

      _cTop.copy(_topNight).lerp(_cDayTop, skyWeight);
      _cHor.copy(_horNight).lerp(_cDayHor, skyWeight);
      _cGnd.copy(_gndNight).lerp(_cDayGnd, skyWeight);
      _cSun.copy(_sunDay).lerp(_sunGolden, goldenBlend);

      const sunU = 0.5 + Math.atan2(sunAzim * 0.85, 0.45) / (Math.PI * 2);
      const sunV = 0.5 - Math.asin(Math.max(0.05, Math.min(0.95, sunElev * 0.85 + 0.14))) / Math.PI;
      paintEquirectSky(
        '#' + _cTop.getHexString(),
        '#' + _cHor.getHexString(),
        '#' + _cGnd.getHexString(),
        '#' + _cSun.getHexString(),
        sunU,
        sunV,
        dayFactor > 0.03 ? dayFactor : 0.0,
        graphicsOptions.atmosphereSky
      );

      // Sync atmospheric fog & background harmoniously with the luminous horizon color
      if (scene.fog && scene.fog.color) {
        scene.fog.color.copy(_cHor).lerp(_cTop, dayFactor < 0.25 ? 0.36 : 0.18);
      }
      if (scene.background && scene.background.isColor) {
        scene.background.copy(_cHor);
      }

      skyShaderUniforms.uSkyTop.value.copy(_cTop);
      skyShaderUniforms.uSkyHor.value.copy(_cHor);
      skyShaderUniforms.uSkyGnd.value.copy(_cGnd);
      skyShaderUniforms.uSunDir.value.set(sunAzim, Math.max(-0.2, sunElev), 0.52).normalize();
      skyShaderUniforms.uDayFactor.value = dayFactor;
      skyShaderUniforms.uGoldenBlend.value = goldenBlend;
      skyShaderUniforms.uAtmosSky.value = graphicsOptions.atmosphereSky ? 1.0 : 0.0;

      cloudDome.visible = false;
      cloudMat.color.copy(_cHor).lerp(_cTop, (1.0 - dayFactor) * 0.65).lerp(_white, 0.48 * dayFactor);
      cloudMat.opacity = 0.0;

      // Tint Saigon River dynamically with sun phase
      _cDayTop.copy(_waterDay).lerp(_waterGolden, goldenBlend);
      sharedWaterMat.color.copy(_waterNight).lerp(_cDayTop, skyWeight);
      sharedWaterMat.envMapIntensity = 0.42 + dayFactor * 0.85;
      waterUniforms.uWaterSkyColor.value.copy(_cHor).lerp(_cTop, 0.42);
      waterUniforms.uWaterSunDir.value.set(sunAzim, Math.max(0.18, sunElev), 0.5).normalize();
      waterUniforms.uWaterDayFactor.value = dayFactor;

      lastDayFactor = dayFactor;
      const effNight = updateNightFactor(nightFactor);
      waterUniforms.uWaterNightFactor.value = effNight;
      skyShaderUniforms.uNightFactor.value = effNight;

      // Giữ thân nhà bê tông không xám bệt vào ban đêm, vẫn giữ kính cao ốc phản chiếu bầu trời đêm
      Object.keys(sharedWallMats).forEach(arch => {
        const cfg = ARCH_METRICS[arch];
        const wm = sharedWallMats[arch];
        if (!cfg || !wm) return;
        const nightEnvFloor = arch === 'modern_tower' ? 0.62 : 0.32;
        wm.envMapIntensity = cfg.env * (nightEnvFloor + (1.0 - nightEnvFloor) * skyWeight);
      });
      sharedRoofPool.concrete.envMapIntensity = 0.62 * (0.32 + 0.68 * skyWeight);
      sharedRoofPool.terracotta.envMapIntensity = 0.65 * (0.32 + 0.68 * skyWeight);
      sharedRoofPool.metal.envMapIntensity = 0.88 * (0.46 + 0.54 * skyWeight);

      if (!deferPmrem && (Math.abs(minutes - lastPmremMinutes) >= 24 || !envRT)) {
        lastPmremMinutes = minutes;
        rebuildPMREM();
      }
    }

    function getEffectiveNightFactor() {
      return computeEffectiveNightFactor(lastNightSlider, lastDayFactor);
    }

    function updateNightFactor(nightFactor) {
      lastNightSlider = nightFactor;
      const eff = computeEffectiveNightFactor(lastNightSlider, lastDayFactor);
      Object.values(sharedWallMats).forEach(m => {
        m.emissiveIntensity = eff * (m.userData.emiMax || 1.0);
      });
      sharedRoadMat.emissiveIntensity = eff * 0.010;
      sharedTrafficMarkingMat.emissiveIntensity = 0.03 + eff * 0.12;
      trafficNightUniform.value = eff;
      waterUniforms.uWaterNightFactor.value = eff;
      skyShaderUniforms.uNightFactor.value = eff;
      const beaconShow = !!graphicsOptions.atmosphereSky && eff > 0.12;
      nightBeaconGroup.visible = beaconShow;
      if (beaconShow) {
        const bAlpha = Math.max(0, Math.min(1, (eff - 0.12) / 0.88)) * 0.82;
        Object.values(beaconMats).forEach(bm => { bm.opacity = bAlpha; });
      }
      return eff;
    }

    // 8B. Real-Time Multimodal Traffic & Saigon Streetlight/Signal Network (GPU InstancedMesh + Distance-Adaptive Zero-GC Tick)
    const ASSET_VER = '20261215b';
    const cityLifeGroup = new THREE.Group();
    cityLifeGroup.name = 'SAIGON_CITY_LIFE_INSTANCED';
    scene.add(cityLifeGroup);

    const trafficPropsGroup = new THREE.Group();
    trafficPropsGroup.name = 'SAIGON_TRAFFIC_PROPS_INSTANCED';
    scene.add(trafficPropsGroup);

    function createTrafficProtoMaterial(isSignalMat) {
      const mat = new THREE.MeshStandardMaterial({
        name: isSignalMat ? 'STUDIO_TRAFFIC_SIGNAL_MAT' : 'STUDIO_TRAFFIC_VEHICLE_MAT',
        color: new THREE.Color(0xffffff),
        vertexColors: true,
        roughness: 0.44,
        metalness: 0.24,
        envMapIntensity: 0.85,
      });
      mat.onBeforeCompile = function (shader) {
        shader.uniforms.uTrfNight = trafficNightUniform;
        shader.uniforms.uTrfTime = trafficTimeUniform;
        shader.vertexShader = 'varying vec2 vTrfActorUv;\nvarying vec3 vTrfActorWorld;\n' + shader.vertexShader
          .replace('#include <uv_vertex>', '#include <uv_vertex>\n  vTrfActorUv = uv;')
          .replace(
            '#include <begin_vertex>',
            `#include <begin_vertex>
            vec4 _trfWPos = vec4(transformed, 1.0);
            #ifdef USE_INSTANCING
              _trfWPos = instanceMatrix * _trfWPos;
            #endif
            vTrfActorWorld = (modelMatrix * _trfWPos).xyz;`
          );
        const signalCode = isSignalMat
          ? `if (vTrfActorUv.x > 1.5) {
              float phaseOff = mod(floor(abs(vTrfActorWorld.x * 0.013 + vTrfActorWorld.z * 0.017)), 2.0) * 12.0;
              float cyc = mod(uTrfTime + phaseOff, 24.0);
              float lampBand = vTrfActorUv.y;
              float redOn = (cyc < 10.0 && lampBand < 0.36) ? 1.0 : 0.0;
              float yelOn = (cyc >= 10.0 && cyc < 13.0 && lampBand >= 0.36 && lampBand < 0.62) ? 1.0 : 0.0;
              float grnOn = (cyc >= 13.0 && lampBand >= 0.62) ? 1.0 : 0.0;
              vec3 sigCol = redOn * vec3(1.0, 0.14, 0.10) + yelOn * vec3(1.0, 0.78, 0.08) + grnOn * vec3(0.10, 0.96, 0.42);
              float litMask = max(redOn, max(yelOn, grnOn));
              diffuseColor.rgb = mix(vec3(0.12, 0.12, 0.14), sigCol, litMask);
              totalEmissiveRadiance += sigCol * (0.65 + 1.45 * uTrfNight) * litMask;
            } else if (vTrfActorUv.x > 0.5) {
              totalEmissiveRadiance += vec3(1.0, 0.86, 0.52) * (0.12 + 2.15 * uTrfNight);
            }`
          : `if (vTrfActorUv.x > 0.5) {
              totalEmissiveRadiance += diffuseColor.rgb * (0.18 + 1.75 * uTrfNight);
            }`;
        shader.fragmentShader = 'varying vec2 vTrfActorUv;\nvarying vec3 vTrfActorWorld;\nuniform float uTrfNight;\nuniform float uTrfTime;\n' + shader.fragmentShader.replace(
          '#include <emissivemap_fragment>',
          `#include <emissivemap_fragment>\n        ${signalCode}`
        );
      };
      mat.customProgramCacheKey = () => (isSignalMat ? 'hcmc-trf-sig-v1' : 'hcmc-trf-veh-v1');
      mat.userData = { isStudioShared: true };
      return mat;
    }

    const sharedTrafficActorMat = createTrafficProtoMaterial(false);
    const sharedTrafficSignalMat = createTrafficProtoMaterial(true);

    const cityLifeState = {
      ready: false,
      roadActors: [],
      metroActors: [],
      boatActors: [],
      planeActors: [],
      wakeInst: null,
      dummy: new THREE.Object3D(),
      posVec: new THREE.Vector3(),
      dirVec: new THREE.Vector3(),
      accumDt: 0,
      protoGeos: {},
      propsData: null,
      propsInsts: { single: null, double: null, signal: null },
      lastPropCamX: 1e9,
      lastPropCamZ: 1e9,
    };

    function buildPolylineRunner(rawPts) {
      const cum = [0];
      let total = 0;
      for (let i = 1; i < rawPts.length; i++) {
        const dx = rawPts[i][0] - rawPts[i - 1][0];
        const dy = rawPts[i][1] - rawPts[i - 1][1];
        const dz = rawPts[i][2] - rawPts[i - 1][2];
        total += Math.hypot(dx, dy, dz);
        cum.push(total);
      }
      return { pts: rawPts, cum, total };
    }

    function samplePolyline(runner, dist, outPos, outDir) {
      const d = ((dist % runner.total) + runner.total) % runner.total;
      const pts = runner.pts;
      const cum = runner.cum;
      let seg = 0;
      while (seg < cum.length - 2 && cum[seg + 1] < d) seg++;
      const segLen = Math.max(0.01, cum[seg + 1] - cum[seg]);
      const t = (d - cum[seg]) / segLen;
      const a = pts[seg], b = pts[seg + 1];
      outPos.set(
        a[0] + (b[0] - a[0]) * t,
        a[1] + (b[1] - a[1]) * t,
        a[2] + (b[2] - a[2]) * t
      );
      outDir.set(b[0] - a[0], b[1] - a[1], b[2] - a[2]).normalize();
    }

    function refreshNearbyTrafficProps(camTargetPos, force, camDist, isInteracting) {
      const showProps = !!graphicsOptions.trafficDetail && (typeof camDist !== 'number' || camDist < 4200);
      trafficPropsGroup.visible = showProps;
      if (!cityLifeState.propsData || !showProps) return;
      if (isInteracting && !force) return;
      const tx = camTargetPos ? camTargetPos.x : 450;
      const tz = camTargetPos ? camTargetPos.z : 250;
      if (!force && Math.hypot(tx - cityLifeState.lastPropCamX, tz - cityLifeState.lastPropCamZ) < 180) return;
      cityLifeState.lastPropCamX = tx;
      cityLifeState.lastPropCamZ = tz;

      const rad = isMobileHint ? 1150 : 1850;
      const radSq = rad * rad;
      const dummy = cityLifeState.dummy;
      const buckets = [
        { list: cityLifeState.propsData.single, inst: cityLifeState.propsInsts.single, max: 450 },
        { list: cityLifeState.propsData.double, inst: cityLifeState.propsInsts.double, max: 500 },
        { list: cityLifeState.propsData.signal, inst: cityLifeState.propsInsts.signal, max: 260 },
      ];
      buckets.forEach(bk => {
        if (!bk.inst || !bk.list) return;
        const near = [];
        for (let i = 0; i < bk.list.length; i++) {
          const item = bk.list[i];
          const dx = item.x - tx;
          const dz = item.z - tz;
          const d2 = dx * dx + dz * dz;
          if (d2 <= radSq) near.push({ item, d2 });
        }
        near.sort((a, b) => a.d2 - b.d2);
        const cnt = Math.min(bk.max, near.length);
        for (let i = 0; i < cnt; i++) {
          const it = near[i].item;
          dummy.position.set(it.x, it.y, it.z);
          dummy.rotation.set(0, it.rotY, 0);
          dummy.scale.set(1, 1, 1);
          dummy.updateMatrix();
          bk.inst.setMatrixAt(i, dummy.matrix);
        }
        bk.inst.count = cnt;
        bk.inst.instanceMatrix.needsUpdate = true;
      });
    }

    function updateCityLifeMatrices(dt, camDist, isInteracting) {
      if (!cityLifeState.ready || !cityLifeGroup.visible) return;
      cityLifeState.accumDt += dt;
      let minStep = camDist > 5200 ? 0.14 : (camDist > 2400 ? 0.05 : 0.033);
      if (isInteracting) minStep = Math.max(minStep, 0.065);
      if (minStep > 0 && cityLifeState.accumDt < minStep) return;
      const stepDt = cityLifeState.accumDt;
      cityLifeState.accumDt = 0;

      const dummy = cityLifeState.dummy;
      const pos = cityLifeState.posVec;
      const dir = cityLifeState.dirVec;

      const showCars = camDist < 5800;
      for (let g = 0; g < cityLifeState.roadActors.length; g++) {
        const grp = cityLifeState.roadActors[g];
        grp.inst.visible = showCars;
        if (!showCars) continue;
        for (let i = 0; i < grp.list.length; i++) {
          const a = grp.list[i];
          a.dist += a.speed * a.dirSign * stepDt;
          samplePolyline(a.runner, a.dist, pos, dir);
          if (a.dirSign < 0) dir.negate();
          const hLen = Math.hypot(dir.x, dir.z) || 1.0;
          const rx = -dir.z / hLen, rz = dir.x / hLen;
          const yaw = Math.atan2(dir.x, dir.z);
          const pitch = Math.asin(Math.max(-0.22, Math.min(0.22, dir.y)));
          dummy.position.set(pos.x + rx * a.laneOffset, pos.y + a.yOff, pos.z + rz * a.laneOffset);
          dummy.rotation.set(-pitch, yaw, 0, 'YXZ');
          dummy.scale.set(a.scale, a.scale, a.scale);
          dummy.updateMatrix();
          grp.inst.setMatrixAt(i, dummy.matrix);
        }
        grp.inst.instanceMatrix.needsUpdate = true;
      }

      for (let g = 0; g < cityLifeState.metroActors.length; g++) {
        const grp = cityLifeState.metroActors[g];
        for (let i = 0; i < grp.list.length; i++) {
          const a = grp.list[i];
          a.dist += a.speed * a.dirSign * stepDt;
          samplePolyline(a.runner, a.dist, pos, dir);
          if (a.dirSign < 0) dir.negate();
          const hLen = Math.hypot(dir.x, dir.z) || 1.0;
          const rx = -dir.z / hLen, rz = dir.x / hLen;
          const yaw = Math.atan2(dir.x, dir.z);
          const pitch = Math.asin(Math.max(-0.22, Math.min(0.22, dir.y)));
          dummy.position.set(pos.x + rx * a.laneOffset, pos.y - 0.15, pos.z + rz * a.laneOffset);
          dummy.rotation.set(-pitch, yaw, 0, 'YXZ');
          dummy.scale.set(1, 1, 1);
          dummy.updateMatrix();
          grp.inst.setMatrixAt(i, dummy.matrix);
        }
        grp.inst.instanceMatrix.needsUpdate = true;
      }

      let wakeOffset = 0;
      for (let g = 0; g < cityLifeState.boatActors.length; g++) {
        const grp = cityLifeState.boatActors[g];
        for (let i = 0; i < grp.list.length; i++) {
          const b = grp.list[i];
          b.dist += b.speed * b.dirSign * stepDt;
          samplePolyline(b.runner, b.dist, pos, dir);
          if (b.dirSign < 0) dir.negate();
          const yaw = Math.atan2(dir.x, dir.z);
          dummy.position.set(pos.x, pos.y + 0.05, pos.z);
          dummy.rotation.set(0, yaw, 0);
          dummy.scale.set(1, 1, 1);
          dummy.updateMatrix();
          grp.inst.setMatrixAt(i, dummy.matrix);

          if (cityLifeState.wakeInst) {
            dummy.position.set(pos.x - dir.x * 16.0, pos.y + 0.12, pos.z - dir.z * 16.0);
            dummy.rotation.set(-Math.PI * 0.5, 0, yaw);
            dummy.scale.set(1, 1, 1);
            dummy.updateMatrix();
            cityLifeState.wakeInst.setMatrixAt(wakeOffset++, dummy.matrix);
          }
        }
        grp.inst.instanceMatrix.needsUpdate = true;
      }
      if (cityLifeState.wakeInst) cityLifeState.wakeInst.instanceMatrix.needsUpdate = true;

      for (let g = 0; g < cityLifeState.planeActors.length; g++) {
        const grp = cityLifeState.planeActors[g];
        for (let i = 0; i < grp.list.length; i++) {
          const pl = grp.list[i];
          pl.dist += pl.speed * stepDt;
          samplePolyline(pl.runner, pl.dist, pos, dir);
          const yaw = Math.atan2(dir.x, dir.z);
          const pitch = Math.asin(Math.max(-0.35, Math.min(0.35, dir.y)));
          dummy.position.copy(pos);
          dummy.rotation.set(-pitch, yaw, 0, 'YXZ');
          dummy.scale.set(0.85, 0.85, 0.85);
          dummy.updateMatrix();
          grp.inst.setMatrixAt(i, dummy.matrix);
        }
        grp.inst.instanceMatrix.needsUpdate = true;
      }
    }

    function tryInitializeTrafficSystem() {
      const geos = cityLifeState.protoGeos;
      const cData = cityLifeState._corridorData;
      if (!cData || !geos.ready || cityLifeState.ready) return;

      const roadRunners = (cData.roads || [])
        .filter(r => r.pts && r.pts.length >= 2)
        .map(r => ({ runner: buildPolylineRunner(r.pts), widthM: r.width_m || 12, oneway: Boolean(r.oneway) }))
        .filter(r => r.runner.total > 80);
      const metroRunners = (cData.metro_lines || [])
        .filter(m => m.pts && m.pts.length >= 2)
        .map(m => buildPolylineRunner(m.pts))
        .filter(r => r.total > 200);
      const riverRunners = (cData.river_lanes || [])
        .filter(r => r.pts && r.pts.length >= 2)
        .map(r => buildPolylineRunner(r.pts))
        .filter(r => r.total > 120);
      const airRunners = (cData.airport_lanes || [])
        .filter(r => r.pts && r.pts.length >= 2)
        .map(r => buildPolylineRunner(r.pts))
        .filter(r => r.total > 500);

      const motoBuckets = [[], [], [], []];
      const busBuckets = [[], [], []];
      const taxiBuckets = [[], [], []];
      const densityScale = isMobileHint ? 0.36 : 1.0;

      roadRunners.forEach((item, rIdx) => {
        const { runner, widthM, oneway } = item;
        const lenKm = runner.total / 1000.0;
        const nMoto = Math.max(1, Math.min(6, Math.round(lenKm * 1.4 * densityScale)));
        const nTaxi = Math.max(1, Math.min(4, Math.round(lenKm * 0.9 * densityScale)));
        const nBus = widthM >= 14.0 ? Math.max(1, Math.min(2, Math.round(lenKm * 0.45 * densityScale))) : 0;

        for (let k = 0; k < nMoto; k++) {
          motoBuckets[(rIdx + k) % 4].push({
            runner,
            dist: (k / nMoto) * runner.total + rIdx * 23.1,
            speed: 8.5 + ((rIdx + k) % 4) * 1.4,
            dirSign: oneway ? 1 : (k % 2 === 0 ? 1 : -1),
            laneOffset: oneway
              ? (Math.min(4.0, Math.max(1.2, widthM * 0.24)) + (k % 2) * 0.55)
              : (Math.max(1.8, Math.min(widthM * 0.34, 4.4)) + (k % 2) * 0.55),
            yOff: 0.0,
            scale: 1.05,
          });
        }
        for (let k = 0; k < nTaxi; k++) {
          taxiBuckets[(rIdx * 2 + k) % 3].push({
            runner,
            dist: (k / nTaxi) * runner.total + rIdx * 47.7,
            speed: 10.5 + ((rIdx + k) % 4) * 1.7,
            dirSign: oneway ? 1 : (k % 2 === 0 ? 1 : -1),
            laneOffset: oneway
              ? (((k % 2 === 0) ? -1.0 : 0.2) * Math.min(2.2, widthM * 0.16))
              : Math.max(1.3, Math.min(widthM * 0.20, 2.8)),
            yOff: 0.0,
            scale: 1.0,
          });
        }
        for (let k = 0; k < nBus; k++) {
          const bKind = (rIdx + k) % 7 === 0 ? 1 : ((rIdx + k) % 3 === 0 ? 2 : 0);
          busBuckets[bKind].push({
            runner,
            dist: (k / Math.max(1, nBus)) * runner.total + rIdx * 81.3,
            speed: 8.2 + (k % 2) * 1.5,
            dirSign: oneway ? 1 : (k % 2 === 0 ? 1 : -1),
            laneOffset: oneway
              ? Math.min(2.6, widthM * 0.14)
              : Math.max(1.7, Math.min(widthM * 0.24, 3.4)),
            yOff: 0.0,
            scale: 1.0,
          });
        }
      });

      const addActorGroup = (targetArr, geoKey, list) => {
        const g = geos.map[geoKey];
        if (!g || !list.length) return;
        const inst = new THREE.InstancedMesh(g, sharedTrafficActorMat, list.length);
        inst.frustumCulled = false;
        inst.castShadow = false;
        inst.receiveShadow = false;
        cityLifeGroup.add(inst);
        targetArr.push({ inst, list });
      };

      ['PROTO_MOTO_0', 'PROTO_MOTO_1', 'PROTO_MOTO_2', 'PROTO_MOTO_3'].forEach((k, i) => addActorGroup(cityLifeState.roadActors, k, motoBuckets[i]));
      ['PROTO_BUS_VINBUS', 'PROTO_BUS_DOUBLE', 'PROTO_BUS_SAMCO'].forEach((k, i) => addActorGroup(cityLifeState.roadActors, k, busBuckets[i]));
      ['PROTO_TAXI_VINASUN', 'PROTO_TAXI_XANHSM', 'PROTO_TAXI_MAILINH'].forEach((k, i) => addActorGroup(cityLifeState.roadActors, k, taxiBuckets[i]));

      const metroList = [];
      metroRunners.forEach((runner, mIdx) => {
        const nTrains = isMobileHint ? 4 : 6;
        for (let k = 0; k < nTrains; k++) {
          metroList.push({
            runner,
            dist: (k / nTrains) * runner.total + mIdx * 120.0,
            speed: 17.5,
            dirSign: k % 2 === 0 ? 1 : -1,
            laneOffset: 1.75,
          });
        }
      });
      addActorGroup(cityLifeState.metroActors, 'PROTO_METRO_TRAIN_3CAR', metroList);

      const boatBuckets = [[], [], []];
      let totalBoats = 0;
      riverRunners.forEach((runner, lIdx) => {
        const nB = lIdx < 2 ? 4 : 2;
        for (let k = 0; k < nB; k++) {
          const bk = (lIdx + k) % 3;
          boatBuckets[bk].push({
            runner,
            dist: (k / nB) * runner.total + lIdx * 165.0,
            speed: bk === 2 ? 4.8 : 7.2,
            dirSign: (lIdx + k) % 2 === 0 ? 1 : -1,
          });
          totalBoats++;
        }
      });
      ['PROTO_BOAT_WATERBUS', 'PROTO_BOAT_CRUISE', 'PROTO_BOAT_BARGE'].forEach((k, i) => addActorGroup(cityLifeState.boatActors, k, boatBuckets[i]));
      if (totalBoats > 0) {
        const wakeGeo = new THREE.PlaneGeometry(7.2, 22.0);
        const wakeMat = new THREE.MeshBasicMaterial({
          color: 0xe2f1f8,
          transparent: true,
          opacity: 0.28,
          depthWrite: false,
          polygonOffset: true,
          polygonOffsetFactor: -4,
        });
        cityLifeState.wakeInst = new THREE.InstancedMesh(wakeGeo, wakeMat, totalBoats);
        cityLifeState.wakeInst.frustumCulled = false;
        cityLifeGroup.add(cityLifeState.wakeInst);
      }

      const planeList = [];
      airRunners.forEach((runner, aIdx) => {
        planeList.push({ runner, dist: aIdx * 950.0, speed: 34.0 });
      });
      addActorGroup(cityLifeState.planeActors, 'PROTO_AIRCRAFT_A321', planeList);

      const createPropPool = (geoKey, mat, maxCnt) => {
        const g = geos.map[geoKey];
        if (!g) return null;
        const inst = new THREE.InstancedMesh(g, mat, maxCnt);
        inst.frustumCulled = false;
        inst.castShadow = false;
        inst.receiveShadow = false;
        inst.count = 0;
        trafficPropsGroup.add(inst);
        return inst;
      };
      cityLifeState.propsInsts.single = createPropPool('PROTO_LIGHT_SINGLE', sharedTrafficActorMat, 450);
      cityLifeState.propsInsts.double = createPropPool('PROTO_LIGHT_DOUBLE', sharedTrafficActorMat, 500);
      cityLifeState.propsInsts.signal = createPropPool('PROTO_TRAFFIC_SIGNAL', sharedTrafficSignalMat, 260);
      refreshNearbyTrafficProps(null, true, 1200);

      cityLifeState.ready = true;
      updateCityLifeMatrices(0.016, 1200);
    }

    if (gltfLoader) {
      gltfLoader.load(
        './assets/archetypes/saigon_traffic_prototypes.glb?v=' + ASSET_VER,
        gltf => {
          const map = {};
          gltf.scene.traverse(obj => {
            if (obj.isMesh && obj.geometry) {
              const nm = (obj.name || (obj.parent && obj.parent.name) || '').toUpperCase();
              if (nm.startsWith('PROTO_')) {
                map[nm] = obj.geometry;
              }
            }
          });
          cityLifeState.protoGeos = { ready: Object.keys(map).length > 0, map };
          tryInitializeTrafficSystem();
        },
        undefined,
        () => {}
      );
    }

    if (typeof fetch === 'function') {
      fetch('./assets/traffic/traffic_props_instances.bin?v=' + ASSET_VER)
        .then(r => (r.ok ? r.arrayBuffer() : null))
        .then(buf => {
          if (!buf || buf.byteLength < 16) return;
          const dv = new DataView(buf);
          const cnt = dv.getUint32(12, true);
          if (!cnt || buf.byteLength < 16 + cnt * 20) return;
          const single = [], dbl = [], signal = [];
          for (let i = 0; i < cnt; i++) {
            const off = 16 + i * 20;
            const x = dv.getFloat32(off, true);
            const y = dv.getFloat32(off + 4, true);
            const z = dv.getFloat32(off + 8, true);
            const rotY = dv.getFloat32(off + 12, true);
            const packed = dv.getUint32(off + 16, true);
            const kind = packed & 0xff;
            if (kind === 1) dbl.push({ x, y, z, rotY });
            else if (kind === 2) signal.push({ x, y, z, rotY });
            else single.push({ x, y, z, rotY });
          }
          cityLifeState.propsData = { single, double: dbl, signal };
          refreshNearbyTrafficProps(null, true, 1200);
        })
        .catch(() => {});

      fetch('./assets/gis/city_life_corridors.json?v=' + ASSET_VER)
        .then(r => (r.ok ? r.json() : null))
        .then(data => {
          if (!data || !Array.isArray(data.roads)) return;
          cityLifeState._corridorData = data;
          tryInitializeTrafficSystem();
        })
        .catch(() => {});
    }

    // 9. Ultra-HD Live Satellite Pyramid Manager (4K 4096x4096 @ 0.49 m/px for near tiles & 2K z19 @ 0.24 m/px for microblocks)
    const UTM48_E0 = 685767.1778;
    const UTM48_N0 = 1192147.2523;
    const WGS84_A = 6378137.0;
    const WGS84_F = 1.0 / 298.257223563;
    const WGS84_E2 = WGS84_F * (2.0 - WGS84_F);
    const WGS84_EP2 = WGS84_E2 / (1.0 - WGS84_E2);
    const WGS84_E1 = (1.0 - Math.sqrt(1.0 - WGS84_E2)) / (1.0 + Math.sqrt(1.0 - WGS84_E2));
    const UTM_K0 = 0.9996;
    const UTM48_LON0 = 105.0 * Math.PI / 180.0;

    function utm48ToWgs84(xLocal, zLocal) {
      const E = UTM48_E0 + xLocal;
      const Nn = UTM48_N0 - zLocal;
      const x = E - 500000.0;
      const M = Nn / UTM_K0;
      const mu = M / (WGS84_A * (1.0 - WGS84_E2 * 0.25 - 3.0 * WGS84_E2 * WGS84_E2 / 64.0 - 5.0 * Math.pow(WGS84_E2, 3) / 256.0));
      const phi1 =
        mu +
        (1.5 * WGS84_E1 - 27.0 * Math.pow(WGS84_E1, 3) / 32.0) * Math.sin(2.0 * mu) +
        (21.0 * WGS84_E1 * WGS84_E1 / 16.0 - 55.0 * Math.pow(WGS84_E1, 4) / 32.0) * Math.sin(4.0 * mu) +
        (151.0 * Math.pow(WGS84_E1, 3) / 96.0) * Math.sin(6.0 * mu) +
        (1097.0 * Math.pow(WGS84_E1, 4) / 512.0) * Math.sin(8.0 * mu);
      const s1 = Math.sin(phi1), c1 = Math.cos(phi1), t1 = Math.tan(phi1);
      const N1 = WGS84_A / Math.sqrt(1.0 - WGS84_E2 * s1 * s1);
      const T1 = t1 * t1;
      const C1 = WGS84_EP2 * c1 * c1;
      const R1 = WGS84_A * (1.0 - WGS84_E2) / Math.pow(1.0 - WGS84_E2 * s1 * s1, 1.5);
      const D = x / (N1 * UTM_K0);
      const latRad = phi1 - (N1 * t1 / R1) * (
        0.5 * D * D -
        (5.0 + 3.0 * T1 + 10.0 * C1 - 4.0 * C1 * C1 - 9.0 * WGS84_EP2) * Math.pow(D, 4) / 24.0 +
        (61.0 + 90.0 * T1 + 298.0 * C1 + 45.0 * T1 * T1 - 252.0 * WGS84_EP2 - 3.0 * C1 * C1) * Math.pow(D, 6) / 720.0
      );
      const lonRad = UTM48_LON0 + (
        D -
        (1.0 + 2.0 * T1 + C1) * Math.pow(D, 3) / 6.0 +
        (5.0 - 2.0 * C1 + 28.0 * T1 - 3.0 * C1 * C1 + 8.0 * WGS84_EP2 + 24.0 * T1 * T1) * Math.pow(D, 5) / 120.0
      ) / c1;
      return { lat: latRad * 180.0 / Math.PI, lon: lonRad * 180.0 / Math.PI };
    }

    function webMercatorPx(latDeg, lonDeg, z) {
      const sinLat = Math.max(-0.9999, Math.min(0.9999, Math.sin(latDeg * Math.PI / 180.0)));
      const worldSize = 256.0 * Math.pow(2.0, z);
      const x = ((lonDeg + 180.0) / 360.0) * worldSize;
      const y = (0.5 - Math.log((1.0 + sinLat) / (1.0 - sinLat)) / (4.0 * Math.PI)) * worldSize;
      return { x, y };
    }

    const ultraSatState = {
      enabled: true,
      provider: 'esri',
      entries: new Map(),
      activeJobs: 0,
      maxConcurrentJobs: 2,
      subtileCache: new Map(),
      queue: [],
      queuedKeys: new Set(),
      maxSubtilesConcurrent: 8,
    };

    function fetchSatSubtile(provider, z, tx, ty) {
      const ck = provider + ':' + z + ':' + tx + ':' + ty;
      if (ultraSatState.subtileCache.has(ck)) return ultraSatState.subtileCache.get(ck);
      const prom = new Promise(resolve => {
        const sub = (tx + ty) & 3;
        const primaryUrl = provider === 'esri'
          ? ('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/' + z + '/' + ty + '/' + tx)
          : ('https://mt' + sub + '.google.com/vt/lyrs=s&x=' + tx + '&y=' + ty + '&z=' + z);
        const fallbackUrl = provider === 'esri'
          ? ('https://mt' + sub + '.google.com/vt/lyrs=s&x=' + tx + '&y=' + ty + '&z=' + z)
          : ('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/' + z + '/' + ty + '/' + tx);

        function tryLoad(url, allowFallback) {
          const img = new Image();
          img.crossOrigin = 'anonymous';
          img.onload = () => resolve(img);
          img.onerror = () => {
            if (allowFallback) tryLoad(fallbackUrl, false);
            else resolve(null);
          };
          img.src = url;
        }
        tryLoad(primaryUrl, provider !== 'esri');
      });
      if (ultraSatState.subtileCache.size > 90) {
        const firstKey = ultraSatState.subtileCache.keys().next().value;
        ultraSatState.subtileCache.delete(firstKey);
      }
      ultraSatState.subtileCache.set(ck, prom);
      return prom;
    }

    function applyTexToTerrainMeshes(meshes, tex, specLevel) {
      if (!meshes || !meshes.length || !tex) return;
      for (let i = 0; i < meshes.length; i++) {
        const mesh = meshes[i];
        const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
        mats.forEach(m => {
          if (!m) return;
          m.userData = m.userData || {};
          if (!m.userData._origSatMap && m.map && m.map !== tex && !(m.map.userData && m.map.userData._isUltraSat)) {
            m.userData._origSatMap = m.map;
          }
          m.map = tex;
          if (m.color) m.color.setHex(0xffffff);
          m.roughness = 0.94;
          m.metalness = 0.0;
          m.userData._ultraSatLevel = specLevel;
          m.needsUpdate = true;
        });
      }
    }

    function restoreOrigSatOnEntry(entry) {
      if (!entry) return;
      if (entry.meshes) {
        for (let i = 0; i < entry.meshes.length; i++) {
          const mesh = entry.meshes[i];
          const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
          mats.forEach(m => {
            if (!m || !m.userData || !m.userData._origSatMap) return;
            m.map = m.userData._origSatMap;
            m.userData._ultraSatLevel = 0;
            m.needsUpdate = true;
          });
        }
      }
      if (entry.tex) {
        entry.tex.dispose();
        entry.tex = null;
      }
    }

    function releaseUltraHdSat(key) {
      if (!key) return;
      const entry = ultraSatState.entries.get(key);
      if (entry) {
        entry.aborted = true;
        restoreOrigSatOnEntry(entry);
        ultraSatState.entries.delete(key);
      }
      Array.from(ultraSatState.queuedKeys).forEach(t => {
        if (t.startsWith(key + '@')) ultraSatState.queuedKeys.delete(t);
      });
    }

    function runNextUltraSatJob() {
      while (ultraSatState.activeJobs < ultraSatState.maxConcurrentJobs && ultraSatState.queue.length > 0 && ultraSatState.enabled) {
        const job = ultraSatState.queue.shift();
        if (job.tag) ultraSatState.queuedKeys.delete(job.tag);
        const existing = ultraSatState.entries.get(job.key);
        if (existing && existing.provider === ultraSatState.provider && existing.z >= job.z && existing.res >= job.res && existing.tex) {
          existing.lastUsed = performance.now();
          continue;
        }
        ultraSatState.activeJobs++;
        buildUltraSatForJob(job).finally(() => {
          ultraSatState.activeJobs = Math.max(0, ultraSatState.activeJobs - 1);
          runNextUltraSatJob();
        });
      }
    }

    function findOrigSatMap(meshes) {
      if (!meshes) return null;
      for (let i = 0; i < meshes.length; i++) {
        const mesh = meshes[i];
        const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
        for (let j = 0; j < mats.length; j++) {
          const m = mats[j];
          if (!m) continue;
          const orig = (m.userData && m.userData._origSatMap) ? m.userData._origSatMap : m.map;
          if (orig && orig.image) return orig;
        }
      }
      return null;
    }

    const cloudSampleCanvas = document.createElement('canvas');
    cloudSampleCanvas.width = 16;
    cloudSampleCanvas.height = 16;
    const cloudSampleCtx = cloudSampleCanvas.getContext('2d', { willReadFrequently: true });

    const cloudInpaintCanvas = document.createElement('canvas');
    cloudInpaintCanvas.width = 64;
    cloudInpaintCanvas.height = 64;
    const cloudInpaintCtx = cloudInpaintCanvas.getContext('2d', { willReadFrequently: true });

    async function buildUltraSatForJob(job) {
      const { key, kind, bounds, z, res, meshes, isStillActiveFn } = job;
      if (!ultraSatState.enabled || !bounds || !meshes || !meshes.length) return;
      const provider = ultraSatState.provider;
      const geoNW = utm48ToWgs84(bounds.x_min, bounds.z_min);
      const geoNE = utm48ToWgs84(bounds.x_max, bounds.z_min);
      const geoSW = utm48ToWgs84(bounds.x_min, bounds.z_max);
      const mNW = webMercatorPx(geoNW.lat, geoNW.lon, z);
      const mNE = webMercatorPx(geoNE.lat, geoNE.lon, z);
      const mSW = webMercatorPx(geoSW.lat, geoSW.lon, z);

      const maxTileIdx = (1 << z) - 1;
      const minX = Math.max(0, Math.floor(Math.min(mNW.x, mNE.x, mSW.x) / 256.0));
      const maxX = Math.min(maxTileIdx, Math.floor(Math.max(mNW.x, mNE.x, mSW.x) / 256.0));
      const minY = Math.max(0, Math.floor(Math.min(mNW.y, mNE.y, mSW.y) / 256.0));
      const maxY = Math.min(maxTileIdx, Math.floor(Math.max(mNW.y, mNE.y, mSW.y) / 256.0));

      const coords = [];
      for (let ty = minY; ty <= maxY; ty++) {
        for (let tx = minX; tx <= maxX; tx++) {
          coords.push({ tx, ty });
        }
      }
      if (!coords.length || coords.length > 280) return;

      const imgs = [];
      for (let i = 0; i < coords.length; i += ultraSatState.maxSubtilesConcurrent) {
        if (!ultraSatState.enabled || (isStillActiveFn && !isStillActiveFn())) return;
        const batch = coords.slice(i, i + ultraSatState.maxSubtilesConcurrent);
        const batchImgs = await Promise.all(batch.map(c => fetchSatSubtile(provider, z, c.tx, c.ty)));
        for (let b = 0; b < batch.length; b++) {
          imgs.push({ tx: batch[b].tx, ty: batch[b].ty, img: batchImgs[b] });
        }
      }

      if (!ultraSatState.enabled || (isStillActiveFn && !isStillActiveFn())) return;
      const validImgs = imgs.filter(it => Boolean(it.img));
      if (!validImgs.length) return;

      const C = res;
      const vXx = mNE.x - mNW.x, vXy = mNE.y - mNW.y;
      const vYx = mSW.x - mNW.x, vYy = mSW.y - mNW.y;
      const det = vXx * vYy - vYx * vXy;
      if (Math.abs(det) < 1e-6) return;
      const a = (C * vYy) / det;
      const b = (-C * vXy) / det;
      const c = (-C * vYx) / det;
      const d = (C * vXx) / det;
      const e = -(a * mNW.x + c * mNW.y);
      const f = -(b * mNW.x + d * mNW.y);

      const canvas = document.createElement('canvas');
      canvas.width = C;
      canvas.height = C;
      const ctx = canvas.getContext('2d');
      ctx.fillStyle = '#253129';
      ctx.fillRect(0, 0, C, C);
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      if ('filter' in ctx) {
        ctx.filter = provider === 'esri' ? 'brightness(1.22) contrast(1.06) saturate(1.10)' : 'contrast(1.06) saturate(1.08)';
      }

      const origMap = findOrigSatMap(meshes);
      const origImg = origMap && origMap.image ? origMap.image : null;
      const isTsnCloudZone = (bounds.x_max >= -6500 && bounds.x_min <= -1000 && bounds.z_max >= -6500 && bounds.z_min <= -1500);
      const canPatchFromOrig = Boolean(
        !isTsnCloudZone && origImg && (
          origImg instanceof HTMLImageElement ||
          origImg instanceof HTMLCanvasElement ||
          (typeof ImageBitmap !== 'undefined' && origImg instanceof ImageBitmap) ||
          (typeof OffscreenCanvas !== 'undefined' && origImg instanceof OffscreenCanvas)
        )
      );
      let cloudMaskCanvas = null;
      let cloudMaskCtx = null;

      ctx.save();
      ctx.setTransform(a, b, c, d, e, f);
      for (let i = 0; i < validImgs.length; i++) {
        const it = validImgs[i];
        try {
          ctx.drawImage(it.img, it.tx * 256.0 - 0.35, it.ty * 256.0 - 0.35, 256.7, 256.7);
          if (canPatchFromOrig && cloudSampleCtx) {
            cloudSampleCtx.clearRect(0, 0, 16, 16);
            cloudSampleCtx.drawImage(it.img, 0, 0, 16, 16);
            const sData = cloudSampleCtx.getImageData(0, 0, 16, 16).data;
            const rawCloud = new Uint8Array(256);
            for (let p = 0; p < 256; p++) {
              const p4 = p * 4;
              const r = sData[p4], g = sData[p4 + 1], bl = sData[p4 + 2];
              const maxC = r > g ? (r > bl ? r : bl) : (g > bl ? g : bl);
              const minC = r < g ? (r < bl ? r : bl) : (g < bl ? g : bl);
              if ((r + g + bl) > 576 && minC > 175 && (maxC - minC) < 28) {
                rawCloud[p] = 1;
              }
            }
            const cloudCore = new Uint8Array(256);
            let cloudCoreCount = 0;
            for (let gy = 0; gy < 16; gy++) {
              for (let gx = 0; gx < 16; gx++) {
                const idx = gy * 16 + gx;
                if (!rawCloud[idx]) continue;
                let nbs = 0;
                for (let dy = -1; dy <= 1; dy++) {
                  const ny = gy + dy;
                  if (ny < 0 || ny >= 16) continue;
                  for (let dx = -1; dx <= 1; dx++) {
                    if (dx === 0 && dy === 0) continue;
                    const nx = gx + dx;
                    if (nx >= 0 && nx < 16 && rawCloud[ny * 16 + nx]) nbs++;
                  }
                }
                if (nbs >= 2) {
                  cloudCore[idx] = 1;
                  cloudCoreCount++;
                }
              }
            }
            if ((cloudCoreCount / 256.0) > 0.04) {
              if (!cloudMaskCanvas) {
                cloudMaskCanvas = document.createElement('canvas');
                cloudMaskCanvas.width = 512;
                cloudMaskCanvas.height = 512;
                cloudMaskCtx = cloudMaskCanvas.getContext('2d');
                cloudMaskCtx.imageSmoothingEnabled = true;
                cloudMaskCtx.imageSmoothingQuality = 'high';
                const ms = 512 / C;
                cloudMaskCtx.setTransform(a * ms, b * ms, c * ms, d * ms, e * ms, f * ms);
              }
              const tileMaskC = document.createElement('canvas');
              tileMaskC.width = 16;
              tileMaskC.height = 16;
              const tmCtx = tileMaskC.getContext('2d');
              const tmImg = tmCtx.createImageData(16, 16);
              for (let gy = 0; gy < 16; gy++) {
                for (let gx = 0; gx < 16; gx++) {
                  const idx = gy * 16 + gx;
                  let alpha = 0;
                  if (cloudCore[idx]) {
                    alpha = 255;
                  } else {
                    let minDist = 99;
                    for (let dy = -2; dy <= 2; dy++) {
                      const ny = gy + dy;
                      if (ny < 0 || ny >= 16) continue;
                      for (let dx = -2; dx <= 2; dx++) {
                        const nx = gx + dx;
                        if (nx >= 0 && nx < 16 && cloudCore[ny * 16 + nx]) {
                          const dist = Math.max(Math.abs(dx), Math.abs(dy));
                          if (dist < minDist) minDist = dist;
                        }
                      }
                    }
                    if (minDist === 1 || rawCloud[idx]) alpha = 200;
                    else if (minDist === 2) alpha = 90;
                  }
                  const o4 = idx * 4;
                  tmImg.data[o4] = 255;
                  tmImg.data[o4 + 1] = 255;
                  tmImg.data[o4 + 2] = 255;
                  tmImg.data[o4 + 3] = alpha;
                }
              }
              tmCtx.putImageData(tmImg, 0, 0);
              cloudMaskCtx.drawImage(tileMaskC, it.tx * 256.0 - 8.0, it.ty * 256.0 - 8.0, 272.0, 272.0);
            }
          }
        } catch (_) {}
      }
      ctx.restore();

      if (cloudMaskCanvas && canPatchFromOrig) {
        try {
          ctx.save();
          ctx.setTransform(1, 0, 0, 1, 0, 0);
          const blurPx = Math.max(12, Math.round(C * 0.008));
          ctx.filter = 'filter' in ctx ? ('blur(' + blurPx + 'px)') : 'none';
          ctx.globalCompositeOperation = 'destination-out';
          ctx.drawImage(cloudMaskCanvas, 0, 0, C, C);
          ctx.globalCompositeOperation = 'destination-over';
          ctx.filter = 'filter' in ctx ? 'brightness(1.14) contrast(1.05) saturate(1.06)' : 'none';
          if (origMap.flipY) {
            ctx.save();
            ctx.translate(0, C);
            ctx.scale(1, -1);
            ctx.drawImage(origImg, 0, 0, C, C);
            ctx.restore();
          } else {
            ctx.drawImage(origImg, 0, 0, C, C);
          }
          ctx.filter = 'none';
          ctx.fillStyle = '#253129';
          ctx.fillRect(0, 0, C, C);
          ctx.restore();
        } catch (_) {}
      }

      if (cloudInpaintCtx) {
        try {
          cloudInpaintCtx.clearRect(0, 0, 64, 64);
          cloudInpaintCtx.drawImage(canvas, 0, 0, 64, 64);
          const img64 = cloudInpaintCtx.getImageData(0, 0, 64, 64);
          const d64 = img64.data;
          const strict64 = new Uint8Array(4096);
          const haze64 = new Uint8Array(4096);
          const sumThresh = isTsnCloudZone ? 405 : 585;
          const minThresh = isTsnCloudZone ? 115 : 180;
          const spreadMax = isTsnCloudZone ? 58 : 24;
          const minNbs = isTsnCloudZone ? 2 : 5;
          for (let i = 0; i < 4096; i++) {
            const p4 = i * 4;
            const r = d64[p4], g = d64[p4 + 1], bl = d64[p4 + 2];
            const maxC = r > g ? (r > bl ? r : bl) : (g > bl ? g : bl);
            const minC = r < g ? (r < bl ? r : bl) : (g < bl ? g : bl);
            const sumC = r + g + bl;
            if (sumC > sumThresh && minC > minThresh && (maxC - minC) < spreadMax) strict64[i] = 1;
            if (sumC > (isTsnCloudZone ? 375 : 510) && (maxC - minC) < (isTsnCloudZone ? 66 : 34)) haze64[i] = 1;
          }
          const core64 = new Uint8Array(4096);
          let stillCloudCore = 0;
          for (let gy = 0; gy < 64; gy++) {
            for (let gx = 0; gx < 64; gx++) {
              const idx = gy * 64 + gx;
              if (!strict64[idx]) continue;
              let nbs = 0;
              for (let dy = -1; dy <= 1; dy++) {
                const ny = gy + dy;
                if (ny < 0 || ny >= 64) continue;
                for (let dx = -1; dx <= 1; dx++) {
                  if (dx === 0 && dy === 0) continue;
                  const nx = gx + dx;
                  if (nx >= 0 && nx < 64 && strict64[ny * 64 + nx]) nbs++;
                }
              }
              if (nbs >= minNbs) { core64[idx] = 1; stillCloudCore++; }
            }
          }
          if (stillCloudCore >= (isTsnCloudZone ? 2 : 4)) {
            const fill64 = new Uint8Array(4096);
            const valid64 = new Uint8Array(4096);
            const rBuf = new Float32Array(4096);
            const gBuf = new Float32Array(4096);
            const bBuf = new Float32Array(4096);
            const alpha64 = new Uint8Array(4096);
            let sumR = 0, sumG = 0, sumB = 0, validCount = 0;
            for (let gy = 0; gy < 64; gy++) {
              for (let gx = 0; gx < 64; gx++) {
                const idx = gy * 64 + gx;
                const p4 = idx * 4;
                rBuf[idx] = d64[p4]; gBuf[idx] = d64[p4 + 1]; bBuf[idx] = d64[p4 + 2];
                if (core64[idx]) {
                  fill64[idx] = 1; alpha64[idx] = 255;
                } else {
                  let minDist = 99;
                  const radD = isTsnCloudZone ? 3 : 2;
                  for (let dy = -radD; dy <= radD; dy++) {
                    const ny = gy + dy;
                    if (ny < 0 || ny >= 64) continue;
                    for (let dx = -radD; dx <= radD; dx++) {
                      const nx = gx + dx;
                      if (nx >= 0 && nx < 64 && core64[ny * 64 + nx]) {
                        const dist = Math.max(Math.abs(dx), Math.abs(dy));
                        if (dist < minDist) minDist = dist;
                      }
                    }
                  }
                  if (minDist === 1) {
                    fill64[idx] = 1; alpha64[idx] = 235;
                  } else if (minDist === 2 && (haze64[idx] || isTsnCloudZone)) {
                    fill64[idx] = 1; alpha64[idx] = isTsnCloudZone ? 195 : 135;
                  } else if (isTsnCloudZone && minDist === 3 && haze64[idx]) {
                    fill64[idx] = 1; alpha64[idx] = 120;
                  } else {
                    valid64[idx] = 1; alpha64[idx] = 0;
                    sumR += d64[p4]; sumG += d64[p4 + 1]; sumB += d64[p4 + 2];
                    validCount++;
                  }
                }
              }
            }
            const avgR = validCount > 0 ? (sumR / validCount) : 61.0;
            const avgG = validCount > 0 ? (sumG / validCount) : 71.0;
            const avgB = validCount > 0 ? (sumB / validCount) : 54.0;
            const nextValid = new Uint8Array(valid64);
            const rNext = new Float32Array(rBuf);
            const gNext = new Float32Array(gBuf);
            const bNext = new Float32Array(bBuf);
            const maxIter64 = isTsnCloudZone ? 64 : 44;
            for (let iter = 0; iter < maxIter64; iter++) {
              let updated = false;
              for (let gy = 0; gy < 64; gy++) {
                for (let gx = 0; gx < 64; gx++) {
                  const idx = gy * 64 + gx;
                  if (!fill64[idx] || valid64[idx]) continue;
                  let sr = 0, sg = 0, sb = 0, wSum = 0;
                  for (let dy = -1; dy <= 1; dy++) {
                    const ny = gy + dy;
                    if (ny < 0 || ny >= 64) continue;
                    for (let dx = -1; dx <= 1; dx++) {
                      if (dx === 0 && dy === 0) continue;
                      const nx = gx + dx;
                      if (nx < 0 || nx >= 64) continue;
                      const nIdx = ny * 64 + nx;
                      if (!valid64[nIdx]) continue;
                      const w = (dx === 0 || dy === 0) ? 1.4 : 1.0;
                      sr += rBuf[nIdx] * w; sg += gBuf[nIdx] * w; sb += bBuf[nIdx] * w; wSum += w;
                    }
                  }
                  if (wSum > 0) {
                    rNext[idx] = sr / wSum; gNext[idx] = sg / wSum; bNext[idx] = sb / wSum;
                    nextValid[idx] = 1; updated = true;
                  }
                }
              }
              rBuf.set(rNext); gBuf.set(gNext); bBuf.set(bNext); valid64.set(nextValid);
              if (!updated) break;
            }
            for (let idx = 0; idx < 4096; idx++) {
              if (fill64[idx] && !valid64[idx]) {
                rBuf[idx] = avgR; gBuf[idx] = avgG; bBuf[idx] = avgB;
                valid64[idx] = 1;
              }
            }
            for (let gy = 0; gy < 64; gy++) {
              for (let gx = 0; gx < 64; gx++) {
                const idx = gy * 64 + gx;
                const p4 = idx * 4;
                if (alpha64[idx] > 0) {
                  const grain = (hash2D(gx * 1.37 + 11.3, gy * 1.91 + 29.7) - 0.5) * 12.0;
                  d64[p4] = Math.max(0, Math.min(255, Math.round(rBuf[idx] + grain)));
                  d64[p4 + 1] = Math.max(0, Math.min(255, Math.round(gBuf[idx] + grain)));
                  d64[p4 + 2] = Math.max(0, Math.min(255, Math.round(bBuf[idx] + grain)));
                }
                d64[p4 + 3] = alpha64[idx];
              }
            }
            cloudInpaintCtx.putImageData(img64, 0, 0);
            ctx.save();
            ctx.setTransform(1, 0, 0, 1, 0, 0);
            ctx.imageSmoothingEnabled = true;
            ctx.imageSmoothingQuality = 'high';
            const inpaintBlur = Math.max(14, Math.round(C * 0.010));
            ctx.filter = 'filter' in ctx ? ('blur(' + inpaintBlur + 'px)') : 'none';
            ctx.globalCompositeOperation = 'source-over';
            ctx.drawImage(cloudInpaintCanvas, 0, 0, C, C);
            ctx.restore();
          }
        } catch (_) {}
      }

      const tex = new THREE.CanvasTexture(canvas);
      tex.userData = { _isUltraSat: true };
      tex.flipY = false;
      tex.encoding = THREE.sRGBEncoding;
      tex.anisotropy = maxAniso;
      tex.minFilter = THREE.LinearMipmapLinearFilter;
      tex.magFilter = THREE.LinearFilter;
      tex.generateMipmaps = true;
      tex.needsUpdate = true;

      const prev = ultraSatState.entries.get(key);
      if (prev && prev.tex) prev.tex.dispose();
      const specLevel = kind === 'mb' ? (z + '_mb_' + C) : (z + '_tile_' + C);
      applyTexToTerrainMeshes(meshes, tex, specLevel);
      ultraSatState.entries.set(key, {
        key,
        kind,
        provider,
        z,
        res: C,
        tex,
        meshes,
        lastUsed: performance.now(),
      });
    }

    function refreshUltraHdSatellite(camTarget, loadedTiles, loadedMicroblocks, force) {
      if (!ultraSatState.enabled || !camTarget) return;
      const tx = camTarget.x || 0;
      const tz = camTarget.z || 0;
      const isMobileTier = isMobileHint || graphicsOptions.qualityTier === 'mobile';
      const can4k = !isMobileTier && maxTexSize >= 4096;
      const now = performance.now();

      const desiredTiles = [];
      if (loadedTiles) {
        loadedTiles.forEach((entry, tid) => {
          if (!entry || entry.disposed || !entry.tile || !entry.tile.bounds) return;
          const tMeshes = (entry.meshes || []).filter(m => m && m.userData && m.userData.layer === 'terrain');
          if (!tMeshes.length) return;
          const d = Math.hypot(entry.tile.center_x - tx, entry.tile.center_z - tz);
          if (d <= 6200) {
            desiredTiles.push({
              key: tid,
              kind: 'tile',
              d,
              bounds: entry.tile.bounds,
              meshes: tMeshes,
              isStillActiveFn: () => loadedTiles.has(tid) && !entry.disposed,
            });
          }
        });
      }
      desiredTiles.sort((a, b) => a.d - b.d);
      const maxTileKeep = isMobileTier ? 4 : 8;
      const keptTiles = desiredTiles.slice(0, maxTileKeep);
      const keptKeys = new Set();

      const newQueue = [];
      keptTiles.forEach((it, idx) => {
        keptKeys.add(it.key);
        const want4k = can4k && idx < 2 && it.d < 2100;
        const targetZ = want4k ? 18 : 17;
        const targetRes = want4k ? 4096 : 2048;
        const ex = ultraSatState.entries.get(it.key);
        if (ex && ex.provider === ultraSatState.provider && ex.z === targetZ && ex.res === targetRes && ex.tex) {
          ex.lastUsed = now;
          return;
        }
        newQueue.push({
          key: it.key, kind: 'tile', bounds: it.bounds, z: targetZ, res: targetRes,
          meshes: it.meshes, prio: it.d, isStillActiveFn: it.isStillActiveFn,
        });
      });

      const desiredMbs = [];
      if (loadedMicroblocks) {
        loadedMicroblocks.forEach((entry, bid) => {
          if (!entry || !entry.mb || !entry.mb.bounds) return;
          const tMeshes = (entry.meshes || []).filter(m => m && m.userData && m.userData.layer === 'terrain');
          if (!tMeshes.length) return;
          const d = Math.hypot(entry.mb.center_x - tx, entry.mb.center_z - tz);
          if (d <= (isMobileTier ? 900 : 1250)) {
            desiredMbs.push({
              key: bid,
              kind: 'mb',
              d,
              bounds: entry.mb.bounds,
              meshes: tMeshes,
              isStillActiveFn: () => loadedMicroblocks.has(bid),
            });
          }
        });
      }
      desiredMbs.sort((a, b) => a.d - b.d);
      const maxMbKeep = isMobileTier ? 3 : 4;
      desiredMbs.slice(0, maxMbKeep).forEach(it => {
        keptKeys.add(it.key);
        const targetZ = isMobileTier ? 18 : 19;
        const targetRes = isMobileTier ? 1024 : 2048;
        const ex = ultraSatState.entries.get(it.key);
        if (ex && ex.provider === ultraSatState.provider && ex.z === targetZ && ex.res === targetRes && ex.tex) {
          ex.lastUsed = now;
          return;
        }
        newQueue.push({
          key: it.key, kind: 'mb', bounds: it.bounds, z: targetZ, res: targetRes,
          meshes: it.meshes, prio: it.d, isStillActiveFn: it.isStillActiveFn,
        });
      });

      ultraSatState.entries.forEach((_, k) => {
        if (!keptKeys.has(k)) releaseUltraHdSat(k);
      });

      if (force) {
        ultraSatState.queue = [];
        ultraSatState.queuedKeys.clear();
      }
      newQueue.forEach(job => {
        const tag = job.key + '@' + job.z + 'x' + job.res;
        job.tag = tag;
        if (!ultraSatState.queuedKeys.has(tag)) {
          ultraSatState.queuedKeys.add(tag);
          ultraSatState.queue.push(job);
        }
      });
      ultraSatState.queue.sort((a, b) => a.prio - b.prio);
      runNextUltraSatJob();
    }

    function setUltraHdSatellite(enabled, provider, camTarget, loadedTiles, loadedMicroblocks) {
      const nextProv = provider || ultraSatState.provider;
      const provChanged = nextProv !== ultraSatState.provider;
      ultraSatState.enabled = Boolean(enabled);
      ultraSatState.provider = nextProv;
      if (!ultraSatState.enabled || provChanged) {
        ultraSatState.queue = [];
        ultraSatState.queuedKeys.clear();
        Array.from(ultraSatState.entries.keys()).forEach(k => releaseUltraHdSat(k));
      }
      if (ultraSatState.enabled && camTarget) {
        refreshUltraHdSatellite(camTarget, loadedTiles, loadedMicroblocks, true);
      }
    }

    function getUltraHdSatStats() {
      let tile4k = 0, tile2k = 0, mb2k = 0;
      ultraSatState.entries.forEach(e => {
        if (!e || !e.tex) return;
        if (e.kind === 'mb') mb2k++;
        else if (e.res >= 4096) tile4k++;
        else tile2k++;
      });
      return {
        satUltraEnabled: ultraSatState.enabled,
        satProvider: ultraSatState.provider,
        satUltra4kCount: tile4k,
        satUltra2kCount: tile2k,
        satMb2kCount: mb2k,
        satPendingJobs: ultraSatState.activeJobs + ultraSatState.queue.length,
      };
    }

    const graphicsOptions = {
      waterShader: true,
      atmosphereSky: true,
      cityLife: true,
      roofDetails: true,
      trafficDetail: true,
      qualityTier: 'auto',
    };

    function setGraphicsOption(key, val) {
      graphicsOptions[key] = val;
      if (key === 'waterShader') {
        waterUniforms.uWaterEnabled.value = val ? 1.0 : 0.0;
      } else if (key === 'atmosphereSky') {
        skyShaderUniforms.uAtmosSky.value = val ? 1.0 : 0.0;
        cloudDome.visible = false;
        contactAoUniform.value = val ? 1.0 : 0.0;
        updateNightFactor(lastNightSlider);
      } else if (key === 'cityLife') {
        windUniforms.uWindEnabled.value = val ? 1.0 : 0.0;
        cityLifeGroup.visible = !!val;
      } else if (key === 'trafficDetail') {
        trafficPropsGroup.visible = !!val;
        if (val) refreshNearbyTrafficProps(null, true, 1200);
      } else if (key === 'roofDetails') {
        scene.traverse(obj => {
          if (obj.isMesh && obj.userData && obj.userData.isRoofDetail) {
            obj.visible = !!val;
          }
        });
      }
    }

    function tick(dt, camPos, camDist, camTarget, isInteracting) {
      if (camPos) {
        visibleSkyDome.position.copy(camPos);
        cloudDome.position.copy(camPos);
      }
      if (cloudDome.visible) {
        cloudDome.rotation.y += dt * 0.0035;
      }
      if (nightBeaconGroup.visible) {
        const pulse = 0.85 + 0.15 * Math.sin(waterUniforms.uWaterTime.value * 2.2);
        const eff = getEffectiveNightFactor();
        const baseA = Math.max(0, Math.min(1, (eff - 0.12) / 0.88)) * 0.82;
        beaconMats.cyan.opacity = baseA * pulse;
      }
      windUniforms.uWindTime.value += dt;
      trafficTimeUniform.value += dt;
      skyShaderUniforms.uSkyTime.value += dt;
      const dCam = typeof camDist === 'number' ? camDist : 1400;
      refreshNearbyTrafficProps(camTarget || camPos, false, dCam, Boolean(isInteracting));
      updateCityLifeMatrices(dt, dCam, Boolean(isInteracting));
      waterUniforms.uWaterTime.value += dt;
      waterNormalTex.offset.x = (waterNormalTex.offset.x + dt * 0.024) % 1.0;
      waterNormalTex.offset.y = (waterNormalTex.offset.y + dt * 0.015) % 1.0;
    }

    return {
      sharedWallMats,
      sharedRoofMats,
      sharedRoofPool,
      sharedWaterMat,
      sharedRoadMat,
      sharedTrafficMarkingMat,
      sharedTrafficInfraMat,
      sharedTrafficSignMat,
      treePrototypes,
      graphicsOptions,
      setGraphicsOption,
      syncMeshBoxFilter,
      filterMeshTrianglesInPlace,
      filterMicroblockBuildingGroup,
      registerTileWaterMask,
      carveTerrainMeshForWater,
      carveRoadMeshOverWater,
      clearTileWaterMask,
      upgradeTileBuildingMeshes,
      upgradeBuildingMesh,
      upgradeWaterMesh,
      upgradeRoadMesh,
      enhanceTrafficTileMesh,
      enhanceLandmarkScene,
      enhanceMicroblockMesh,
      updateEnvironment,
      rebuildPMREM,
      updateNightFactor,
      getEffectiveNightFactor,
      tick,
      utm48ToWgs84,
      refreshUltraHdSatellite,
      releaseUltraHdSat,
      setUltraHdSatellite,
      getUltraHdSatStats,
    };
  }

  window.HcmcPbrStudio = { create: createPbrStudio };
})();
