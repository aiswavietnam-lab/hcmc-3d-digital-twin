/* ============================================================================
 * pbr_studio_engine.js — HCMC 3D Digital Twin Photorealistic PBR Studio v6.0
 *  - Dynamic Sky Dome + PMREMGenerator IBL Reflections (synced with Saigon Sun)
 *  - Whole-Building Connected-Component Grouping (Zero Sliced Neighbor Buildings!)
 *  - 3 Specialized Zero-Checkerboard Roof PBR Materials (Concrete / Clay Tile / Metal)
 *  - True Wall-Tangent Metric Re-UV + Ground-Aligned Floors + Sun-Aware Day/Night Emissive
 *  - Normalized UINT8/UINT16/FLOAT32 COLOR_0 Support & Runtime VRAM Texture Governor
 * ============================================================================ */
(function () {
  'use strict';

  const ARCH_METRICS = {
    tube_house:     { key: 'facade_tube_house',     w: 16.0, h: 13.6, metal: 0.06, rough: 0.90, env: 0.72, emiMax: 0.92 },
    shophouse:      { key: 'facade_shophouse',      w: 20.0, h: 16.0, metal: 0.12, rough: 0.86, env: 0.84, emiMax: 1.00 },
    villa_colonial: { key: 'facade_villa_colonial', w: 18.0, h: 12.0, metal: 0.05, rough: 0.92, env: 0.68, emiMax: 0.82 },
    apartment:      { key: 'facade_apartment',      w: 28.0, h: 24.0, metal: 0.18, rough: 0.78, env: 1.02, emiMax: 1.08 },
    modern_tower:   { key: 'facade_modern_tower',   w: 28.0, h: 32.0, metal: 0.68, rough: 0.34, env: 1.78, emiMax: 1.38 },
    industrial:     { key: 'facade_industrial',     w: 24.0, h: 12.0, metal: 0.38, rough: 0.74, env: 0.86, emiMax: 0.62 },
  };

  function hash2D(x, z) {
    const h = Math.sin(x * 12.9898 + z * 78.233) * 43758.5453;
    return h - Math.floor(h);
  }

  function classifyBuildingArchetype(meshName, matName) {
    const s = ((meshName || '') + ' ' + (matName || '')).toUpperCase();
    if (s.includes('TOWER') || s.includes('CURTAIN') || s.includes('SKYSCRAPER') || s.includes('CBD')) return 'modern_tower';
    if (s.includes('APARTMENT') || s.includes('CONDO')) return 'apartment';
    if (s.includes('VILLA') || s.includes('COLONIAL') || s.includes('HERITAGE')) return 'villa_colonial';
    if (s.includes('SHOPHOUSE') || s.includes('COMMERCIAL')) return 'shophouse';
    if (s.includes('INDUSTRIAL') || s.includes('PORT') || s.includes('WAREHOUSE')) return 'industrial';
    return 'tube_house';
  }

  function readNormalizedColor(colAttr, idx) {
    let r = colAttr.getX(idx);
    let g = colAttr.getY(idx);
    let b = colAttr.getZ(idx);
    // Three.js r128 BufferAttribute.getX() returns raw integers for normalized Uint8/Uint16 arrays!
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
    return [
      Math.max(0.0, Math.min(1.0, r)),
      Math.max(0.0, Math.min(1.0, g)),
      Math.max(0.0, Math.min(1.0, b)),
    ];
  }

  function pointInAnyBox(x, z, boxes) {
    if (!boxes || !boxes.length) return false;
    for (let i = 0; i < boxes.length; i++) {
      const b = boxes[i];
      if (x >= b.x_min && x <= b.x_max && z >= b.z_min && z <= b.z_max) return true;
    }
    return false;
  }

  function pointInAnyCutout(x, z, cutouts) {
    if (!cutouts || !cutouts.length) return false;
    for (let k = 0; k < cutouts.length; k++) {
      const co = cutouts[k];
      const dx = x - co.x;
      const dz = z - co.z;
      if (dx * dx + dz * dz <= co.r2) return true;
    }
    return false;
  }

  function createPbrStudio(renderer, scene, gltfLoader) {
    const texLoader = new THREE.TextureLoader();
    const maxAniso = Math.min(8, renderer.capabilities.getMaxAnisotropy ? renderer.capabilities.getMaxAnisotropy() : 4);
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

    // 1. Dynamic Procedural Rayleigh/Mie Sky Dome (10.77°N) + Volumetric-feel Cloud Layer + Native PMREM IBL
    const skyCanvas = document.createElement('canvas');
    skyCanvas.width = 512;
    skyCanvas.height = 256;
    const skyCtx = skyCanvas.getContext('2d');
    const skyTex = new THREE.CanvasTexture(skyCanvas);
    skyTex.mapping = THREE.EquirectangularReflectionMapping;
    skyTex.encoding = THREE.sRGBEncoding;

    const visibleSkyMat = new THREE.MeshBasicMaterial({
      map: skyTex,
      side: THREE.BackSide,
      depthWrite: false,
      fog: false,
    });
    const visibleSkyDome = new THREE.Mesh(new THREE.SphereGeometry(38000, 32, 20), visibleSkyMat);
    visibleSkyDome.frustumCulled = false;
    visibleSkyDome.renderOrder = -10;
    scene.add(visibleSkyDome);

    // Lightweight Drifting Tropical Cloud Stratum Dome (0 network fetch, 1 draw call)
    const cloudCanvas = document.createElement('canvas');
    cloudCanvas.width = 512;
    cloudCanvas.height = 256;
    const cloudCtx = cloudCanvas.getContext('2d');
    const cloudImg = cloudCtx.createImageData(512, 256);
    for (let py = 0; py < 256; py++) {
      const vNorm = py / 255;
      // Clouds sit cleanly in the upper-middle sky band (10%..47% from zenith)
      const bandWeight = Math.max(0, 1 - Math.abs(vNorm - 0.34) / 0.16);
      const bandSmooth = bandWeight * bandWeight * (3 - 2 * bandWeight);
      for (let px = 0; px < 512; px++) {
        const uNorm = px / 512;
        const ax = Math.cos(uNorm * Math.PI * 2);
        const az = Math.sin(uNorm * Math.PI * 2);
        let n = 0;
        n += 0.55 * (0.5 + 0.5 * Math.sin(ax * 3.1 + az * 2.4 + vNorm * 9.0) * Math.cos(az * 3.7 - ax * 1.9));
        n += 0.30 * (0.5 + 0.5 * Math.sin(ax * 7.3 - az * 6.1 + vNorm * 18.0));
        n += 0.15 * (0.5 + 0.5 * Math.cos(ax * 13.7 + az * 11.3 - vNorm * 28.0));
        const alpha = Math.max(0, Math.min(255, Math.round(Math.max(0, (n - 0.50) * 2.15) * bandSmooth * 175)));
        const idx = (py * 512 + px) * 4;
        cloudImg.data[idx] = 255;
        cloudImg.data[idx + 1] = 252;
        cloudImg.data[idx + 2] = 248;
        cloudImg.data[idx + 3] = alpha;
      }
    }
    cloudCtx.putImageData(cloudImg, 0, 0);
    const cloudTex = new THREE.CanvasTexture(cloudCanvas);
    cloudTex.wrapS = THREE.RepeatWrapping;
    cloudTex.encoding = THREE.sRGBEncoding;
    const cloudMat = new THREE.MeshBasicMaterial({
      map: cloudTex,
      side: THREE.BackSide,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
      fog: true,
      color: new THREE.Color(0xffffff),
    });
    const cloudDome = new THREE.Mesh(new THREE.SphereGeometry(36500, 28, 16), cloudMat);
    cloudDome.frustumCulled = false;
    cloudDome.renderOrder = -9;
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
      { x: 1048, y: 118, z: -86,   s: 62,  k: 'gold' },    // Ba Son Bridge Pylon Top
      { x: 1030, y: 42,  z: -98,   s: 42,  k: 'amber' },   // Ba Son Bridge Cables W
      { x: 1070, y: 48,  z: -74,   s: 42,  k: 'cyan' },    // Ba Son Bridge Cables E
      { x: 1110, y: 36,  z: -52,   s: 38,  k: 'amber' },   // Ba Son Bridge Deck E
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

    function computeEffectiveNightFactor(sliderVal, dayF) {
      // Smooth twilight transition: clean sky-reflective glass in broad daylight (no yellow caro!),
      // warming up richly across sunset & night. If user pushes slider > 65%, allow gentle manual preview.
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
      grad.addColorStop(0.32, topHex);
      grad.addColorStop(0.49, horHex);
      grad.addColorStop(0.56, gndHex);
      grad.addColorStop(1.00, gndHex);
      skyCtx.fillStyle = grad;
      skyCtx.fillRect(0, 0, w, h);

      if (sunGlow > 0.04) {
        const sx = sunU * w;
        const sy = sunV * h;
        // Wide Rayleigh/Mie tropical scattering halo around the sun + crisp solar disc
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
            float contactAo = mix(0.74, 1.0, smoothstep(0.0, 4.8, vWallHeightM));
            diffuseColor.rgb *= contactAo;
          }`
        );
      };
      wallMat.customProgramCacheKey = () => 'hcmc-wall-ao-' + arch;
      wallMat.userData = { isStudioShared: true, emiMax: cfg.emiMax };
      sharedWallMats[arch] = wallMat;
    });

    // Shared Animated Saigon River PBR Water Material (AAA Custom Shader via onBeforeCompile + Anti-Z-Fighting)
    const waterNormalTex = loadRepeatTex('./assets/pbr/water_normal.png', false);
    const waterUniforms = {
      uWaterTime: { value: 0.0 },
      uWaterNightFactor: { value: 0.25 },
      uWaterSunDir: { value: new THREE.Vector3(0.4, 0.7, 0.4) },
      uWaterSkyColor: { value: new THREE.Color(0x6ab4d8) },
      uWaterEnabled: { value: 1.0 },
    };
    const sharedWaterMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_SAIGON_RIVER_WATER',
      color: new THREE.Color(0x11495c),
      normalMap: waterNormalTex,
      normalScale: new THREE.Vector2(0.78, 0.78),
      roughness: 0.14,
      metalness: 0.48,
      envMapIntensity: 1.24,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    sharedWaterMat.onBeforeCompile = function (shader) {
      shader.uniforms.uWaterTime = waterUniforms.uWaterTime;
      shader.uniforms.uWaterNightFactor = waterUniforms.uWaterNightFactor;
      shader.uniforms.uWaterSunDir = waterUniforms.uWaterSunDir;
      shader.uniforms.uWaterSkyColor = waterUniforms.uWaterSkyColor;
      shader.uniforms.uWaterEnabled = waterUniforms.uWaterEnabled;

      shader.vertexShader = 'varying vec3 vWaterWorldPos;\n' + shader.vertexShader.replace(
        '#include <worldpos_vertex>',
        '#include <worldpos_vertex>\n  vWaterWorldPos = (modelMatrix * vec4(transformed, 1.0)).xyz;'
      );

      shader.fragmentShader = [
        'varying vec3 vWaterWorldPos;',
        'uniform float uWaterTime;',
        'uniform float uWaterNightFactor;',
        'uniform vec3 uWaterSunDir;',
        'uniform vec3 uWaterSkyColor;',
        'uniform float uWaterEnabled;',
      ].join('\n') + '\n' + shader.fragmentShader.replace(
        '#include <normal_fragment_maps>',
        `#include <normal_fragment_maps>
        if (uWaterEnabled > 0.5) {
          vec2 wp = vWaterWorldPos.xz;
          float camDistW = length(cameraPosition - vWaterWorldPos);
          float waveFade = 1.0 - 0.72 * smoothstep(260.0, 1650.0, camDistW);
          float tW = uWaterTime;
          float w1 = sin(wp.x * 0.11 + wp.y * 0.07 + tW * 1.65) * cos(wp.y * 0.13 - wp.x * 0.05 + tW * 1.25);
          float w2 = sin(wp.x * 0.27 - wp.y * 0.21 + tW * 2.35) * 0.5;
          float w3 = cos(wp.x * 0.43 + wp.y * 0.37 - tW * 2.95) * 0.28;
          vec3 rippleOffset = vec3((w1 + w2) * 0.14 * waveFade, 0.0, (w2 - w3) * 0.14 * waveFade);
          normal = normalize(normal + rippleOffset);
        }`
      ).replace(
        '#include <dithering_fragment>',
        `if (uWaterEnabled > 0.5) {
          vec3 viewDirW = normalize(cameraPosition - vWaterWorldPos);
          float camDistF = length(cameraPosition - vWaterWorldPos);
          float detailFade = 1.0 - 0.65 * smoothstep(320.0, 1800.0, camDistF);
          float fresnel = pow(1.0 - clamp(dot(vec3(0.0, 1.0, 0.0), viewDirW), 0.0, 1.0), 3.4);
          // Alluvial Saigon River silt tint subtly blended with deeper channel blue
          float channelMask = smoothstep(220.0, 1100.0, abs(vWaterWorldPos.x - 1080.0));
          vec3 siltColor = vec3(0.08, 0.24, 0.27);
          vec3 deepRiver = vec3(0.04, 0.18, 0.25);
          vec3 baseRiver = mix(deepRiver, siltColor, channelMask * 0.38);
          gl_FragColor.rgb = mix(gl_FragColor.rgb, mix(baseRiver, uWaterSkyColor, fresnel * 0.72), 0.42);
          // Sun & Golden-hour specular sparkle
          vec3 halfV = normalize(normalize(uWaterSunDir) + viewDirW);
          float sunSpec = pow(max(dot(normalize(vec3(0.0, 1.0, 0.0) + vec3(sin(vWaterWorldPos.x*0.18+uWaterTime*2.1)*0.10*detailFade, 0.0, cos(vWaterWorldPos.z*0.18-uWaterTime*1.7)*0.10*detailFade)), halfV), 0.0), 96.0);
          gl_FragColor.rgb += vec3(1.0, 0.90, 0.72) * sunSpec * (0.45 * (1.0 - uWaterNightFactor * 0.7));
          // Night skyline shimmer along Saigon River (Ba Son, Bach Dang, Thu Thiem)
          if (uWaterNightFactor > 0.02) {
            float shimmer = 0.5 + 0.5 * sin(vWaterWorldPos.x * 0.22 + uWaterTime * 2.4) * cos(vWaterWorldPos.z * 0.16 - uWaterTime * 1.9);
            shimmer = mix(0.5, shimmer, detailFade);
            float shoreBand = exp(-abs(vWaterWorldPos.x - 1040.0) * 0.0022);
            vec3 cityGlow = mix(vec3(0.18, 0.52, 0.85), vec3(1.0, 0.72, 0.34), shimmer);
            gl_FragColor.rgb += cityGlow * (uWaterNightFactor * 0.22 * fresnel + uWaterNightFactor * 0.16 * shoreBand * shimmer);
          }
        }
        #include <dithering_fragment>`
      );
    };
    sharedWaterMat.customProgramCacheKey = () => 'hcmc-saigon-water-v1';
    sharedWaterMat.userData = { isStudioShared: true };

    // Shared Tropical Saigon Asphalt Road Material (Dark Asphalt + Strong Anti-Z-Fighting polygonOffset)
    const sharedRoadMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_SAIGON_ASPHALT_ROAD',
      color: new THREE.Color(0x282d35),
      roughness: 0.88,
      metalness: 0.05,
      envMapIntensity: 0.36,
      emissive: new THREE.Color(0xffb86c),
      emissiveIntensity: 0.04,
      polygonOffset: true,
      polygonOffsetFactor: -3,
      polygonOffsetUnits: -3,
    });
    sharedRoadMat.userData = { isStudioShared: true, isRoad: true };

    // 3. Load Real Saigon Tropical 3D Tree Prototypes (4 authentic species, Dual LOD0/LOD1!)
    const treePrototypes = {
      ready: false,
      geometries: [null, null, null, null],
      geometriesLOD0: [null, null, null, null],
      geometriesLOD1: [null, null, null, null],
      material: null,
      speciesScaleBias: [0.46, 0.72, 0.85, 0.92],
      onReadyCallbacks: [],
    };
    const windUniforms = {
      uWindTime: { value: 0.0 },
      uWindEnabled: { value: 1.0 },
    };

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

    // 4. Filter Indexed/Non-Indexed Mesh Triangles Outside Boxes / Cutouts (Preserves Native UVs & PBR!)
    function filterMeshTrianglesInPlace(mesh, excludeBoxes, excludeCutouts) {
      const geo = mesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return true;
      const hasBoxes = excludeBoxes && excludeBoxes.length > 0;
      const hasCutouts = excludeCutouts && excludeCutouts.length > 0;
      if (!hasBoxes && !hasCutouts) return true;

      const posAttr = geo.attributes.position;
      const idxAttr = geo.index;
      mesh.updateWorldMatrix(true, false);
      const mat4 = mesh.matrixWorld;
      const isIdentity =
        mat4.elements[0] === 1 && mat4.elements[5] === 1 && mat4.elements[10] === 1 &&
        mat4.elements[12] === 0 && mat4.elements[13] === 0 && mat4.elements[14] === 0;

      const v0 = new THREE.Vector3(), v1 = new THREE.Vector3(), v2 = new THREE.Vector3();
      const triCount = idxAttr ? (idxAttr.count / 3) : (posAttr.count / 3);

      if (idxAttr) {
        const kept = [];
        let removed = 0;
        for (let t = 0; t < triCount; t++) {
          const i0 = idxAttr.getX(t * 3);
          const i1 = idxAttr.getX(t * 3 + 1);
          const i2 = idxAttr.getX(t * 3 + 2);
          v0.fromBufferAttribute(posAttr, i0);
          v1.fromBufferAttribute(posAttr, i1);
          v2.fromBufferAttribute(posAttr, i2);
          if (!isIdentity) {
            v0.applyMatrix4(mat4);
            v1.applyMatrix4(mat4);
            v2.applyMatrix4(mat4);
          }
          const cx = (v0.x + v1.x + v2.x) * 0.333333;
          const cz = (v0.z + v1.z + v2.z) * 0.333333;
          if ((hasBoxes && pointInAnyBox(cx, cz, excludeBoxes)) || (hasCutouts && pointInAnyCutout(cx, cz, excludeCutouts))) {
            removed++;
            continue;
          }
          kept.push(i0, i1, i2);
        }
        if (removed > 0) {
          if (kept.length === 0) return false;
          const arr = posAttr.count > 65535 ? new Uint32Array(kept) : new Uint16Array(kept);
          geo.setIndex(new THREE.BufferAttribute(arr, 1));
          geo.computeBoundingSphere();
        }
        return true;
      } else {
        // Non-indexed fallback: use whole-building component centroids when available so buildings are never sliced in half!
        const triCenters = (mesh.userData && mesh.userData.triCenters) ? mesh.userData.triCenters : null;
        let keptAny = false;
        let changed = false;
        for (let t = 0; t < triCount; t++) {
          const i0 = t * 3, i1 = i0 + 1, i2 = i0 + 2;
          let cx, cz;
          if (triCenters) {
            cx = triCenters[t * 2];
            cz = triCenters[t * 2 + 1];
          } else {
            v0.fromBufferAttribute(posAttr, i0);
            v1.fromBufferAttribute(posAttr, i1);
            v2.fromBufferAttribute(posAttr, i2);
            if (!isIdentity) {
              v0.applyMatrix4(mat4);
              v1.applyMatrix4(mat4);
              v2.applyMatrix4(mat4);
            }
            cx = (v0.x + v1.x + v2.x) * 0.333333;
            cz = (v0.z + v1.z + v2.z) * 0.333333;
          }
          if ((hasBoxes && pointInAnyBox(cx, cz, excludeBoxes)) || (hasCutouts && pointInAnyCutout(cx, cz, excludeCutouts))) {
            posAttr.setXYZ(i1, posAttr.getX(i0), posAttr.getY(i0), posAttr.getZ(i0));
            posAttr.setXYZ(i2, posAttr.getX(i0), posAttr.getY(i0), posAttr.getZ(i0));
            changed = true;
          } else {
            keptAny = true;
          }
        }
        if (changed) {
          posAttr.needsUpdate = true;
          geo.computeBoundingSphere();
        }
        return keptAny;
      }
    }

    // 5. Whole-Building Connected-Component Re-UV + 3-Roof PBR Split + Atomic Cutout Engine (Zero Caro, Zero Sliced Buildings!)
    function upgradeBuildingMesh(origMesh, nearbyCutouts, coveredBoxes) {
      const geo = origMesh.geometry;
      if (!geo || !geo.attributes || !geo.attributes.position) return [origMesh];

      const matName = origMesh.material ? (Array.isArray(origMesh.material) ? origMesh.material[0].name : origMesh.material.name) : '';
      const arch = classifyBuildingArchetype(origMesh.name, matName);
      const cfg = ARCH_METRICS[arch];
      const posAttr = geo.attributes.position;
      const colAttr = geo.attributes.color || null;
      const idxAttr = geo.index;

      origMesh.updateWorldMatrix(true, false);
      const mat4 = origMesh.matrixWorld;
      const isIdentity =
        mat4.elements[0] === 1 && mat4.elements[5] === 1 && mat4.elements[10] === 1 &&
        mat4.elements[12] === 0 && mat4.elements[13] === 0 && mat4.elements[14] === 0;

      const vCount = posAttr.count;
      const triCount = Math.floor(idxAttr ? (idxAttr.count / 3) : (vCount / 3));
      if (triCount <= 0) return [];

      // Pre-transform all vertices into world space once
      const wVerts = new Float32Array(vCount * 3);
      const tmpV = new THREE.Vector3();
      for (let i = 0; i < vCount; i++) {
        tmpV.fromBufferAttribute(posAttr, i);
        if (!isIdentity) tmpV.applyMatrix4(mat4);
        wVerts[i * 3]     = tmpV.x;
        wVerts[i * 3 + 1] = tmpV.y;
        wVerts[i * 3 + 2] = tmpV.z;
      }

      // Fast Union-Find over 1cm quantized vertices to group each individual building atomically
      const parent = new Int32Array(triCount);
      for (let t = 0; t < triCount; t++) parent[t] = t;
      function findRoot(x) {
        while (parent[x] !== x) {
          parent[x] = parent[parent[x]];
          x = parent[x];
        }
        return x;
      }

      const vMap = new Map();
      for (let t = 0; t < triCount; t++) {
        const i0 = idxAttr ? idxAttr.getX(t * 3) : t * 3;
        const i1 = idxAttr ? idxAttr.getX(t * 3 + 1) : t * 3 + 1;
        const i2 = idxAttr ? idxAttr.getX(t * 3 + 2) : t * 3 + 2;
        let r = findRoot(t);
        const verts = [i0, i1, i2];
        for (let k = 0; k < 3; k++) {
          const vi = verts[k] * 3;
          const key = Math.round(wVerts[vi] * 100) + '|' + Math.round(wVerts[vi + 1] * 100) + '|' + Math.round(wVerts[vi + 2] * 100);
          const prev = vMap.get(key);
          if (prev === undefined) {
            vMap.set(key, r);
          } else {
            const pr = findRoot(prev);
            if (pr !== r) {
              parent[pr] = r;
            }
          }
        }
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
        const i0 = (idxAttr ? idxAttr.getX(t * 3) : t * 3) * 3;
        const i1 = (idxAttr ? idxAttr.getX(t * 3 + 1) : t * 3 + 1) * 3;
        const i2 = (idxAttr ? idxAttr.getX(t * 3 + 2) : t * 3 + 2) * 3;
        const x0 = wVerts[i0], y0 = wVerts[i0 + 1], z0 = wVerts[i0 + 2];
        const x1 = wVerts[i1], y1 = wVerts[i1 + 1], z1 = wVerts[i1 + 2];
        const x2 = wVerts[i2], y2 = wVerts[i2 + 1], z2 = wVerts[i2 + 2];
        const lxMin = Math.min(x0, x1, x2), lxMax = Math.max(x0, x1, x2);
        const lyMin = Math.min(y0, y1, y2), lyMax = Math.max(y0, y1, y2);
        const lzMin = Math.min(z0, z1, z2), lzMax = Math.max(z0, z1, z2);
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
        // Check if triangle is an upper flat roof surface (fny > 0.85)
        const e1x = x1 - x0, e1y = y1 - y0, e1z = z1 - z0;
        const e2x = x2 - x0, e2y = y2 - y0, e2z = z2 - z0;
        const nxT = e1y * e2z - e1z * e2y;
        const nyT = e1z * e2x - e1x * e2z;
        const nzT = e1x * e2y - e1y * e2x;
        const area2 = Math.hypot(nxT, nyT, nzT);
        if (area2 > 1e-4 && (nyT / area2) > 0.85) {
          const avgY = (y0 + y1 + y2) * 0.333333;
          const triArea = area2 * 0.5;
          if (avgY >= cTopY[r] - 0.5 && triArea > cTopArea[r]) {
            cTopArea[r] = triArea;
            cTopX[r] = (x0 + x1 + x2) * 0.333333;
            cTopY[r] = avgY;
            cTopZ[r] = (z0 + z1 + z2) * 0.333333;
          }
        }
      }

      // Whole-building cutout decision (NEVER slices a building in half!)
      const hasCutouts = nearbyCutouts && nearbyCutouts.length > 0;
      const hasBoxes = coveredBoxes && coveredBoxes.length > 0;
      const cCulled = new Uint8Array(triCount);
      if (hasBoxes || hasCutouts) {
        for (let r = 0; r < triCount; r++) {
          if (!cInit[r]) continue;
          const bx = 0.5 * (cMinX[r] + cMaxX[r]);
          const bz = 0.5 * (cMinZ[r] + cMaxZ[r]);
          if ((hasBoxes && pointInAnyBox(bx, bz, coveredBoxes)) || (hasCutouts && pointInAnyCutout(bx, bz, nearbyCutouts))) {
            cCulled[r] = 1;
          }
        }
      }

      const wPos = [], wNrm = [], wUv = [], wCol = [], wCent = [];
      // 3 specialized roof buckets: 0 = concrete terrace, 1 = terracotta clay tile, 2 = corrugated metal
      const rBuckets = [
        { key: 'concrete',   mat: sharedRoofPool.concrete,   scale: 16.0, pos: [], nrm: [], uv: [], col: [], cent: [] },
        { key: 'terracotta', mat: sharedRoofPool.terracotta, scale: 7.5,  pos: [], nrm: [], uv: [], col: [], cent: [] },
        { key: 'metal',      mat: sharedRoofPool.metal,      scale: 8.5,  pos: [], nrm: [], uv: [], col: [], cent: [] },
      ];
      const ROT_COS = [1, 0, -1, 0];
      const ROT_SIN = [0, 1, 0, -1];

      for (let t = 0; t < triCount; t++) {
        const r = findRoot(t);
        if (cCulled[r]) continue;

        const vi0 = idxAttr ? idxAttr.getX(t * 3) : t * 3;
        const vi1 = idxAttr ? idxAttr.getX(t * 3 + 1) : t * 3 + 1;
        const vi2 = idxAttr ? idxAttr.getX(t * 3 + 2) : t * 3 + 2;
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

        // Deterministic per-building architectural identity (consistent across entire building!)
        const bx = 0.5 * (cMinX[r] + cMaxX[r]);
        const bz = 0.5 * (cMinZ[r] + cMaxZ[r]);
        const bMinY = cMinY[r];
        const h1 = hash2D(Math.round(bx * 0.5), Math.round(bz * 0.5));
        const h2 = hash2D(Math.round(bx * 0.37 + 17.1), Math.round(bz * 0.43 + 31.7));

        let cr = 0.88 + h1 * 0.13;
        let cg = 0.88 + ((h1 * 5.73 + h2 * 0.4) % 1) * 0.12;
        let cb = 0.87 + ((h2 * 7.19 + h1 * 0.3) % 1) * 0.13;

        // Properly normalized vertex color tint (prevents UINT8/UINT16 255x HDR blow-out!)
        if (colAttr) {
          const nc = readNormalizedColor(colAttr, vi0);
          cr *= (0.78 + 0.22 * nc[0]);
          cg *= (0.78 + 0.22 * nc[1]);
          cb *= (0.78 + 0.22 * nc[2]);
        }

        const isRoof = Math.abs(fny) > 0.65;
        if (isRoof) {
          let bIdx = 0; // concrete terrace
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
              bIdx = 1; // Ngói đất nung Sài Gòn
              rr *= 1.04; rg *= 0.95; rb *= 0.90;
            } else if (h1 < 0.72) {
              bIdx = 2; // Tôn lạnh / tôn sóng Sài Gòn
              if (h2 < 0.40) { rr *= 0.56; rg *= 0.74; rb *= 0.88; }      // Tôn xanh dương
              else if (h2 < 0.70) { rr *= 0.88; rg *= 0.54; rb *= 0.48; } // Tôn đỏ đô
              else { rr *= 0.86; rg *= 0.89; rb *= 0.91; }                // Tôn kẽm xám sáng
            } else {
              bIdx = 0; // Sân thượng bê tông nhà phố
              rr *= 0.94; rg *= 0.94; rb *= 0.92;
            }
          } else {
            // Apartment & Modern Tower flat concrete roofs
            bIdx = 0;
            rr *= 0.92; rg *= 0.93; rb *= 0.94;
          }

          const bk = rBuckets[bIdx];
          const rotIdx = Math.floor(h2 * 4) & 3;
          const rCos = ROT_COS[rotIdx], rSin = ROT_SIN[rotIdx];
          const invS = 1.0 / bk.scale;
          const dx0 = x0 - bx, dz0 = z0 - bz;
          const dx1 = x1 - bx, dz1 = z1 - bz;
          const dx2 = x2 - bx, dz2 = z2 - bz;

          bk.pos.push(x0, y0, z0, x1, y1, z1, x2, y2, z2);
          bk.nrm.push(fnx, fny, fnz, fnx, fny, fnz, fnx, fny, fnz);
          bk.uv.push(
            (dx0 * rCos - dz0 * rSin) * invS + h1, (dx0 * rSin + dz0 * rCos) * invS + h2,
            (dx1 * rCos - dz1 * rSin) * invS + h1, (dx1 * rSin + dz1 * rCos) * invS + h2,
            (dx2 * rCos - dz2 * rSin) * invS + h1, (dx2 * rSin + dz2 * rCos) * invS + h2
          );
          bk.col.push(rr, rg, rb, rr, rg, rb, rr, rg, rb);
          bk.cent.push(bx, bz);
        } else {
          // True horizontal wall-tangent UV (zero diagonal stretching!) + ground-base aligned vertical floors
          let tx = -fnz, tz = fnx;
          const tlen = Math.hypot(tx, tz) || 1.0;
          tx /= tlen; tz /= tlen;
          const invW = 1.0 / cfg.w;
          const invH = 1.0 / cfg.h;
          const u0 = ((x0 - bx) * tx + (z0 - bz) * tz) * invW + h1;
          const u1 = ((x1 - bx) * tx + (z1 - bz) * tz) * invW + h1;
          const u2 = ((x2 - bx) * tx + (z2 - bz) * tz) * invW + h1;
          const uvY0 = Math.max(0.0, y0 - bMinY) * invH;
          const uvY1 = Math.max(0.0, y1 - bMinY) * invH;
          const uvY2 = Math.max(0.0, y2 - bMinY) * invH;

          wPos.push(x0, y0, z0, x1, y1, z1, x2, y2, z2);
          wNrm.push(fnx, fny, fnz, fnx, fny, fnz, fnx, fny, fnz);
          wUv.push(u0, uvY0, u1, uvY1, u2, uvY2);
          wCol.push(cr, cg, cb, cr, cg, cb, cr, cg, cb);
          wCent.push(bx, bz);
        }
      }

      // Rooftop mechanical penthouses & chillers/water tanks anchored strictly on real flat roof triangles
      const techConc = { key: 'tech_concrete', mat: sharedRoofPool.concrete, pos: [], nrm: [], uv: [], col: [], cent: [] };
      const techMetal = { key: 'tech_metal', mat: sharedRoofPool.metal, pos: [], nrm: [], uv: [], col: [], cent: [] };
      function pushTechBox(bk, cx, y0, cz, hx, hy, hz, rCol, gCol, bCol, bx, bz) {
        const y1 = y0 + hy;
        const xA = cx - hx, xB = cx + hx, zA = cz - hz, zB = cz + hz;
        const faces = [
          // Top (+Y)
          [[xA, y1, zB], [xB, y1, zB], [xB, y1, zA], [xA, y1, zA], [0, 1, 0]],
          // +Z
          [[xA, y0, zB], [xB, y0, zB], [xB, y1, zB], [xA, y1, zB], [0, 0, 1]],
          // -Z
          [[xB, y0, zA], [xA, y0, zA], [xA, y1, zA], [xB, y1, zA], [0, 0, -1]],
          // +X
          [[xB, y0, zB], [xB, y0, zA], [xB, y1, zA], [xB, y1, zB], [1, 0, 0]],
          // -X
          [[xA, y0, zA], [xA, y0, zB], [xA, y1, zB], [xA, y1, zA], [-1, 0, 0]],
        ];
        faces.forEach(([p0, p1, p2, p3, n]) => {
          bk.pos.push(p0[0], p0[1], p0[2], p1[0], p1[1], p1[2], p2[0], p2[1], p2[2]);
          bk.pos.push(p0[0], p0[1], p0[2], p2[0], p2[1], p2[2], p3[0], p3[1], p3[2]);
          for (let k = 0; k < 6; k++) {
            bk.nrm.push(n[0], n[1], n[2]);
            bk.col.push(rCol, gCol, bCol);
          }
          bk.uv.push(0, 0, 0.25, 0, 0.25, 0.25, 0, 0, 0.25, 0.25, 0, 0.25);
          bk.cent.push(bx, bz, bx, bz);
        });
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
          // Concrete elevator core penthouse
          pushTechBox(techConc, cTopX[r], cTopY[r] - 0.1, cTopZ[r], halfW, pentH, halfW * 0.85, 0.82, 0.83, 0.85, bx, bz);
          // Metallic HVAC chiller / rooftop water tank unit adjacent to penthouse
          if (spanMin >= 11.0 && cTopArea[r] >= 42.0) {
            const offSign = hSeed > 0.5 ? 1 : -1;
            const cOff = halfW + 0.9;
            pushTechBox(techMetal, cTopX[r] + offSign * cOff * 0.45, cTopY[r] - 0.1, cTopZ[r] + offSign * 0.35, halfW * 0.48, pentH * 0.58, halfW * 0.48, 0.76, 0.80, 0.84, bx, bz);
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

      const outMeshes = [];
      if (wPos.length > 0) {
        const wg = new THREE.BufferGeometry();
        wg.setAttribute('position', new THREE.Float32BufferAttribute(wPos, 3));
        wg.setAttribute('normal', new THREE.Float32BufferAttribute(wNrm, 3));
        wg.setAttribute('uv', new THREE.Float32BufferAttribute(wUv, 2));
        wg.setAttribute('color', new THREE.Float32BufferAttribute(wCol, 3));
        wg.computeBoundingSphere();
        const wm = new THREE.Mesh(wg, sharedWallMats[arch]);
        wm.name = origMesh.name + '_WALL';
        wm.userData.triCenters = new Float32Array(wCent);
        wm.castShadow = true;
        wm.receiveShadow = true;
        outMeshes.push(wm);
      }
      for (let bIdx = 0; bIdx < rBuckets.length; bIdx++) {
        const bk = rBuckets[bIdx];
        if (bk.pos.length === 0) continue;
        const rg = new THREE.BufferGeometry();
        rg.setAttribute('position', new THREE.Float32BufferAttribute(bk.pos, 3));
        rg.setAttribute('normal', new THREE.Float32BufferAttribute(bk.nrm, 3));
        rg.setAttribute('uv', new THREE.Float32BufferAttribute(bk.uv, 2));
        rg.setAttribute('color', new THREE.Float32BufferAttribute(bk.col, 3));
        rg.computeBoundingSphere();
        const rm = new THREE.Mesh(rg, bk.mat);
        rm.name = origMesh.name + '_ROOF_' + bk.key.toUpperCase();
        rm.userData.triCenters = new Float32Array(bk.cent);
        rm.castShadow = true;
        rm.receiveShadow = true;
        outMeshes.push(rm);
      }
      [techConc, techMetal].forEach(bk => {
        if (bk.pos.length === 0) return;
        const tg = new THREE.BufferGeometry();
        tg.setAttribute('position', new THREE.Float32BufferAttribute(bk.pos, 3));
        tg.setAttribute('normal', new THREE.Float32BufferAttribute(bk.nrm, 3));
        tg.setAttribute('uv', new THREE.Float32BufferAttribute(bk.uv, 2));
        tg.setAttribute('color', new THREE.Float32BufferAttribute(bk.col, 3));
        tg.computeBoundingSphere();
        const tm = new THREE.Mesh(tg, bk.mat);
        tm.name = origMesh.name + '_' + bk.key.toUpperCase();
        tm.userData.triCenters = new Float32Array(bk.cent);
        tm.userData.isRoofDetail = true;
        tm.visible = !!graphicsOptions.roofDetails;
        tm.castShadow = true;
        tm.receiveShadow = true;
        outMeshes.push(tm);
      });
      return outMeshes;
    }

    function upgradeWaterMesh(mesh) {
      const geo = mesh.geometry;
      if (geo && geo.attributes && geo.attributes.position) {
        const pos = geo.attributes.position;
        const uvs = new Float32Array(pos.count * 2);
        for (let i = 0; i < pos.count; i++) {
          uvs[i * 2]     = pos.getX(i) / 58.0;
          uvs[i * 2 + 1] = pos.getZ(i) / 58.0;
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

    function upgradeRoadMesh(mesh) {
      if (mesh.material) {
        const ms = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        ms.forEach(m => m && m.dispose());
      }
      mesh.material = sharedRoadMat;
      mesh.castShadow = false;
      mesh.receiveShadow = true;
      return mesh;
    }

    function ensureBoxUVsOnGeometry(geo, scaleW, scaleH) {
      if (!geo || !geo.attributes || !geo.attributes.position || geo.attributes.uv) return;
      const pos = geo.attributes.position;
      const nrm = geo.attributes.normal;
      const uvs = new Float32Array(pos.count * 2);
      for (let i = 0; i < pos.count; i++) {
        const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
        const nx = nrm ? Math.abs(nrm.getX(i)) : 0;
        const ny = nrm ? Math.abs(nrm.getY(i)) : 0;
        const nz = nrm ? Math.abs(nrm.getZ(i)) : 1;
        if (ny > 0.65) {
          uvs[i * 2] = x / 24.0; uvs[i * 2 + 1] = z / 24.0;
        } else if (nx > nz) {
          uvs[i * 2] = z / scaleW; uvs[i * 2 + 1] = y / scaleH;
        } else {
          uvs[i * 2] = x / scaleW; uvs[i * 2 + 1] = y / scaleH;
        }
      }
      geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
    }

    const isMobileHint = (typeof window !== 'undefined') && (Math.min(window.innerWidth, window.innerHeight) < 540 || window.innerWidth < 768);

    function downscaleTextureIfNeeded(tex, maxDim) {
      if (!tex || !tex.image || tex.userData && tex.userData._downscaledTo && tex.userData._downscaledTo <= maxDim) return;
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

    // 6. Enhance Hero Landmarks (Preserves Authored LOD3 PBR Maps + VRAM Budget + Fixes Mega-Cluster Ground Z-Fighting!)
    function enhanceLandmarkScene(gltfScene, registerNightFn, landmarkId) {
      const towerMatRef = sharedWallMats.modern_tower;
      const aptMatRef = sharedWallMats.apartment;
      const lmMapCap = isMobileHint ? 512 : 1024;
      const lmAuxCap = isMobileHint ? 256 : 512;
      gltfScene.traverse(obj => {
        if (!obj.isMesh) return;
        const objName = (obj.name || '').toUpperCase();

        // Hide oversized 4.8x3.3km flat green rectangular pad on Tan Son Nhat so real Esri terrain shows cleanly
        if (objName.includes('AIRFIELD_GRADED_TURF_PAD')) {
          obj.visible = false;
          return;
        }

        const isFlatGroundMesh =
          objName.includes('RUNWAYS_') ||
          objName.includes('APRONS_') ||
          objName.includes('RWY_MARKINGS_') ||
          objName.includes('GREEN_CAMPUS_BASE') ||
          objName.includes('GREEN_PAD') ||
          objName.includes('DEPOT_30_TRACKS') ||
          objName.includes('XA_LO_HA_NOI');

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
            m.polygonOffsetFactor = objName.includes('RWY_MARKINGS_') ? -4 : -2;
            m.polygonOffsetUnits = objName.includes('RWY_MARKINGS_') ? -4 : -2;
          }

          if (hasNativePbr) {
            // Native LOD3 PBR Hero Landmark: preserve authored PBR roughness/metalness/albedo/normal/emissive maps!
            if (m.map) m.map.anisotropy = maxAniso;
            if (m.normalMap) m.normalMap.anisotropy = maxAniso;
            if (nm.includes('GLASS') || nm.includes('CURTAIN') || nm.includes('GLAZING') || nm.includes('WINDOW')) {
              m.envMapIntensity = 1.55;
            } else if (nm.includes('STEEL') || nm.includes('ALU') || nm.includes('BRONZE') || nm.includes('METAL') || nm.includes('SPIRE')) {
              m.envMapIntensity = 1.35;
            } else {
              m.envMapIntensity = 0.72;
            }
          } else if (nm.includes('GLASS') || nm.includes('CURTAIN') || nm.includes('WINDOW') || nm.includes('FACADE')) {
            m.roughness = Math.min(m.roughness ?? 0.25, 0.16);
            m.metalness = Math.max(m.metalness ?? 0.5, 0.70);
            m.envMapIntensity = 1.65;
            if (!m.map && !m.normalMap && towerMatRef) {
              ensureBoxUVsOnGeometry(obj.geometry, 26.0, 30.0);
              m.normalMap = towerMatRef.normalMap;
              m.normalScale = new THREE.Vector2(0.55, 0.55);
              m.roughnessMap = towerMatRef.roughnessMap;
              if (!m.emissiveMap) {
                m.emissiveMap = towerMatRef.emissiveMap;
                m.emissive = new THREE.Color(0xffe0a8);
              }
            }
          } else if (nm.includes('STEEL') || nm.includes('ALU') || nm.includes('MULLION') || nm.includes('SPIRE') || nm.includes('METAL')) {
            m.roughness = Math.min(m.roughness ?? 0.35, 0.28);
            m.metalness = Math.max(m.metalness ?? 0.7, 0.80);
            m.envMapIntensity = 1.40;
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
            m.roughness = Math.max(m.roughness ?? 0.76, 0.78);
            m.metalness = Math.min(m.metalness ?? 0.12, 0.12);
            m.envMapIntensity = 0.55;
            if (!m.map && !m.normalMap) {
              if (m.color && m.color.r > 0.88 && m.color.g > 0.88 && m.color.b > 0.88) {
                m.color.multiplyScalar(0.84);
              }
              if (aptMatRef && !isFlatGroundMesh && !nm.includes('ROAD') && !nm.includes('GROUND') && !nm.includes('PARK') && !nm.includes('PLAZA') && !nm.includes('ROOF')) {
                ensureBoxUVsOnGeometry(obj.geometry, 26.0, 26.0);
                m.normalMap = aptMatRef.normalMap;
                m.normalScale = new THREE.Vector2(0.45, 0.45);
                m.roughnessMap = aptMatRef.roughnessMap;
              }
            }
          }
          if (registerNightFn) registerNightFn(m, true);
        });
      });
    }

    // 7. Enhance LOD3 Q1 Microblocks (Native PBR Preserved + VRAM Budget + Landmark Cutout Suppression + Anti-Z-Fight!)
    function enhanceMicroblockMesh(mesh, layer, nearbyCutouts, registerNightFn) {
      if (layer === 'buildings' && nearbyCutouts && nearbyCutouts.length > 0) {
        const kept = filterMeshTrianglesInPlace(mesh, null, nearbyCutouts);
        if (!kept) return false;
      }
      if (layer === 'water') {
        upgradeWaterMesh(mesh);
        return true;
      }
      mesh.castShadow = layer === 'buildings';
      mesh.receiveShadow = true;
      const mats = Array.isArray(mesh.material) ? mesh.material : (mesh.material ? [mesh.material] : []);
      const mapCap = layer === 'terrain' ? (isMobileHint ? 512 : 1024) : (isMobileHint ? 256 : 512);
      const auxCap = 256;
      mats.forEach(m => {
        if (!m) return;
        applyMaterialTextureBudget(m, mapCap, auxCap);
        if (m.map) m.map.anisotropy = maxAniso;
        if (m.normalMap) m.normalMap.anisotropy = maxAniso;
        if (layer === 'terrain') {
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
          m.envMapIntensity = 0.85;
          if (registerNightFn) registerNightFn(m, true);
        }
      });
      return true;
    }

    // 8. Time-of-Day Sky, Water, PMREM & Night Emissive Sync
    function updateEnvironment(minutes, dayFactor, sunElev, sunAzim, nightFactor) {
      const isGolden = sunElev < 0.38 && sunElev > -0.14;
      const topNight = new THREE.Color(0x071226), topDay = new THREE.Color(0x2874c4), topGolden = new THREE.Color(0x2f5388);
      const horNight = new THREE.Color(0x132642), horDay = new THREE.Color(0xbce2f5), horGolden = new THREE.Color(0xf0a974);
      const gndNight = new THREE.Color(0x0d1522), gndDay = new THREE.Color(0x4c5f72), gndGolden = new THREE.Color(0x4f4648);
      const sunDay   = new THREE.Color(0xfff6e5), sunGolden = new THREE.Color(0xffbe76);

      const cTop = topNight.clone().lerp(isGolden ? topGolden : topDay, dayFactor);
      const cHor = horNight.clone().lerp(isGolden ? horGolden : horDay, dayFactor);
      const cGnd = gndNight.clone().lerp(isGolden ? gndGolden : gndDay, dayFactor);
      const cSun = isGolden ? sunGolden : sunDay;

      const sunU = 0.5 + Math.atan2(sunAzim * 0.85, 0.45) / (Math.PI * 2);
      const sunV = 0.5 - Math.asin(Math.max(0.05, Math.min(0.95, sunElev * 0.85 + 0.14))) / Math.PI;
      paintEquirectSky(
        '#' + cTop.getHexString(),
        '#' + cHor.getHexString(),
        '#' + cGnd.getHexString(),
        '#' + cSun.getHexString(),
        sunU,
        sunV,
        Math.max(0.06, dayFactor),
        graphicsOptions.atmosphereSky
      );

      cloudDome.visible = !!graphicsOptions.atmosphereSky;
      cloudMat.color.copy(cHor).lerp(new THREE.Color(0xffffff), 0.45 * dayFactor);
      cloudMat.opacity = graphicsOptions.atmosphereSky ? (0.14 + dayFactor * 0.30) : 0.0;

      // Tint Saigon River dynamically with sun phase (richer deep teal-blue) & sync AAA water shader uniforms
      const waterNight = new THREE.Color(0x061622), waterDay = new THREE.Color(0x135368), waterGolden = new THREE.Color(0x254959);
      sharedWaterMat.color.copy(waterNight).lerp(isGolden ? waterGolden : waterDay, dayFactor);
      waterUniforms.uWaterSkyColor.value.copy(cHor).lerp(cTop, 0.45);
      waterUniforms.uWaterSunDir.value.set(sunAzim, Math.max(0.18, sunElev), 0.5).normalize();

      lastDayFactor = dayFactor;
      const effNight = updateNightFactor(nightFactor);
      waterUniforms.uWaterNightFactor.value = effNight;

      if (Math.abs(minutes - lastPmremMinutes) >= 24 || !envRT) {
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
      sharedRoadMat.emissiveIntensity = eff * 0.14;
      waterUniforms.uWaterNightFactor.value = eff;
      const beaconShow = !!graphicsOptions.atmosphereSky && eff > 0.12;
      nightBeaconGroup.visible = beaconShow;
      if (beaconShow) {
        const bAlpha = Math.max(0, Math.min(1, (eff - 0.12) / 0.88)) * 0.82;
        Object.values(beaconMats).forEach(bm => { bm.opacity = bAlpha; });
      }
      return eff;
    }

    // 8B. Real-Time Urban Vitality System (5 GPU InstancedMesh Draw Calls: Vehicles + Waterbuses + River Wakes)
    const cityLifeGroup = new THREE.Group();
    cityLifeGroup.name = 'SAIGON_CITY_LIFE_INSTANCED';
    scene.add(cityLifeGroup);

    const cityLifeState = {
      ready: false,
      cars: [],
      boats: [],
      carBodyInst: null,
      carHeadInst: null,
      carTailInst: null,
      carHeadMat: null,
      carTailMat: null,
      boatHullInst: null,
      boatWakeInst: null,
      dummy: new THREE.Object3D(),
      upVec: new THREE.Vector3(0, 1, 0),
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

    function updateCityLifeMatrices(dt) {
      if (!cityLifeState.ready || !cityLifeGroup.visible) return;
      const dummy = cityLifeState.dummy;
      const pos = new THREE.Vector3();
      const dir = new THREE.Vector3();

      const cars = cityLifeState.cars;
      for (let i = 0; i < cars.length; i++) {
        const c = cars[i];
        c.dist += c.speed * c.dirSign * dt;
        samplePolyline(c.runner, c.dist, pos, dir);
        if (c.dirSign < 0) dir.negate();
        // Keep right-hand traffic lane offset (2.3m right of centerline)
        const rightX = -dir.z;
        const rightZ = dir.x;
        const wx = pos.x + rightX * c.laneOffset;
        const wy = pos.y + 0.65;
        const wz = pos.z + rightZ * c.laneOffset;
        const yaw = Math.atan2(dir.x, dir.z);

        dummy.position.set(wx, wy, wz);
        dummy.rotation.set(0, yaw, 0);
        dummy.scale.set(1, 1, 1);
        dummy.updateMatrix();
        cityLifeState.carBodyInst.setMatrixAt(i, dummy.matrix);

        dummy.position.set(wx + dir.x * 2.05, wy - 0.10, wz + dir.z * 2.05);
        dummy.updateMatrix();
        cityLifeState.carHeadInst.setMatrixAt(i, dummy.matrix);

        dummy.position.set(wx - dir.x * 2.05, wy - 0.08, wz - dir.z * 2.05);
        dummy.updateMatrix();
        cityLifeState.carTailInst.setMatrixAt(i, dummy.matrix);
      }
      cityLifeState.carBodyInst.instanceMatrix.needsUpdate = true;
      cityLifeState.carHeadInst.instanceMatrix.needsUpdate = true;
      cityLifeState.carTailInst.instanceMatrix.needsUpdate = true;

      const boats = cityLifeState.boats;
      for (let i = 0; i < boats.length; i++) {
        const b = boats[i];
        b.dist += b.speed * b.dirSign * dt;
        samplePolyline(b.runner, b.dist, pos, dir);
        if (b.dirSign < 0) dir.negate();
        const yaw = Math.atan2(dir.x, dir.z);

        dummy.position.set(pos.x, pos.y + 1.0, pos.z);
        dummy.rotation.set(0, yaw, 0);
        dummy.scale.set(1, 1, 1);
        dummy.updateMatrix();
        cityLifeState.boatHullInst.setMatrixAt(i, dummy.matrix);

        dummy.position.set(pos.x - dir.x * 16.0, pos.y + 0.10, pos.z - dir.z * 16.0);
        dummy.rotation.set(-Math.PI * 0.5, 0, yaw);
        dummy.updateMatrix();
        cityLifeState.boatWakeInst.setMatrixAt(i, dummy.matrix);
      }
      cityLifeState.boatHullInst.instanceMatrix.needsUpdate = true;
      cityLifeState.boatWakeInst.instanceMatrix.needsUpdate = true;
    }

    if (typeof fetch === 'function') {
      fetch('./assets/gis/city_life_corridors.json')
        .then(r => (r.ok ? r.json() : null))
        .then(data => {
          if (!data || !Array.isArray(data.roads)) return;
          const roadRunners = data.roads
            .filter(r => r.pts && r.pts.length >= 2)
            .map(r => buildPolylineRunner(r.pts))
            .filter(r => r.total > 40);
          const riverRunners = (data.river_lanes || [])
            .filter(r => r.pts && r.pts.length >= 2)
            .map(r => buildPolylineRunner(r.pts))
            .filter(r => r.total > 120);

          const carPalette = [
            new THREE.Color(0xf8fafc),
            new THREE.Color(0xcbd5e1),
            new THREE.Color(0x334155),
            new THREE.Color(0x1e3a8a),
            new THREE.Color(0x16a34a),
            new THREE.Color(0xf59e0b),
            new THREE.Color(0x991b1b),
          ];

          roadRunners.forEach((runner, rIdx) => {
            const countOnRoad = Math.max(4, Math.min(12, Math.floor(runner.total / 145)));
            for (let k = 0; k < countOnRoad; k++) {
              cityLifeState.cars.push({
                runner,
                dist: (k / countOnRoad) * runner.total + (rIdx * 19.3),
                speed: 9.5 + ((rIdx + k) % 5) * 1.8,
                dirSign: k % 2 === 0 ? 1 : -1,
                laneOffset: 2.35 + (k % 3) * 0.45,
                color: carPalette[(rIdx * 3 + k) % carPalette.length],
              });
            }
          });

          riverRunners.forEach((runner, lIdx) => {
            const boatCount = 6;
            for (let k = 0; k < boatCount; k++) {
              cityLifeState.boats.push({
                runner,
                dist: (k / boatCount) * runner.total + lIdx * 180.0,
                speed: 6.5 + (k % 3) * 1.4,
                dirSign: (lIdx + k) % 2 === 0 ? 1 : -1,
              });
            }
          });

          const nCars = cityLifeState.cars.length;
          if (nCars > 0) {
            const bodyGeo = new THREE.BoxGeometry(1.9, 1.35, 4.1);
            const bodyMat = new THREE.MeshLambertMaterial({ color: 0xffffff });
            const headGeo = new THREE.BoxGeometry(1.45, 0.30, 0.24);
            const headMat = new THREE.MeshBasicMaterial({ color: 0xfff3d1 });
            const tailGeo = new THREE.BoxGeometry(1.45, 0.28, 0.22);
            const tailMat = new THREE.MeshBasicMaterial({ color: 0xff2b38 });

            cityLifeState.carBodyInst = new THREE.InstancedMesh(bodyGeo, bodyMat, nCars);
            cityLifeState.carHeadInst = new THREE.InstancedMesh(headGeo, headMat, nCars);
            cityLifeState.carTailInst = new THREE.InstancedMesh(tailGeo, tailMat, nCars);
            cityLifeState.carHeadMat = headMat;
            cityLifeState.carTailMat = tailMat;

            for (let i = 0; i < nCars; i++) {
              cityLifeState.carBodyInst.setColorAt(i, cityLifeState.cars[i].color);
            }
            if (cityLifeState.carBodyInst.instanceColor) cityLifeState.carBodyInst.instanceColor.needsUpdate = true;

            [cityLifeState.carBodyInst, cityLifeState.carHeadInst, cityLifeState.carTailInst].forEach(inst => {
              inst.frustumCulled = false;
              inst.castShadow = false;
              inst.receiveShadow = false;
              cityLifeGroup.add(inst);
            });
          }

          const nBoats = cityLifeState.boats.length;
          if (nBoats > 0) {
            const hullGeo = new THREE.BoxGeometry(4.8, 2.2, 18.0);
            const hullMat = new THREE.MeshStandardMaterial({ color: 0xf1f5f9, roughness: 0.45, metalness: 0.25 });
            const wakeGeo = new THREE.PlaneGeometry(7.8, 22.0);
            const wakeMat = new THREE.MeshBasicMaterial({
              color: 0xe2f1f8,
              transparent: true,
              opacity: 0.28,
              depthWrite: false,
              polygonOffset: true,
              polygonOffsetFactor: -4,
            });
            cityLifeState.boatHullInst = new THREE.InstancedMesh(hullGeo, hullMat, nBoats);
            cityLifeState.boatWakeInst = new THREE.InstancedMesh(wakeGeo, wakeMat, nBoats);
            [cityLifeState.boatHullInst, cityLifeState.boatWakeInst].forEach(inst => {
              inst.frustumCulled = false;
              cityLifeGroup.add(inst);
            });
          }

          cityLifeState.ready = true;
          updateCityLifeMatrices(0.016);
        })
        .catch(() => {});
    }

    const graphicsOptions = {
      waterShader: true,
      atmosphereSky: true,
      cityLife: true,
      roofDetails: true,
      qualityTier: 'auto',
    };

    function setGraphicsOption(key, val) {
      graphicsOptions[key] = val;
      if (key === 'waterShader') {
        waterUniforms.uWaterEnabled.value = val ? 1.0 : 0.0;
      } else if (key === 'atmosphereSky') {
        cloudDome.visible = !!val;
        contactAoUniform.value = val ? 1.0 : 0.0;
        updateNightFactor(lastNightSlider);
      } else if (key === 'cityLife') {
        windUniforms.uWindEnabled.value = val ? 1.0 : 0.0;
        cityLifeGroup.visible = !!val;
      } else if (key === 'roofDetails') {
        scene.traverse(obj => {
          if (obj.isMesh && obj.userData && obj.userData.isRoofDetail) {
            obj.visible = !!val;
          }
        });
      }
    }

    function tick(dt, camPos) {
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
      updateCityLifeMatrices(dt);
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
      treePrototypes,
      graphicsOptions,
      setGraphicsOption,
      filterMeshTrianglesInPlace,
      upgradeBuildingMesh,
      upgradeWaterMesh,
      upgradeRoadMesh,
      enhanceLandmarkScene,
      enhanceMicroblockMesh,
      updateEnvironment,
      updateNightFactor,
      getEffectiveNightFactor,
      tick,
    };
  }

  window.HcmcPbrStudio = { create: createPbrStudio };
})();
