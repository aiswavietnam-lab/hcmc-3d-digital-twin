#!/usr/bin/env node
/**
 * draco_compress_worker.mjs — Batch GLB Draco + Texture Optimizer for HCMC 3D Digital Twin
 * Compatible with Three.js r128 GLTFLoader + DRACOLoader.
 *
 * Rules:
 *  - NEVER compress meshes whose name contains "TERRAIN" (preserves exact 0.000m seam lock & CI raw reader).
 *  - Quantize POSITION dynamically so quantization step <= 0.004m (<= 0.4cm).
 *  - Deduplicate embedded images by SHA-256; resize & compress JPEG Q88 4:4:4 for opaque baseColor/emissive,
 *    lossless PNG compressionLevel=9 for normal/metallicRoughness/occlusion or alpha textures.
 *  - Only replace an image buffer if the optimized version is smaller.
 */

import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const TOOLS_NM = process.env.HCMC_TOOLS_NODE_MODULES || 'D:/MAA/HCMC_3D_DIGITAL_TWIN/tools_env/node_modules';
const draco3d = require(path.join(TOOLS_NM, 'draco3dgltf'));
const sharp = require(path.join(TOOLS_NM, 'sharp'));

function pad4Buffer(buf, padByte = 0x20) {
  const rem = buf.length % 4;
  if (rem === 0) return buf;
  const pad = Buffer.alloc(4 - rem, padByte);
  return Buffer.concat([buf, pad]);
}

function parseGlb(filePath) {
  const raw = fs.readFileSync(filePath);
  if (raw.length < 28 || raw.subarray(0, 4).toString('ascii') !== 'glTF') {
    throw new Error(`Invalid GLB header: ${filePath}`);
  }
  const jlen = raw.readUInt32LE(12);
  const jtype = raw.readUInt32LE(16);
  if (jtype !== 0x4e4f534a) throw new Error('Missing JSON chunk');
  const gltf = JSON.parse(raw.subarray(20, 20 + jlen).toString('utf8'));
  const binHeaderOffset = 20 + jlen;
  const blen = raw.readUInt32LE(binHeaderOffset);
  const binStart = binHeaderOffset + 8;
  const bin = raw.subarray(binStart, binStart + blen);
  return { gltf, bin, origSize: raw.length };
}

function writeGlb(filePath, gltf, binChunks) {
  const fullBin = pad4Buffer(Buffer.concat(binChunks), 0x00);
  if (!gltf.buffers || !gltf.buffers.length) {
    gltf.buffers = [{ byteLength: fullBin.length }];
  } else {
    gltf.buffers[0].byteLength = fullBin.length;
    delete gltf.buffers[0].uri;
  }
  const jsonBuf = pad4Buffer(Buffer.from(JSON.stringify(gltf), 'utf8'), 0x20);
  const totalLen = 12 + 8 + jsonBuf.length + 8 + fullBin.length;
  const header = Buffer.alloc(12);
  header.write('glTF', 0, 4, 'ascii');
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(totalLen, 8);

  const jHdr = Buffer.alloc(8);
  jHdr.writeUInt32LE(jsonBuf.length, 0);
  jHdr.writeUInt32LE(0x4e4f534a, 4);

  const bHdr = Buffer.alloc(8);
  bHdr.writeUInt32LE(fullBin.length, 0);
  bHdr.writeUInt32LE(0x004e4942, 4);

  const outBuf = Buffer.concat([header, jHdr, jsonBuf, bHdr, fullBin]);
  const tmpPath = `${filePath}.opt.tmp`;
  fs.writeFileSync(tmpPath, outBuf);
  fs.renameSync(tmpPath, filePath);
  return outBuf.length;
}

const COMP_INFO = {
  5120: { size: 1, arr: Int8Array, signed: true },
  5121: { size: 1, arr: Uint8Array, signed: false },
  5122: { size: 2, arr: Int16Array, signed: true },
  5123: { size: 2, arr: Uint16Array, signed: false },
  5125: { size: 4, arr: Uint32Array, signed: false },
  5126: { size: 4, arr: Float32Array, signed: true },
};

const TYPE_COMPS = {
  SCALAR: 1,
  VEC2: 2,
  VEC3: 3,
  VEC4: 4,
  MAT2: 4,
  MAT3: 9,
  MAT4: 16,
};

function readAccessorArray(gltf, bin, accIdx) {
  const acc = gltf.accessors[accIdx];
  const bv = gltf.bufferViews[acc.bufferView];
  const comp = COMP_INFO[acc.componentType];
  const nComp = TYPE_COMPS[acc.type];
  const stride = bv.byteStride || (comp.size * nComp);
  const baseOffset = (bv.byteOffset || 0) + (acc.byteOffset || 0);
  const count = acc.count;
  const out = new comp.arr(count * nComp);

  if (stride === comp.size * nComp) {
    const slice = bin.subarray(baseOffset, baseOffset + count * nComp * comp.size);
    const copied = Buffer.from(slice);
    const typed = new comp.arr(copied.buffer, copied.byteOffset, count * nComp);
    out.set(typed);
  } else {
    for (let i = 0; i < count; i++) {
      const off = baseOffset + i * stride;
      for (let c = 0; c < nComp; c++) {
        const cOff = off + c * comp.size;
        if (acc.componentType === 5126) out[i * nComp + c] = bin.readFloatLE(cOff);
        else if (acc.componentType === 5125) out[i * nComp + c] = bin.readUInt32LE(cOff);
        else if (acc.componentType === 5123) out[i * nComp + c] = bin.readUInt16LE(cOff);
        else if (acc.componentType === 5121) out[i * nComp + c] = bin.readUInt8(cOff);
        else if (acc.componentType === 5122) out[i * nComp + c] = bin.readInt16LE(cOff);
        else if (acc.componentType === 5120) out[i * nComp + c] = bin.readInt8(cOff);
      }
    }
  }
  return { acc, nComp, data: out };
}

function toFloat32Normalized(acc, nComp, typedArr) {
  if (acc.componentType === 5126) return typedArr instanceof Float32Array ? typedArr : new Float32Array(typedArr);
  const out = new Float32Array(typedArr.length);
  if (acc.normalized) {
    const denom =
      acc.componentType === 5121 ? 255.0 :
      acc.componentType === 5123 ? 65535.0 :
      acc.componentType === 5120 ? 127.0 :
      acc.componentType === 5122 ? 32767.0 : 1.0;
    for (let i = 0; i < typedArr.length; i++) {
      out[i] = typedArr[i] / denom;
    }
  } else {
    for (let i = 0; i < typedArr.length; i++) out[i] = typedArr[i];
  }
  return out;
}

function classifyImageRoles(gltf) {
  // Map imageIndex -> Set of roles ('baseColor', 'emissive', 'normal', 'metallicRoughness', 'occlusion')
  const roles = new Map();
  const textures = gltf.textures || [];
  const addRole = (texInfo, role) => {
    if (!texInfo || texInfo.index === undefined) return;
    const t = textures[texInfo.index];
    if (!t || t.source === undefined) return;
    if (!roles.has(t.source)) roles.set(t.source, new Set());
    roles.get(t.source).add(role);
  };
  for (const m of gltf.materials || []) {
    const pbr = m.pbrMetallicRoughness || {};
    addRole(pbr.baseColorTexture, 'baseColor');
    addRole(pbr.metallicRoughnessTexture, 'metallicRoughness');
    addRole(m.normalTexture, 'normal');
    addRole(m.occlusionTexture, 'occlusion');
    addRole(m.emissiveTexture, 'emissive');
  }
  return roles;
}

async function optimizeImage(buf, mimeType, roleSet, maxDim) {
  const isDataMap = roleSet.has('normal') || roleSet.has('metallicRoughness') || roleSet.has('occlusion');
  const img = sharp(buf, { failOnError: false });
  const meta = await img.metadata();
  const w = meta.width || 0;
  const h = meta.height || 0;
  const needResize = Math.max(w, h) > maxDim && maxDim > 0;

  let pipeline = sharp(buf, { failOnError: false });
  if (needResize) {
    pipeline = pipeline.resize({ width: maxDim, height: maxDim, fit: 'inside', withoutEnlargement: true });
  }

  let hasRealAlpha = false;
  if (meta.hasAlpha && !isDataMap) {
    try {
      const stats = await sharp(buf).stats();
      if (stats.channels && stats.channels.length >= 4 && stats.channels[3].min < 254) {
        hasRealAlpha = true;
      }
    } catch {
      hasRealAlpha = true;
    }
  }

  if (isDataMap || hasRealAlpha) {
    const outBuf = await pipeline.png({ compressionLevel: 9, adaptiveFiltering: true }).toBuffer();
    if (outBuf.length < buf.length || needResize) {
      return { buf: outBuf, mimeType: 'image/png' };
    }
    return { buf, mimeType: mimeType || 'image/png' };
  }

  // Color map (baseColor / emissive) without real alpha -> high quality JPEG 4:4:4
  const jpgBuf = await pipeline
    .removeAlpha()
    .jpeg({ quality: 88, chromaSubsampling: '4:4:4', mozjpeg: true })
    .toBuffer();

  if (jpgBuf.length < buf.length || needResize) {
    return { buf: jpgBuf, mimeType: 'image/jpeg' };
  }
  return { buf, mimeType: mimeType || 'image/jpeg' };
}

function encodePrimitiveDraco(encoderModule, gltf, bin, pr, defaultPosBits = 17) {
  const attrs = pr.attributes || {};
  if (attrs.POSITION === undefined) return null;

  const posData = readAccessorArray(gltf, bin, attrs.POSITION);
  const numVertices = posData.acc.count;
  if (numVertices < 90) return null;

  let idxArr;
  if (pr.indices !== undefined) {
    const idData = readAccessorArray(gltf, bin, pr.indices);
    idxArr = idData.data instanceof Uint32Array ? idData.data : new Uint32Array(idData.data);
  } else {
    idxArr = new Uint32Array(numVertices);
    for (let i = 0; i < numVertices; i++) idxArr[i] = i;
  }
  const numFaces = Math.floor(idxArr.length / 3);
  if (numFaces < 30) return null;

  // Compute span for quantization precision <= 0.4cm
  let posSpan = 200.0;
  if (posData.acc.min && posData.acc.max) {
    const dx = posData.acc.max[0] - posData.acc.min[0];
    const dy = posData.acc.max[1] - posData.acc.min[1];
    const dz = posData.acc.max[2] - posData.acc.min[2];
    posSpan = Math.max(dx, dy, dz, 1.0);
  }
  const posBits = Math.max(14, Math.min(20, Math.ceil(Math.log2(posSpan / 0.003))));

  const meshBuilder = new encoderModule.MeshBuilder();
  const dracoMesh = new encoderModule.Mesh();

  meshBuilder.AddFacesToMesh(dracoMesh, numFaces, idxArr);

  const attrMap = {};
  const attrTypeEnum = {
    POSITION: encoderModule.POSITION,
    NORMAL: encoderModule.NORMAL,
    TEXCOORD_0: encoderModule.TEX_COORD,
    COLOR_0: encoderModule.COLOR,
  };

  for (const [attrName, accIdx] of Object.entries(attrs)) {
    const dType = attrTypeEnum[attrName];
    if (dType === undefined) {
      // Unsupported custom attribute -> skip Draco on this primitive to stay 100% lossless
      encoderModule.destroy(dracoMesh);
      encoderModule.destroy(meshBuilder);
      return null;
    }
    const aInfo = readAccessorArray(gltf, bin, accIdx);
    const fData = toFloat32Normalized(aInfo.acc, aInfo.nComp, aInfo.data);
    const attId = meshBuilder.AddFloatAttributeToMesh(dracoMesh, dType, numVertices, aInfo.nComp, fData);
    if (attId < 0) {
      encoderModule.destroy(dracoMesh);
      encoderModule.destroy(meshBuilder);
      return null;
    }
    attrMap[attrName] = attId;
  }

  const encoder = new encoderModule.Encoder();
  encoder.SetSpeedOptions(3, 3);
  encoder.SetAttributeQuantization(encoderModule.POSITION, Math.max(posBits, defaultPosBits));
  if (attrMap.NORMAL !== undefined) encoder.SetAttributeQuantization(encoderModule.NORMAL, 10);
  if (attrMap.TEXCOORD_0 !== undefined) encoder.SetAttributeQuantization(encoderModule.TEXCOORD_0, 12);
  if (attrMap.COLOR_0 !== undefined) encoder.SetAttributeQuantization(encoderModule.COLOR, 8);
  encoder.SetEncodingMethod(encoderModule.MESH_EDGEBREAKER_ENCODING);

  const encodedData = new encoderModule.DracoInt8Array();
  const encodedSize = encoder.EncodeMeshToDracoBuffer(dracoMesh, encodedData);
  if (encodedSize <= 0) {
    encoderModule.destroy(encodedData);
    encoderModule.destroy(encoder);
    encoderModule.destroy(dracoMesh);
    encoderModule.destroy(meshBuilder);
    return null;
  }

  const outBuf = Buffer.allocUnsafe(encodedSize);
  for (let i = 0; i < encodedSize; i++) {
    outBuf[i] = encodedData.GetValue(i) & 0xff;
  }

  encoderModule.destroy(encodedData);
  encoderModule.destroy(encoder);
  encoderModule.destroy(dracoMesh);
  encoderModule.destroy(meshBuilder);

  return {
    buffer: outBuf,
    attrMap,
    decodedPointCount: numVertices,
    decodedIndexCount: numFaces * 3,
  };
}

async function processOneFile(encoderModule, job) {
  const { filePath, kind } = job;
  const maxDim = kind === 'landmark' ? 2048 : 1024;
  const defaultPosBits = kind === 'tile' ? 18 : kind === 'microblock' ? 17 : kind === 'traffic' ? 16 : 15;

  const { gltf, bin, origSize } = parseGlb(filePath);
  if ((gltf.extensionsUsed || []).includes('KHR_draco_mesh_compression') && !job.force) {
    return { filePath, skipped: true, reason: 'already_draco', origSize, newSize: origSize };
  }

  // Track which bufferViews are kept raw (e.g. TERRAIN meshes, non-compressed primitives, skins, animations)
  const rawKeptBufferViews = new Set();
  const dracoResults = new Map(); // primitive object -> draco encoded object

  const imageRoles = classifyImageRoles(gltf);
  const oldImgBufferViews = new Set();
  for (const im of gltf.images || []) {
    if (im.bufferView !== undefined) oldImgBufferViews.add(im.bufferView);
  }

  const meshes = gltf.meshes || [];
  let dracoCount = 0;
  for (const m of meshes) {
    const mName = String(m.name || '').toUpperCase();
    const isTerrain = mName.includes('TERRAIN');
    for (const pr of m.primitives || []) {
      const mode = pr.mode === undefined ? 4 : pr.mode;
      const hasMorphs = Array.isArray(pr.targets) && pr.targets.length > 0;
      const alreadyDraco = pr.extensions && pr.extensions.KHR_draco_mesh_compression;
      let encoded = null;

      if (!isTerrain && !hasMorphs && mode === 4 && !alreadyDraco) {
        encoded = encodePrimitiveDraco(encoderModule, gltf, bin, pr, defaultPosBits);
      }

      if (encoded) {
        dracoResults.set(pr, encoded);
        dracoCount++;
      } else {
        // Keep raw accessors' bufferViews
        if (alreadyDraco && pr.extensions.KHR_draco_mesh_compression.bufferView !== undefined) {
          rawKeptBufferViews.add(pr.extensions.KHR_draco_mesh_compression.bufferView);
        }
        if (pr.indices !== undefined) {
          const bvIdx = gltf.accessors[pr.indices]?.bufferView;
          if (bvIdx !== undefined) rawKeptBufferViews.add(bvIdx);
        }
        for (const accIdx of Object.values(pr.attributes || {})) {
          const bvIdx = gltf.accessors[accIdx]?.bufferView;
          if (bvIdx !== undefined) rawKeptBufferViews.add(bvIdx);
        }
        for (const tgt of pr.targets || []) {
          for (const accIdx of Object.values(tgt)) {
            const bvIdx = gltf.accessors[accIdx]?.bufferView;
            if (bvIdx !== undefined) rawKeptBufferViews.add(bvIdx);
          }
        }
      }
    }
  }

  // Keep skins, animations, or any unknown bufferViews that aren't images or mesh geometry
  for (const sk of gltf.skins || []) {
    if (sk.inverseBindMatrices !== undefined) {
      const bvIdx = gltf.accessors[sk.inverseBindMatrices]?.bufferView;
      if (bvIdx !== undefined) rawKeptBufferViews.add(bvIdx);
    }
  }
  for (const anim of gltf.animations || []) {
    for (const samp of anim.samplers || []) {
      for (const k of ['input', 'output']) {
        if (samp[k] !== undefined) {
          const bvIdx = gltf.accessors[samp[k]]?.bufferView;
          if (bvIdx !== undefined) rawKeptBufferViews.add(bvIdx);
        }
      }
    }
  }

  // Rebuild new bufferViews + BIN chunks cleanly
  const newBufferViews = [];
  const newBinChunks = [];
  let curOffset = 0;

  const appendChunk = (buf, target) => {
    const padded = pad4Buffer(buf, 0x00);
    const bvIdx = newBufferViews.length;
    const bvDef = {
      buffer: 0,
      byteOffset: curOffset,
      byteLength: buf.length,
    };
    if (target !== undefined) bvDef.target = target;
    newBufferViews.push(bvDef);
    newBinChunks.push(padded);
    curOffset += padded.length;
    return bvIdx;
  };

  // 1) Remap rawKeptBufferViews
  const oldToNewBv = new Map();
  const oldBvs = gltf.bufferViews || [];
  for (const oldIdx of Array.from(rawKeptBufferViews).sort((a, b) => a - b)) {
    const ob = oldBvs[oldIdx];
    if (!ob) continue;
    const start = ob.byteOffset || 0;
    const slice = bin.subarray(start, start + ob.byteLength);
    const newIdx = appendChunk(Buffer.from(slice), ob.target);
    if (ob.byteStride) newBufferViews[newIdx].byteStride = ob.byteStride;
    oldToNewBv.set(oldIdx, newIdx);
  }

  // Remap accessors that are still raw vs Draco-compressed
  const dracoAccessorReset = new Set();
  for (const m of meshes) {
    for (const pr of m.primitives || []) {
      const enc = dracoResults.get(pr);
      if (enc) {
        if (pr.indices !== undefined) dracoAccessorReset.add(pr.indices);
        for (const accIdx of Object.values(pr.attributes || {})) {
          dracoAccessorReset.add(accIdx);
        }
      }
    }
  }

  for (let i = 0; i < (gltf.accessors || []).length; i++) {
    const acc = gltf.accessors[i];
    if (dracoAccessorReset.has(i)) {
      // Wait: if another raw primitive shares the exact same accessor (rare), keep bufferView.
      // Check if its old bufferView is in rawKeptBufferViews AND referenced by raw primitive?
      // To be completely safe, only strip bufferView if its old bufferView is NOT in oldToNewBv.
      if (acc.bufferView !== undefined && oldToNewBv.has(acc.bufferView)) {
        acc.bufferView = oldToNewBv.get(acc.bufferView);
      } else {
        delete acc.bufferView;
        delete acc.byteOffset;
      }
    } else if (acc.bufferView !== undefined && oldToNewBv.has(acc.bufferView)) {
      acc.bufferView = oldToNewBv.get(acc.bufferView);
    }
  }

  // Ensure Draco-encoded attribute accessors match float32 decoded output
  for (const m of meshes) {
    for (const pr of m.primitives || []) {
      const enc = dracoResults.get(pr);
      if (!enc) continue;
      for (const [attrName, accIdx] of Object.entries(pr.attributes || {})) {
        if (enc.attrMap[attrName] !== undefined) {
          const acc = gltf.accessors[accIdx];
          if (acc.componentType !== 5126) {
            // We encoded normalized values as Float32 into Draco; mark componentType=5126 so Three.js DRACOLoader decodes Float32Array
            if (acc.normalized && Array.isArray(acc.min) && Array.isArray(acc.max)) {
              const denom =
                acc.componentType === 5121 ? 255.0 :
                acc.componentType === 5123 ? 65535.0 :
                acc.componentType === 5120 ? 127.0 :
                acc.componentType === 5122 ? 32767.0 : 1.0;
              acc.min = acc.min.map((v) => v / denom);
              acc.max = acc.max.map((v) => v / denom);
            }
            acc.componentType = 5126;
            delete acc.normalized;
          }
        }
      }
      const bvIdx = appendChunk(enc.buffer);
      pr.extensions = pr.extensions || {};
      pr.extensions.KHR_draco_mesh_compression = {
        bufferView: bvIdx,
        attributes: enc.attrMap,
      };
    }
  }

  // 2) Optimize & Deduplicate Images
  const imgHashToBv = new Map();
  let origImgBytes = 0;
  let newImgBytes = 0;
  for (let i = 0; i < (gltf.images || []).length; i++) {
    const im = gltf.images[i];
    if (im.bufferView === undefined) continue;
    const ob = oldBvs[im.bufferView];
    if (!ob) continue;
    const start = ob.byteOffset || 0;
    const origBuf = Buffer.from(bin.subarray(start, start + ob.byteLength));
    origImgBytes += origBuf.length;

    const roleSet = imageRoles.get(i) || new Set();
    const opt = await optimizeImage(origBuf, im.mimeType, roleSet, maxDim);
    const hash = crypto.createHash('sha256').update(opt.buf).digest('hex');

    let newBvIdx = imgHashToBv.get(hash);
    if (newBvIdx === undefined) {
      newBvIdx = appendChunk(opt.buf);
      imgHashToBv.set(hash, newBvIdx);
      newImgBytes += opt.buf.length;
    }
    im.bufferView = newBvIdx;
    im.mimeType = opt.mimeType;
  }

  gltf.bufferViews = newBufferViews;

  if (dracoCount > 0) {
    const used = new Set(gltf.extensionsUsed || []);
    used.add('KHR_draco_mesh_compression');
    gltf.extensionsUsed = Array.from(used);
    const req = new Set(gltf.extensionsRequired || []);
    req.add('KHR_draco_mesh_compression');
    gltf.extensionsRequired = Array.from(req);
  }

  const newSize = writeGlb(filePath, gltf, newBinChunks);
  return {
    filePath,
    skipped: false,
    dracoPrimitives: dracoCount,
    origSize,
    newSize,
    origImgBytes,
    newImgBytes,
  };
}

async function main() {
  const manifestPath = process.argv[2];
  if (!manifestPath) {
    console.error('Usage: node draco_compress_worker.mjs <jobs_manifest.json>');
    process.exit(2);
  }
  const jobs = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const encoderModule = await draco3d.createEncoderModule({});
  const results = [];
  for (const job of jobs) {
    try {
      const r = await processOneFile(encoderModule, job);
      results.push({ ok: true, ...r });
    } catch (err) {
      results.push({ ok: false, filePath: job.filePath, error: String(err?.stack || err) });
    }
  }
  console.log(JSON.stringify(results));
}

main();
