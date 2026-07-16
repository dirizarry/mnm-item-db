/**
 * frida_navmesh.js  -- Extract the live A* (AstarPathfindingProject) navmesh from
 * Monsters & Memories (mnm.exe / GameAssembly.dll) and stream tiles to Python.
 *
 * WHY / WHAT WAS RECOVERED (Ghidra: reverse_engineering/MnM_ReverseEngineering):
 *   AstarPath.get_active        RVA 0x19D440  -> **(staticfields + 0xB8)  (was NULL live)
 *   AstarData.get_graphs        RVA 0x12D8D0  -> *( *(data+0x28) + 0x48 )  (NavGraph[])
 *   AstarPath.GetNearest        RVA 0x129E60  (CheckNavmeshValid passes the AstarPath here)
 *   Client.CheckNavmeshValid    RVA 0x5736C0  -> reads *( *(SF_NAV+0xB8) + 0x18 ) == AstarPath
 *
 *   NavmeshBase / RecastGraph struct (from GetTile 0x1E85B0, GetVertex* 0x1E8BE0/0x1E8B80):
 *     graph + 0x60  : tileXCount      (i32)              index = z*tileXCount + x
 *     graph + 0x68  : tiles           (NavmeshTile[])    il2cpp array (len@+0x18, elems@+0x20, 8B ptrs)
 *     graph + 0xB8  : cellSize        (f32)
 *     graph + 0xD4  : tileSizeX       (i32)              TileWorldSizeX = tileSizeX*cellSize
 *
 *   NavmeshTile struct (from tile-level GetVertex 0x2518F0 / GetVertexInGraphSpace 0x251880):
 *     tile  + 0x10  : vertsInGraphSpace (Int3[])   <- graph-space verts (index masked &0xFFF)
 *     tile  + 0x20  : verts             (Int3[])   <- WORLD-space verts (Int3 = mm; /1000 = world units)
 *     (tris int[] not needed -- we triangulate from the per-node v0/v1/v2 indices, see below)
 *
 *   TriangleMeshNode (from GetVertexIndex 0x2087C0 / CreateNodes 0x1E5E00):
 *     node  + 0x17  : tile index byte (which tile in graph.tiles)
 *     node  + 0x30  : v0 encoded index   (encoded = (tileIndex<<12) | localVertIndex)
 *     node  + 0x34  : v1 encoded index
 *     node  + 0x38  : v2 encoded index
 *   GetVertex(graph, encoded): tile = graph.tiles[(encoded>>12)&0x7FFFF];
 *                              vert = tile.verts[encoded & 0xFFF]   (Int3 @ tile+0x20 array)
 *
 *   Int3 element layout: 12 bytes -> x(i32) y(i32) z(i32), all millimetres. World = /1000.
 *
 * We export per tile: world verts (Int3[]) + per-tile triangle index list reconstructed from
 * the tile's nodes (node.v* low-12-bits, which index this tile's verts array). This avoids
 * depending on the (uncertain) tile.tris field offset and matches exactly what A* renders.
 */
"use strict";

const MODULE = "GameAssembly.dll";
const RVA = {
  get_active:        0x19D440,
  CheckNavmeshValid: 0x5736C0,
  // Client static-fields global whose +0xB8 -> obj, +0x18 -> AstarPath (from CheckNavmeshValid)
};
const SF_NAV_RVA = 0x562DA40; // &DAT_18562DA40 : value is Client nav static-fields ptr

function mbase(){ const m = Process.findModuleByName(MODULE); return m ? m.base : null; }
function log(level, msg){ send({ type:"log", level:level, message:msg }); }
function rp(p){ try{ return p.readPointer(); }catch(e){ return null; } }
function u32(p){ try{ return p.readU32(); }catch(e){ return null; } }
function i32(p){ try{ return p.readS32(); }catch(e){ return null; } }
function f32(p){ try{ return p.readFloat(); }catch(e){ return null; } }
function inHeap(p){ return p && !p.isNull() && p.compare(ptr("0x10000000000"))>0 && p.compare(ptr("0x7ff000000000"))<0; }

const PSZ = Process.pointerSize;
function arrLen(p){ return inHeap(p) ? u32(p.add(0x18)) : null; }
function arrElemPtr(p, i){ return p.add(0x20 + i*PSZ); }     // ptr element
function int3At(arr, i){ const b = arr.add(0x20 + i*12); return [i32(b), i32(b.add(4)), i32(b.add(8))]; }

let BASE = null;

// ---- locate the live AstarPath ----------------------------------------------
function findAstar(){
  BASE = mbase();
  if (!BASE) return { astar:null, source:"no-module" };

  // 1) canonical AstarPath.active
  try {
    const get_active = new NativeFunction(BASE.add(RVA.get_active), 'pointer', []);
    const a = get_active();
    if (inHeap(a)) return { astar:a, source:"AstarPath.active" };
  } catch(e){}

  // 2) M&M-cached AstarPath via Client static fields (used by CheckNavmeshValid)
  try {
    const sf = rp(BASE.add(SF_NAV_RVA));
    if (inHeap(sf)) {
      const obj = rp(sf.add(0xB8));
      if (inHeap(obj)) {
        const a = rp(obj.add(0x18));
        if (inHeap(a)) return { astar:a, source:"Client.staticfields+0xB8->+0x18" };
      }
    }
  } catch(e){}

  return { astar:null, source:"not-found" };
}

// ---- find the NavGraph[] reachable from the AstarPath ------------------------
// graphs = AstarData.graphs.  AstarData is a field on AstarPath; get_graphs does
//   *( *(AstarData+0x28) + 0x48 ).  We scan AstarPath fields for the object that
//   yields an array whose elements are *real* graphs (tiles@+0x68 with world verts).
function looksLikeGraph(g){
  if (!inHeap(g)) return null;
  const tiles = rp(g.add(0x68));
  if (!inHeap(tiles)) return null;
  const tn = arrLen(tiles);
  if (tn==null || tn<=0 || tn>200000) return null;
  for (let i=0;i<tn && i<8;i++){
    const t = rp(arrElemPtr(tiles, i));
    if (!inHeap(t)) continue;
    const v = rp(t.add(0x20));
    if (!inHeap(v)) continue;
    const vn = arrLen(v);
    if (vn==null || vn<3 || vn>300000) continue;
    const a = int3At(v,0), b = int3At(v,1);
    if (a[0]==null || b[0]==null) continue;
    const varied = (a[0]!=b[0]||a[1]!=b[1]||a[2]!=b[2]);
    if (varied) return { tiles:tiles, nTiles:tn };
  }
  return null;
}

function findGraphs(astar){
  const found = [];     // {graph, tiles, nTiles}
  const seen = new Set();
  function tryArray(arr, via){
    const n = arrLen(arr);
    if (n==null || n<=0 || n>64) return;
    for (let i=0;i<n;i++){
      const g = rp(arrElemPtr(arr,i));
      if (!g || g.isNull() || seen.has(g.toString())) continue;
      const lg = looksLikeGraph(g);
      if (lg){ seen.add(g.toString()); found.push({ graph:g, via:via+"["+i+"]", ...lg }); }
    }
  }
  for (let off=0x10; off<=0x260; off+=8){
    const fp = rp(astar.add(off));
    if (!inHeap(fp)) continue;
    // direct: field is the NavGraph[]
    tryArray(fp, "astar+0x"+off.toString(16));
    // AstarData layout: *(field+0x28)+0x48
    const c = rp(fp.add(0x28));
    if (inHeap(c)){ const arr = rp(c.add(0x48)); if (inHeap(arr)) tryArray(arr, "astar+0x"+off.toString(16)+"->+0x28->+0x48"); }
    // field itself might be a single graph
    const lg = looksLikeGraph(fp);
    if (lg && !seen.has(fp.toString())){ seen.add(fp.toString()); found.push({ graph:fp, via:"astar+0x"+off.toString(16), ...lg }); }
  }
  return found;
}

// ---- read one tile: world verts + triangles from its nodes ------------------
function readTile(graph, tilePtr, tileIndex){
  const verts = rp(tilePtr.add(0x20));            // Int3[] world
  const vn = arrLen(verts);
  if (vn==null || vn<=0) return { verts:[], tris:[] };
  const V = [];
  for (let i=0;i<vn;i++){ const t = int3At(verts,i); V.push(t); }
  // triangles: from this tile's nodes (node.v0/v1/v2 low 12 bits index into V).
  // tile.nodes is a TriangleMeshNode[] -- search a couple of likely offsets.
  let nodes=null;
  for (const off of [0x28,0x18,0x30,0x38,0x40]){
    const cand = rp(tilePtr.add(off));
    if (!inHeap(cand)) continue;
    const nn = arrLen(cand);
    if (nn==null || nn<=0 || nn>500000) continue;
    // verify element is a node with v0 indices encoding this tile
    const n0 = rp(arrElemPtr(cand,0));
    if (!inHeap(n0)) continue;
    const v0 = i32(n0.add(0x30));
    if (v0==null) continue;
    const ti = (v0 >>> 12) & 0x7FFFF;
    if (ti===tileIndex){ nodes=cand; break; }
  }
  const T = [];
  if (nodes){
    const nn = arrLen(nodes);
    for (let i=0;i<nn;i++){
      const nd = rp(arrElemPtr(nodes,i));
      if (!inHeap(nd)) continue;
      const a = i32(nd.add(0x30)), b = i32(nd.add(0x34)), c = i32(nd.add(0x38));
      if (a==null) continue;
      const ia = a & 0xFFF, ib = b & 0xFFF, ic = c & 0xFFF;
      if (ia<vn && ib<vn && ic<vn) T.push([ia,ib,ic]);
    }
  }
  return { verts:V, tris:T };
}

rpc.exports = {
  // diagnostics: what is reachable
  diagnose: function(){
    const r = findAstar();
    const out = { module: BASE?BASE.toString():null, astar: r.astar?r.astar.toString():null, source:r.source };
    // CheckNavmeshValid live
    try { const f = new NativeFunction(BASE.add(RVA.CheckNavmeshValid),'uint8',[]); out.checkNavmeshValid = f(); } catch(e){ out.checkNavmeshValid = "err:"+e; }
    if (r.astar){
      const g = findGraphs(r.astar);
      out.graphs = g.map(x=>({ graph:x.graph.toString(), via:x.via, nTiles:x.nTiles }));
    } else out.graphs = [];
    return out;
  },

  // full extraction: returns metadata; tiles streamed via send() to keep payloads small
  extract: function(){
    const r = findAstar();
    if (!r.astar) return { ok:false, reason:"AstarPath not found", source:r.source };
    const graphs = findGraphs(r.astar);
    if (graphs.length===0) return { ok:false, reason:"no populated NavGraph (navmesh not loaded)", source:r.source, astar:r.astar.toString() };

    let totalV=0, totalT=0, tilesEmitted=0;
    graphs.forEach((gi, gIdx)=>{
      const tiles = gi.tiles, tn = gi.nTiles;
      for (let ti=0; ti<tn; ti++){
        const tp = rp(arrElemPtr(tiles, ti));
        if (!inHeap(tp)) continue;
        const data = readTile(gi.graph, tp, ti);
        if (data.verts.length===0) continue;
        totalV += data.verts.length; totalT += data.tris.length; tilesEmitted++;
        send({ type:"tile", graph:gIdx, tile:ti, verts:data.verts, tris:data.tris });
      }
    });
    return { ok:true, source:r.source, astar:r.astar.toString(),
             graphs:graphs.length, tiles:tilesEmitted, vertices:totalV, triangles:totalT };
  }
};
