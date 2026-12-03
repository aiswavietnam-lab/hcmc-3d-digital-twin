/* ============================================================================
 * pbr_studio_engine.js — HCMC 3D Digital Twin Photorealistic PBR Studio v5.0
 *  - Dynamic Sky Dome + PMREMGenerator IBL Reflections (synced with Saigon Sun)
 *  - World-Space Metric Architectural Wall/Roof Re-UV & 1024x1024 PBR Facades
 *  - Normalized UINT8/UINT16/FLOAT32 COLOR_0 Support (Fixes 98-tile White/Neon Bug)
 *  - Automatic Hero Landmark Cutout & LOD3 Microblock Subregion Suppression
 *  - Anti-Z-Fighting Saigon River Water & Asphalt Road Materials + Native LOD3 PBR
 * ============================================================================ */
(function () {
  'use strict';

  const ARCH_METRICS = {
    tube_house:     { key: 'facade_tube_house',     w: 16.0, h: 13.6, metal: 0.08, rough: 0.92, env: 0.72, roofTint: 0xc97b5d, emiMax: 0.95 },
    shophouse:      { key: 'facade_shophouse',      w: 20.0, h: 16.5, metal: 0.14, rough: 0.88, env: 0.85, roofTint: 0xb8765c, emiMax: 1.05 },
    villa_colonial: { key: 'facade_villa_colonial', w: 18.0, h: 12.0, metal: 0.06, rough: 0.94, env: 0.68, roofTint: 0xa64b34, emiMax: 0.85 },
    apartment:      { key: 'facade_apartment',      w: 28.0, h: 27.2, metal: 0.18, rough: 0.85, env: 0.98, roofTint: 0xbec3c9, emiMax: 1.15 },
    modern_tower:   { key: 'facade_modern_tower',   w: 28.0, h: 32.0, metal: 0.64, rough: 0.52, env: 1.65, roofTint: 0x9aa4b2, emiMax: 1.45 },
    industrial:     { key: 'facade_industrial',     w: 24.0, h: 12.0, metal: 0.32, rough: 0.82, env: 0.82, roofTint: 0x7b8ea3, emiMax: 0.65 },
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

    // 1. Dynamic Procedural Sky Dome + Native PMREM IBL
    const skyCanvas = document.createElement('canvas');
    skyCanvas.width = 256;
    skyCanvas.height = 128;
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
    const visibleSkyDome = new THREE.Mesh(new THREE.SphereGeometry(38000, 28, 18), visibleSkyMat);
    visibleSkyDome.frustumCulled = false;
    visibleSkyDome.renderOrder = -10;
    scene.add(visibleSkyDome);

    let envRT = null;
    let lastPmremMinutes = -999;

    function paintEquirectSky(topHex, horHex, gndHex, sunHex, sunU, sunV, sunGlow) {
      const w = skyCanvas.width;
      const h = skyCanvas.height;
      const grad = skyCtx.createLinearGradient(0, 0, 0, h);
      grad.addColorStop(0.00, topHex);
      grad.addColorStop(0.36, topHex);
      grad.addColorStop(0.50, horHex);
      grad.addColorStop(0.62, gndHex);
      grad.addColorStop(1.00, gndHex);
      skyCtx.fillStyle = grad;
      skyCtx.fillRect(0, 0, w, h);

      if (sunGlow > 0.05) {
        const sx = sunU * w;
        const sy = sunV * h;
        const glowR = w * 0.22;
        const rg = skyCtx.createRadialGradient(sx, sy, 2, sx, sy, glowR);
        rg.addColorStop(0.0, sunHex);
        rg.addColorStop(0.22, sunHex + 'bb');
        rg.addColorStop(0.55, sunHex + '33');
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

    // 2. Shared Saigon 1024x1024 PBR Materials (Zero VRAM duplication across 143+ tiles!)
    const sharedWallMats = {};
    const sharedRoofMats = {};
    const roofAlbedo = loadRepeatTex('./assets/pbr/roof_saigon_albedo.jpg', true);
    const roofNormal = loadRepeatTex('./assets/pbr/roof_saigon_normal.jpg', false);
    const roofRough  = loadRepeatTex('./assets/pbr/roof_saigon_rough.jpg', false);

    Object.keys(ARCH_METRICS).forEach(arch => {
      const cfg = ARCH_METRICS[arch];
      const base = './assets/pbr/' + cfg.key;
      const wallMat = new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_WALL_' + arch.toUpperCase(),
        map: loadRepeatTex(base + '_albedo.jpg', true),
        normalMap: loadRepeatTex(base + '_normal.jpg', false),
        normalScale: new THREE.Vector2(0.85, 0.85),
        roughnessMap: loadRepeatTex(base + '_rough.jpg', false),
        roughness: cfg.rough,
        metalness: cfg.metal,
        emissive: new THREE.Color(0xffffff),
        emissiveMap: loadRepeatTex(base + '_emissive.jpg', true),
        emissiveIntensity: 0.38 * cfg.emiMax,
        vertexColors: true,
        envMapIntensity: cfg.env,
      });
      wallMat.userData = { isStudioShared: true, emiMax: cfg.emiMax };
      sharedWallMats[arch] = wallMat;

      const roofMat = new THREE.MeshStandardMaterial({
        name: 'STUDIO_PBR_ROOF_' + arch.toUpperCase(),
        color: new THREE.Color(cfg.roofTint),
        map: roofAlbedo,
        normalMap: roofNormal,
        normalScale: new THREE.Vector2(0.65, 0.65),
        roughnessMap: roofRough,
        roughness: 0.86,
        metalness: arch === 'modern_tower' || arch === 'industrial' ? 0.28 : 0.10,
        vertexColors: true,
        envMapIntensity: 0.72,
      });
      roofMat.userData = { isStudioShared: true };
      sharedRoofMats[arch] = roofMat;
    });

    // Shared Animated Saigon River PBR Water Material (with Anti-Z-Fighting polygonOffset)
    const waterNormalTex = loadRepeatTex('./assets/pbr/water_normal.png', false);
    const sharedWaterMat = new THREE.MeshStandardMaterial({
      name: 'STUDIO_SAIGON_RIVER_WATER',
      color: new THREE.Color(0x11495c),
      normalMap: waterNormalTex,
      normalScale: new THREE.Vector2(0.72, 0.72),
      roughness: 0.18,
      metalness: 0.42,
      envMapIntensity: 1.12,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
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
        // Non-indexed fallback: collapse removed triangles to degenerate zero-area
        let keptAny = false;
        let changed = false;
        for (let t = 0; t < triCount; t++) {
          const i0 = t * 3, i1 = i0 + 1, i2 = i0 + 2;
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

    // 5. Metric World-Space Re-UV + Wall/Roof Split + Landmark Cutout + Microblock Subregion Cutout Engine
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

      const triCount = idxAttr ? (idxAttr.count / 3) : (posAttr.count / 3);
      const wPos = [], wNrm = [], wUv = [], wCol = [];
      const rPos = [], rNrm = [], rUv = [], rCol = [];

      const v0 = new THREE.Vector3(), v1 = new THREE.Vector3(), v2 = new THREE.Vector3();
      const e1 = new THREE.Vector3(), e2 = new THREE.Vector3(), fn = new THREE.Vector3();
      const hasCutouts = nearbyCutouts && nearbyCutouts.length > 0;
      const hasBoxes = coveredBoxes && coveredBoxes.length > 0;

      for (let t = 0; t < triCount; t++) {
        const i0 = idxAttr ? idxAttr.getX(t * 3) : t * 3;
        const i1 = idxAttr ? idxAttr.getX(t * 3 + 1) : t * 3 + 1;
        const i2 = idxAttr ? idxAttr.getX(t * 3 + 2) : t * 3 + 2;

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

        // Suppress triangles covered by a high-detail LOD3 Microblock (500x500m)
        if (hasBoxes && pointInAnyBox(cx, cz, coveredBoxes)) continue;

        // Suppress redundant LOD1 box triangles overlapping a Hero Landmark!
        if (hasCutouts && pointInAnyCutout(cx, cz, nearbyCutouts)) continue;

        e1.subVectors(v1, v0);
        e2.subVectors(v2, v0);
        fn.crossVectors(e1, e2);
        const len = fn.length();
        if (len < 1e-6) continue;
        fn.multiplyScalar(1.0 / len);

        // Coarse spatial hash -> organic Saigon color variety per building block
        const hSeed = hash2D(Math.floor(cx / 14.0), Math.floor(cz / 14.0));
        let cr = 0.86 + hSeed * 0.14;
        let cg = 0.86 + ((hSeed * 7.13) % 1) * 0.13;
        let cb = 0.86 + ((hSeed * 13.37) % 1) * 0.13;

        // Properly normalized vertex color tint (prevents UINT8/UINT16 255x HDR blow-out!)
        if (colAttr) {
          const nc = readNormalizedColor(colAttr, i0);
          cr *= (0.72 + 0.28 * nc[0]);
          cg *= (0.72 + 0.28 * nc[1]);
          cb *= (0.72 + 0.28 * nc[2]);
        }

        const isRoof = Math.abs(fn.y) > 0.65;
        if (isRoof) {
          if (arch === 'tube_house' || arch === 'shophouse') {
            if (hSeed < 0.32) { cr *= 1.04; cg *= 0.72; cb *= 0.62; }      // Ngói / tôn đỏ
            else if (hSeed < 0.58) { cr *= 0.68; cg *= 0.84; cb *= 1.02; } // Tôn xanh Sài Gòn
            else { cr *= 0.90; cg *= 0.90; cb *= 0.88; }                   // Sân thượng bê tông
          }
          rPos.push(v0.x, v0.y, v0.z, v1.x, v1.y, v1.z, v2.x, v2.y, v2.z);
          rNrm.push(fn.x, fn.y, fn.z, fn.x, fn.y, fn.z, fn.x, fn.y, fn.z);
          rUv.push(v0.x / 32.0, v0.z / 32.0, v1.x / 32.0, v1.z / 32.0, v2.x / 32.0, v2.z / 32.0);
          rCol.push(cr, cg, cb, cr, cg, cb, cr, cg, cb);
        } else {
          const useZ = Math.abs(fn.x) > Math.abs(fn.z);
          const u0 = (useZ ? v0.z : v0.x) / cfg.w;
          const u1 = (useZ ? v1.z : v1.x) / cfg.w;
          const u2 = (useZ ? v2.z : v2.x) / cfg.w;
          const uvY0 = v0.y / cfg.h;
          const uvY1 = v1.y / cfg.h;
          const uvY2 = v2.y / cfg.h;
          wPos.push(v0.x, v0.y, v0.z, v1.x, v1.y, v1.z, v2.x, v2.y, v2.z);
          wNrm.push(fn.x, fn.y, fn.z, fn.x, fn.y, fn.z, fn.x, fn.y, fn.z);
          wUv.push(u0, uvY0, u1, uvY1, u2, uvY2);
          wCol.push(cr, cg, cb, cr, cg, cb, cr, cg, cb);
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
        wm.castShadow = true;
        wm.receiveShadow = true;
        outMeshes.push(wm);
      }
      if (rPos.length > 0) {
        const rg = new THREE.BufferGeometry();
        rg.setAttribute('position', new THREE.Float32BufferAttribute(rPos, 3));
        rg.setAttribute('normal', new THREE.Float32BufferAttribute(rNrm, 3));
        rg.setAttribute('uv', new THREE.Float32BufferAttribute(rUv, 2));
        rg.setAttribute('color', new THREE.Float32BufferAttribute(rCol, 3));
        rg.computeBoundingSphere();
        const rm = new THREE.Mesh(rg, sharedRoofMats[arch]);
        rm.name = origMesh.name + '_ROOF';
        rm.castShadow = true;
        rm.receiveShadow = true;
        outMeshes.push(rm);
      }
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
        Math.max(0.06, dayFactor)
      );

      // Tint Saigon River dynamically with sun phase (richer deep teal-blue)
      const waterNight = new THREE.Color(0x061622), waterDay = new THREE.Color(0x135368), waterGolden = new THREE.Color(0x254959);
      sharedWaterMat.color.copy(waterNight).lerp(isGolden ? waterGolden : waterDay, dayFactor);

      updateNightFactor(nightFactor);

      if (Math.abs(minutes - lastPmremMinutes) >= 24 || !envRT) {
        lastPmremMinutes = minutes;
        rebuildPMREM();
      }
    }

    function updateNightFactor(nightFactor) {
      Object.values(sharedWallMats).forEach(m => {
        m.emissiveIntensity = nightFactor * (m.userData.emiMax || 1.0);
      });
      sharedRoadMat.emissiveIntensity = nightFactor * 0.14;
    }

    function tick(dt, camPos) {
      if (camPos) visibleSkyDome.position.copy(camPos);
      waterNormalTex.offset.x = (waterNormalTex.offset.x + dt * 0.024) % 1.0;
      waterNormalTex.offset.y = (waterNormalTex.offset.y + dt * 0.015) % 1.0;
    }

    return {
      sharedWallMats,
      sharedRoofMats,
      sharedWaterMat,
      sharedRoadMat,
      treePrototypes,
      filterMeshTrianglesInPlace,
      upgradeBuildingMesh,
      upgradeWaterMesh,
      upgradeRoadMesh,
      enhanceLandmarkScene,
      enhanceMicroblockMesh,
      updateEnvironment,
      updateNightFactor,
      tick,
    };
  }

  window.HcmcPbrStudio = { create: createPbrStudio };
})();
