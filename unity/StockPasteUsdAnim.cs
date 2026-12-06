// Stock Paste USD: アニメーション（UsdSkel の SkelAnimation・ブレンドシェイプのウェイト・トランスフォームのアニメーション）を
// Unity の AnimationClip にする。Unity の USD 読み込み（新旧どちらも）はアニメーションを読まないため。
//
// 方法: USD 側で各フレームのワールド行列を計算し、Unity に読み込まれたオブジェクトのワールド行列との「差」を
// ペーストした時点の姿勢で一度だけ求めて、各フレームに掛ける。読み込み側の座標系の流儀（Z 反転・180° 回転・
// ボーンの向き）に左右されず、元の動きと同じになる。
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

namespace StockPasteUsd
{
    public static class AnimBuilder
    {
#if SPU_HAS_USD || SPU_HAS_FORMATS
        // ---------------- 4x4 行列（USD の行ベクトル形式、double） ----------------
        sealed class M4
        {
            public readonly double[] m = new double[16];
            public static M4 Identity() { var r = new M4(); r.m[0] = r.m[5] = r.m[10] = r.m[15] = 1; return r; }
            public static M4 operator *(M4 a, M4 b)
            {
                var r = new M4();
                for (int i = 0; i < 4; i++)
                    for (int j = 0; j < 4; j++)
                    {
                        double s = 0;
                        for (int k = 0; k < 4; k++) s += a.m[i * 4 + k] * b.m[k * 4 + j];
                        r.m[i * 4 + j] = s;
                    }
                return r;
            }
            // 移動・回転（クォータニオン）・スケールから（USD の順序: S * R * T、行ベクトル）
            public static M4 TRS(double tx, double ty, double tz, double qw, double qx, double qy, double qz, double sx, double sy, double sz)
            {
                double n = Math.Sqrt(qw * qw + qx * qx + qy * qy + qz * qz); if (n < 1e-12) { qw = 1; n = 1; }
                qw /= n; qx /= n; qy /= n; qz /= n;
                var r = new M4();
                // 行ベクトル用の回転行列（列ベクトル用の転置）
                double xx = qx * qx, yy = qy * qy, zz = qz * qz, xy = qx * qy, xz = qx * qz, yz = qy * qz, wx = qw * qx, wy = qw * qy, wz = qw * qz;
                double[] R = {
                    1 - 2 * (yy + zz), 2 * (xy + wz), 2 * (xz - wy),
                    2 * (xy - wz), 1 - 2 * (xx + zz), 2 * (yz + wx),
                    2 * (xz + wy), 2 * (yz - wx), 1 - 2 * (xx + yy) };
                double[] S = { sx, sy, sz };
                for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) r.m[i * 4 + j] = S[i] * R[i * 3 + j];
                r.m[12] = tx; r.m[13] = ty; r.m[14] = tz; r.m[15] = 1;
                return r;
            }
            public static M4 From(pxr.GfMatrix4d g) { var r = new M4(); g.CopyToArray(r.m); return r; }
        }

        // USD（右手系・行ベクトル・ステージ単位）のワールド行列 → Unity（左手系・列ベクトル・メートル）。FBX と同じ X 反転
        static Matrix4x4 ToUnity(M4 a, double mpu)
        {
            var u = new Matrix4x4();
            for (int i = 0; i < 4; i++)
                for (int j = 0; j < 4; j++)
                {
                    double v = a.m[j * 4 + i];                     // 転置
                    if ((i == 0) != (j == 0)) v = -v;              // X 反転 S·M·S
                    if (j == 3 && i < 3) v *= mpu;                 // 移動をメートルに
                    u[i, j] = (float)v;
                }
            return u;
        }

        static void Decompose(Matrix4x4 m, out Vector3 p, out Quaternion q, out Vector3 s)
        {
            p = m.GetColumn(3);
            Vector3 c0 = m.GetColumn(0), c1 = m.GetColumn(1), c2 = m.GetColumn(2);
            s = new Vector3(c0.magnitude, c1.magnitude, c2.magnitude);
            if (Vector3.Dot(Vector3.Cross(c0, c1), c2) < 0) s.x = -s.x;
            q = s.y > 1e-9f && s.z > 1e-9f ? Quaternion.LookRotation(c2 / s.z, c1 / s.y) : Quaternion.identity;
        }

        static T Val<T>(pxr.UsdAttribute a, double t) where T : class
        {
            if (a == null || !a.IsValid() || !a.HasAuthoredValue()) return null;
            var v = a.Get(new pxr.UsdTimeCode(t));
            return v == null || v.IsEmpty() ? null : (T)typeof(pxr.VtValue).GetMethods().First(x => x.Name == "op_Implicit" && x.ReturnType == typeof(T) && x.GetParameters()[0].ParameterType == typeof(pxr.VtValue)).Invoke(null, new object[] { v });
        }

        static List<double> Times(pxr.UsdAttribute a)
        {
            var r = new List<double>();
            if (a == null || !a.IsValid()) return r;
            var ts = a.GetTimeSamples();
            for (int i = 0; i < ts.Count; i++) r.Add(ts[i]);
            return r;
        }

        class SkelData
        {
            public pxr.UsdPrim skel; public string[] joints; public int[] parent;
            public M4[] restLocal;
            public pxr.UsdPrim anim; public int[] animToJoint;
            public pxr.UsdAttribute tr, ro, sc, bsw; public string[] bsNames;
        }

        /// <summary>ペーストした go にアニメーションを付ける。付けたら作ったクリップ、なければ null</summary>
        public static AnimationClip Apply(GameObject go, string usdPath, string outDir, string clipName)
        {
            Core.InitAnyUsd();                  // 動きだけ貼るときは、まだ USD が初期化されていないことがある
            var stage = pxr.UsdStage.Open(usdPath, pxr.UsdStage.InitialLoadSet.LoadAll);
            if (stage == null) return null;
            double start = stage.GetStartTimeCode(), end = stage.GetEndTimeCode();
            double tcps = stage.GetTimeCodesPerSecond(); if (tcps <= 0) tcps = 24;
            double mpu = 0.01;
            try
            {
                var mv = new pxr.VtValue();
                if (stage.GetMetadata(new pxr.TfToken("metersPerUnit"), mv) && !mv.IsEmpty()) mpu = (double)mv;
            }
            catch { }
            if (!(end > start)) return null;

            // ---- USD 側: スケルトンとアニメーション、アニメーションするトランスフォーム ----
            var skels = new List<SkelData>();
            var meshPrims = new List<pxr.UsdPrim>();
            var animXf = new List<pxr.UsdPrim>();
            var times = new SortedSet<double>();
            foreach (pxr.UsdPrim p in stage.Traverse())
            {
                string tn = (string)p.GetTypeName();
                if (tn == "Mesh") meshPrims.Add(p);
                if (tn == "Skeleton")
                {
                    var sd = new SkelData { skel = p };
                    var ja = Val<pxr.VtTokenArray>(p.GetAttribute(new pxr.TfToken("joints")), pxr.UsdTimeCode.Default().GetValue());
                    if (ja == null) continue;
                    sd.joints = new string[ja.size()]; for (int i = 0; i < sd.joints.Length; i++) sd.joints[i] = UsdNames.Decode((string)ja[i]);
                    var idx = new Dictionary<string, int>(); for (int i = 0; i < sd.joints.Length; i++) idx[sd.joints[i]] = i;
                    sd.parent = sd.joints.Select(j => { int k = j.LastIndexOf('/'); return k < 0 ? -1 : (idx.TryGetValue(j.Substring(0, k), out var pi) ? pi : -1); }).ToArray();
                    // レストのローカル行列（restTransforms。無ければ bindTransforms から）
                    var rest = Val<pxr.VtMatrix4dArray>(p.GetAttribute(new pxr.TfToken("restTransforms")), pxr.UsdTimeCode.Default().GetValue());
                    sd.restLocal = new M4[sd.joints.Length];
                    if (rest != null && rest.size() == sd.joints.Length)
                        for (int i = 0; i < sd.joints.Length; i++) sd.restLocal[i] = M4.From(rest[i]);
                    else
                    {
                        var bind = Val<pxr.VtMatrix4dArray>(p.GetAttribute(new pxr.TfToken("bindTransforms")), pxr.UsdTimeCode.Default().GetValue());
                        var bw = new M4[sd.joints.Length];
                        for (int i = 0; i < bw.Length; i++) bw[i] = bind != null && i < bind.size() ? M4.From(bind[i]) : M4.Identity();
                        for (int i = 0; i < bw.Length; i++) sd.restLocal[i] = sd.parent[i] < 0 ? bw[i] : bw[i] * Inv(bw[sd.parent[i]]);
                    }
                    var rel = p.GetRelationship(new pxr.TfToken("skel:animationSource"));
                    if (rel != null && rel.IsValid())
                    {
                        var tg = rel.GetTargets();
                        if (tg.Count > 0)
                        {
                            var ap = stage.GetPrimAtPath(tg[0]);
                            if (ap != null && ap.IsValid())
                            {
                                sd.anim = ap;
                                var aj = Val<pxr.VtTokenArray>(ap.GetAttribute(new pxr.TfToken("joints")), pxr.UsdTimeCode.Default().GetValue());
                                sd.animToJoint = new int[aj != null ? (int)aj.size() : 0];
                                for (int i = 0; i < sd.animToJoint.Length; i++) sd.animToJoint[i] = idx.TryGetValue(UsdNames.Decode((string)aj[i]), out var k) ? k : -1;
                                sd.tr = ap.GetAttribute(new pxr.TfToken("translations"));
                                sd.ro = ap.GetAttribute(new pxr.TfToken("rotations"));
                                sd.sc = ap.GetAttribute(new pxr.TfToken("scales"));
                                sd.bsw = ap.GetAttribute(new pxr.TfToken("blendShapeWeights"));
                                var bn = Val<pxr.VtTokenArray>(ap.GetAttribute(new pxr.TfToken("blendShapes")), pxr.UsdTimeCode.Default().GetValue());
                                sd.bsNames = bn == null ? new string[0] : Enumerable.Range(0, (int)bn.size()).Select(i => UsdNames.Decode((string)bn[i])).ToArray();
                                foreach (var a in new[] { sd.tr, sd.ro, sd.sc, sd.bsw }) foreach (var t in Times(a)) times.Add(t);
                            }
                        }
                    }
                    skels.Add(sd);
                }
                var xo = p.GetAttribute(new pxr.TfToken("xformOpOrder"));
                if (xo != null && xo.IsValid())
                {
                    bool animated = false;
                    foreach (pxr.UsdAttribute a in p.GetAttributes())
                    {
                        string n = (string)a.GetName();
                        if (n.StartsWith("xformOp:") && a.GetNumTimeSamples() > 1) { animated = true; foreach (var t in Times(a)) times.Add(t); }
                    }
                    if (animated) animXf.Add(p);
                }
            }
            if (times.Count < 2) return null;
            var timeList = times.Where(t => t >= start - 1e-6 && t <= end + 1e-6).ToList();
            if (timeList.Count < 2) timeList = times.ToList();

            // ---- Unity 側との対応 ----
            var root = go.transform;
            var rootInvAtPaste = root.worldToLocalMatrix;
            // ルートのオブジェクトに当たるプリム（既定のプリムの子と go の子の名前がそろっていれば既定のプリム）
            var defPrim = stage.GetDefaultPrim();
            pxr.UsdPrim rootPrim = stage.GetPseudoRoot();
            if (defPrim != null && defPrim.IsValid())
            {
                var kids = new HashSet<string>(); foreach (pxr.UsdPrim c in defPrim.GetChildren()) kids.Add(UsdNames.Decode((string)c.GetName()));
                int hit = 0; foreach (Transform c in root) if (kids.Contains(c.name)) hit++;
                if (hit > 0) rootPrim = defPrim;
            }
            Transform FindPrim(pxr.UsdPrim p)
            {
                string rp = rootPrim.GetPath().ToString();
                if (p.GetPath().ToString() == rp) return root;
                var chain = new List<string>();
                for (var q = p; q.IsValid() && q.GetPath().ToString() != rp && !q.IsPseudoRoot(); q = q.GetParent()) chain.Insert(0, UsdNames.Decode((string)q.GetName()));
                var t = root;
                foreach (var n in chain)
                {
                    Transform nx = null;
                    foreach (Transform c in t) if (c.name == n || c.name.Replace(':', '_') == n) { nx = c; break; }
                    if (nx == null) return null;
                    t = nx;
                }
                return t;
            }
            // ボーン: スキンメッシュの bones（ジョイント順）から。名前が一致するものだけ
            var smrs = go.GetComponentsInChildren<SkinnedMeshRenderer>(true);

            // USD の各ノードのワールド行列（ルートのプリム基準）を時刻ごとに計算する関数
            M4 WorldOf(pxr.UsdPrim p, double t) => M4.From(new pxr.UsdGeomXformable(p).ComputeLocalToWorldTransform(new pxr.UsdTimeCode(t)));
            M4 RootInv(double t) => rootPrim.IsPseudoRoot() ? M4.Identity() : Inv(WorldOf(rootPrim, t));

            // 対象: (Unity の Transform, 時刻 → ルート基準の USD 行列)
            var nodes = new List<(Transform tr, Func<double, M4> usd, M4 restUsd)>();
            foreach (var sd in skels)
            {
                if (sd.anim == null) continue;
                // 1) 階層の名前でたどる（いちばん確実）。2) スキンの bones がジョイント順で名前も一致するとき。
                // 3) 最後に、名前の付け替え（Humanoid の左右など）を許して bones の順番で。
                // （bones の順番がジョイント順と違うインポーターがあり、ゆるい名前の比較だと hip1_L と hip1_R を取り違える）
                Transform[] bones = MapByHierarchy(root, sd.joints, sd.parent);
                if (bones == null)
                    foreach (var r in smrs)
                        if (r.bones != null && r.bones.Length == sd.joints.Length && r.bones.Where((b, i) => b != null && b.name == Leaf(sd.joints[i])).Count() > sd.joints.Length * 0.9)
                        { bones = r.bones; break; }
                if (bones == null)
                    foreach (var r in smrs)
                        if (r.bones != null && r.bones.Length == sd.joints.Length && r.bones.Where((b, i) => b != null && (b.name == Leaf(sd.joints[i]) || b.name.StartsWith(Leaf(sd.joints[i])) || Leaf(sd.joints[i]).StartsWith(b.name.Split('_')[0]))).Count() > sd.joints.Length * 0.9)
                        { bones = r.bones; break; }
                if (bones == null) { Debug.LogWarning("[StockPasteUSD] アニメーション: ボーンの対応が取れません（" + sd.skel.GetPath() + "）"); continue; }
                var cacheT = double.NaN; M4[] cacheW = null;
                var sdl = sd;
                M4[] SkelWorld(double t)
                {
                    if (t == cacheT) return cacheW;
                    var loc = sdl.restLocal.ToArray();
                    var tr = Val<pxr.VtVec3fArray>(sdl.tr, t); var ro = Val<pxr.VtQuatfArray>(sdl.ro, t); var sc = Scales(sdl.sc, t);
                    for (int i = 0; i < sdl.animToJoint.Length; i++)
                    {
                        int j = sdl.animToJoint[i]; if (j < 0) continue;
                        double tx = 0, ty = 0, tz = 0, qw = 1, qx = 0, qy = 0, qz = 0, sx = 1, sy = 1, sz = 1;
                        if (tr != null && i < tr.size()) { var v = tr[i]; tx = v[0]; ty = v[1]; tz = v[2]; }
                        if (ro != null && i < ro.size()) { var q = ro[i]; var im = q.GetImaginary(); qw = q.GetReal(); qx = im[0]; qy = im[1]; qz = im[2]; }
                        if (sc != null && i < sc.Length) { sx = sc[i].x; sy = sc[i].y; sz = sc[i].z; }
                        loc[j] = M4.TRS(tx, ty, tz, qw, qx, qy, qz, sx, sy, sz);
                    }
                    var w = new M4[loc.Length];
                    for (int i = 0; i < loc.Length; i++) w[i] = sdl.parent[i] < 0 ? loc[i] : loc[i] * w[sdl.parent[i]];
                    var sw = WorldOf(sdl.skel, t) * RootInv(t);
                    for (int i = 0; i < w.Length; i++) w[i] = w[i] * sw;
                    cacheT = t; cacheW = w; return w;
                }
                // レスト（Unity に読み込まれた姿勢）: restTransforms とスケルトンの既定の位置
                var restW = new M4[sd.joints.Length];
                for (int i = 0; i < restW.Length; i++) restW[i] = sd.parent[i] < 0 ? sd.restLocal[i] : sd.restLocal[i] * restW[sd.parent[i]];
                var skelRest = WorldOf(sd.skel, pxr.UsdTimeCode.Default().GetValue()) * (rootPrim.IsPseudoRoot() ? M4.Identity() : Inv(WorldOf(rootPrim, pxr.UsdTimeCode.Default().GetValue())));
                for (int i = 0; i < bones.Length; i++)
                {
                    if (bones[i] == null) continue;
                    int ii = i;
                    nodes.Add((bones[i], t => SkelWorld(t)[ii], restW[i] * skelRest));
                }
            }
            foreach (var p in animXf)
            {
                var tr = FindPrim(p);
                if (tr == null) { Debug.LogWarning("[StockPasteUSD] アニメーション: オブジェクトが見つかりません " + p.GetPath()); continue; }
                var pp = p;
                if (tr == root)
                    nodes.Add((tr, t => WorldOf(pp, t), WorldOf(pp, pxr.UsdTimeCode.Default().GetValue())));
                else
                    nodes.Add((tr, t => WorldOf(pp, t) * RootInv(t), WorldOf(pp, pxr.UsdTimeCode.Default().GetValue()) * (rootPrim.IsPseudoRoot() ? M4.Identity() : Inv(WorldOf(rootPrim, pxr.UsdTimeCode.Default().GetValue())))));
            }

            // ペーストした時点の Unity 側の行列（ルート基準）と、USD のレストとの差（右から掛けるオフセット）
            var unityRest = new Dictionary<Transform, Matrix4x4>();
            var offset = new Dictionary<Transform, Matrix4x4>();
            var usdOf = new Dictionary<Transform, Func<double, M4>>();
            // 読み込み側の座標系の流儀（Z-up のステージの回転など）: ルート基準の行列 ≈ G · ToUnity(USD) · （ノードごとの軸の違い）。
            // G を右から掛けるオフセットに含めると、レスト以外の姿勢で位置がずれる（Z-up のキャラで手足が飛ぶ）。
            // G は軸の入れ替え・反転（48 通り）から、レストの位置がいちばん合うものを選ぶ（同じなら単位行列 = Y-up のときと同じ）
            var pairs = new List<(Vector3 u, Vector3 s)>();
            foreach (var (tr, f, restUsd) in nodes)
                if (tr != root) pairs.Add(((rootInvAtPaste * tr.localToWorldMatrix).GetColumn(3), ToUnity(restUsd, mpu).GetColumn(3)));
            var G = Matrix4x4.identity;
            if (pairs.Count > 0)
            {
                double Err(Matrix4x4 g) { double e = 0; foreach (var p in pairs) e += (p.u - g.MultiplyVector(p.s)).sqrMagnitude; return e; }
                double best = Err(G), size = pairs.Sum(p => (double)p.u.sqrMagnitude) + 1e-12;
                var perms = new[] { new[] { 0, 1, 2 }, new[] { 0, 2, 1 }, new[] { 1, 0, 2 }, new[] { 1, 2, 0 }, new[] { 2, 0, 1 }, new[] { 2, 1, 0 } };
                foreach (var pm in perms)
                    for (int sgn = 0; sgn < 8; sgn++)
                    {
                        var g = Matrix4x4.zero; g[3, 3] = 1;
                        for (int r = 0; r < 3; r++) g[r, pm[r]] = (sgn >> r & 1) == 0 ? 1 : -1;
                        double e = Err(g);
                        if (e < best && best - e > 1e-6 * size) { best = e; G = g; }
                    }
                if (G != Matrix4x4.identity) Debug.Log("[StockPasteUSD] アニメーション: 読み込み側の軸の変換を補正します " + G.ToString("F0").Replace("\n", " "));
            }
            foreach (var (tr, f, restUsd) in nodes)
            {
                if (usdOf.ContainsKey(tr)) continue;
                var ur = tr == root ? root.localToWorldMatrix : rootInvAtPaste * tr.localToWorldMatrix;
                unityRest[tr] = ur;
                offset[tr] = (tr == root ? ToUnity(restUsd, mpu) : G * ToUnity(restUsd, mpu)).inverse * ur;
                usdOf[tr] = f;
            }
            Matrix4x4 UnityRel(Transform tr, double t) => (tr == root ? ToUnity(usdOf[tr](t), mpu) : G * ToUnity(usdOf[tr](t), mpu)) * offset[tr];
            Matrix4x4 RestRel(Transform x) => rootInvAtPaste * x.localToWorldMatrix;
            // ルート基準の行列（時刻 t）。対応する USD が無いものは、いちばん近い「動く」祖先に付いて動く
            Matrix4x4 RelAt(Transform x, double t)
            {
                if (x == root) return Matrix4x4.identity;
                if (usdOf.ContainsKey(x)) return UnityRel(x, t);
                for (var a = x.parent; a != null && a != root; a = a.parent)
                    if (usdOf.ContainsKey(a)) return UnityRel(a, t) * RestRel(a).inverse * RestRel(x);
                return RestRel(x);
            }
            Matrix4x4 ParentRel(Transform tr, double t)
            {
                var p = tr.parent;
                if (p == null) return Matrix4x4.identity;
                if (tr == root) return p.localToWorldMatrix;
                return RelAt(p, t);
            }

            // ---- カーブを作る ----
            var clip = new AnimationClip { name = clipName, frameRate = (float)tcps };
            int keyed = 0;
            var curves = new Dictionary<(string path, string prop), List<Keyframe>>();
            foreach (var t in timeList)
            {
                float sec = (float)((t - start) / tcps);
                foreach (var tr in usdOf.Keys)
                {
                    var local = tr == root ? UnityRel(tr, t) : ParentRel(tr, t).inverse * UnityRel(tr, t);                    Decompose(local, out var pos, out var rot, out var scl);
                    string path = AnimationUtility.CalculateTransformPath(tr, root);
                    void K(string prop, float v) { if (!curves.TryGetValue((path, prop), out var l)) curves[(path, prop)] = l = new List<Keyframe>(); l.Add(new Keyframe(sec, v)); }
                    K("m_LocalPosition.x", pos.x); K("m_LocalPosition.y", pos.y); K("m_LocalPosition.z", pos.z);
                    K("m_LocalRotation.x", rot.x); K("m_LocalRotation.y", rot.y); K("m_LocalRotation.z", rot.z); K("m_LocalRotation.w", rot.w);
                    K("m_LocalScale.x", scl.x); K("m_LocalScale.y", scl.y); K("m_LocalScale.z", scl.z);
                }
            }
            // クォータニオンの符号をそろえる（補間が遠回りしないように）
            foreach (var g in curves.Keys.Select(k => k.path).Distinct().ToList())
            {
                if (!curves.ContainsKey((g, "m_LocalRotation.w"))) continue;
                var qs = new[] { "x", "y", "z", "w" }.Select(c => curves[(g, "m_LocalRotation." + c)]).ToArray();
                for (int i = 1; i < qs[0].Count; i++)
                {
                    float dot = 0; for (int c = 0; c < 4; c++) dot += qs[c][i].value * qs[c][i - 1].value;
                    if (dot < 0) for (int c = 0; c < 4; c++) { var k = qs[c][i]; k.value = -k.value; qs[c][i] = k; }
                }
            }
            foreach (var kv in curves)
            {
                var keys = kv.Value;
                // 変化しないものは書かない（クリップを小さくする）。ただし位置・回転・スケールは成分をそろえて書く
                // （Unity は Transform の位置・スケールを 3 成分まとめて扱い、書かなかった成分を 0 にしてしまう。
                //  例: 左右に離れたボーンの X が 0 になり、手足が中央に寄る）
                var group = kv.Key.prop.Substring(0, kv.Key.prop.LastIndexOf('.'));
                var comps = group == "m_LocalRotation" ? new[] { "x", "y", "z", "w" } : new[] { "x", "y", "z" };
                if (comps.All(c => curves.TryGetValue((kv.Key.path, group + "." + c), out var cl) && cl.All(k => Mathf.Abs(k.value - cl[0].value) < 1e-6f))) continue;
                var curve = new AnimationCurve(keys.ToArray());
                for (int i = 0; i < curve.length; i++)
                {
                    AnimationUtility.SetKeyLeftTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                    AnimationUtility.SetKeyRightTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                }
                clip.SetCurve(kv.Key.path, typeof(Transform), kv.Key.prop, curve);
                keyed++;
            }

            // ---- ブレンドシェイプのウェイト ----
            foreach (var sd in skels)
            {
                if (sd.bsw == null || !sd.bsw.IsValid() || sd.bsNames == null || sd.bsNames.Length == 0) continue;
                var vals = timeList.Select(t => Val<pxr.VtFloatArray>(sd.bsw, t)).ToList();
                foreach (var r in smrs)
                {
                    var mesh = r.sharedMesh; if (mesh == null || mesh.blendShapeCount == 0) continue;
                    string path = AnimationUtility.CalculateTransformPath(r.transform, root);
                    // USD のメッシュでは「アニメーション側の名前（skel:blendShapes）」と「シェイプのプリム名（Unity での名前）」が別
                    var tokenOf = new Dictionary<string, string>();
                    foreach (var mp in meshPrims.Where(x => UsdNames.Decode((string)x.GetName()) == r.name || UsdNames.Decode((string)x.GetName()).Replace(':', '_') == r.name.Replace(':', '_')))
                    {
                        var toks = Val<pxr.VtTokenArray>(mp.GetAttribute(new pxr.TfToken("skel:blendShapes")), pxr.UsdTimeCode.Default().GetValue());
                        var rel = mp.GetRelationship(new pxr.TfToken("skel:blendShapeTargets"));
                        if (toks == null || rel == null || !rel.IsValid()) continue;
                        var tg = rel.GetTargets();
                        for (int i = 0; i < toks.size() && i < tg.Count; i++) tokenOf[UsdNames.Decode((string)tg[i].GetName())] = UsdNames.Decode((string)toks[i]);
                    }
                    for (int s = 0; s < mesh.blendShapeCount; s++)
                    {
                        string bn = mesh.GetBlendShapeName(s), bnD = UsdNames.Decode(bn);
                        string tok = tokenOf.TryGetValue(bnD, out var tk) ? tk : bnD;
                        int k = Array.FindIndex(sd.bsNames, n => n == tok || n == bnD || ShapeName(n) == ShapeName(bnD));
                        if (k < 0)
                        {
                            // 動きだけのストック（メッシュが無い）: 名前の後ろが一致するもの（Maya は「デフォーマー名_ターゲット名」で書く）
                            var nb = NKey(bnD);
                            if (nb.Length > 0) k = Array.FindIndex(sd.bsNames, n => NKey(n) == nb || NKey(n).EndsWith(nb));
                        }
                        if (k < 0) continue;
                        // ウェイトの 1 は「最後のフレームのウェイト」（インポーターにより 1 か 100）
                        float full = mesh.GetBlendShapeFrameWeight(s, mesh.GetBlendShapeFrameCount(s) - 1);
                        var keys = new List<Keyframe>();
                        for (int i = 0; i < timeList.Count; i++)
                            keys.Add(new Keyframe((float)((timeList[i] - start) / tcps), vals[i] != null && k < vals[i].size() ? vals[i][k] * full : 0f));
                        if (keys.All(x => Mathf.Abs(x.value - keys[0].value) < 1e-5f) && Mathf.Abs(keys[0].value) < 1e-5f) continue;
                        var curve = new AnimationCurve(keys.ToArray());
                        for (int i = 0; i < curve.length; i++)
                        {
                            AnimationUtility.SetKeyLeftTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                            AnimationUtility.SetKeyRightTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                        }
                        clip.SetCurve(path, typeof(SkinnedMeshRenderer), "blendShape." + bn, curve);
                        keyed++;
                    }
                }
            }
            if (keyed == 0) return null;
            clip.EnsureQuaternionContinuity();
            var settings = AnimationUtility.GetAnimationClipSettings(clip);
            settings.loopTime = false;
            AnimationUtility.SetAnimationClipSettings(clip, settings);

            Directory.CreateDirectory(outDir);
            var clipPath = outDir + "/" + Safe(clipName) + ".anim";
            var old = AssetDatabase.LoadAssetAtPath<AnimationClip>(clipPath);
            if (old != null) { EditorUtility.CopySerialized(clip, old); clip = old; }
            else AssetDatabase.CreateAsset(clip, clipPath);
            // 再生できるように Animator Controller を付ける（既にコントローラーがあれば触らない）
            var animator = go.GetComponent<Animator>();
            if (animator == null) animator = go.AddComponent<Animator>();   // ?? は Unity の「破棄済み」を null と見なさないので使わない
            if (animator.avatar != null && animator.avatar.isHuman)
            {
                // Humanoid の Avatar が付いていると、人型のボーンのカーブは筋肉の値に置き換わり、元の動きにならない。
                // 元どおり再生するため Avatar は外す（Avatar のアセットは残すので、Humanoid のアニメーションを使うときは付け直す）
                Debug.Log("[StockPasteUSD] アニメーションを元どおり再生するため、Animator の Avatar（Humanoid）を外しました: " + AssetDatabase.GetAssetPath(animator.avatar));
                animator.avatar = null;
            }
            if (animator.runtimeAnimatorController == null)
            {
                var ctrlPath = outDir + "/" + Safe(clipName) + ".controller";
                var ctrl = AssetDatabase.LoadAssetAtPath<AnimatorController>(ctrlPath) ?? AnimatorController.CreateAnimatorControllerAtPathWithClip(ctrlPath, clip);
                animator.runtimeAnimatorController = ctrl;
            }
            AssetDatabase.SaveAssets();
            Debug.Log("[StockPasteUSD] アニメーション: " + timeList.Count + " フレーム（" + tcps + " fps）・カーブ " + keyed + " 本 → " + clipPath);
            return clip;
        }

        // スケール（half3[]）。文字列経由で読む（half 型の変換がバージョンで違うため）
        static Vector3[] Scales(pxr.UsdAttribute a, double t)
        {
            if (a == null || !a.IsValid() || !a.HasAuthoredValue()) return null;
            var v = a.Get(new pxr.UsdTimeCode(t));
            if (v == null || v.IsEmpty()) return null;
            var nums = System.Text.RegularExpressions.Regex.Matches(v.ToString(), @"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?");
            var r = new Vector3[nums.Count / 3];
            for (int i = 0; i < r.Length; i++)
                r[i] = new Vector3(float.Parse(nums[i * 3].Value, System.Globalization.CultureInfo.InvariantCulture),
                                   float.Parse(nums[i * 3 + 1].Value, System.Globalization.CultureInfo.InvariantCulture),
                                   float.Parse(nums[i * 3 + 2].Value, System.Globalization.CultureInfo.InvariantCulture));
            return r;
        }

        // ジョイントのパス（Hips/Spine/...）を Unity の階層の名前でたどって対応付ける。左右を直した別名（MakeNamesUnique）も許す
        static Transform[] MapByHierarchy(Transform root, string[] joints, int[] parent)
        {
            var all = root.GetComponentsInChildren<Transform>(true);
            var res = new Transform[joints.Length];
            int hit = 0;
            bool Same(string a, string b)
            {
                if (a == b) return true;
                string la = a.ToLowerInvariant(), lb = b.ToLowerInvariant();
                return la.Replace("left", "#").Replace("right", "#") == lb.Replace("left", "#").Replace("right", "#");
            }
            for (int i = 0; i < joints.Length; i++)
            {
                string leaf = Leaf(joints[i]);
                IEnumerable<Transform> cands;
                if (parent[i] >= 0) { if (res[parent[i]] == null) continue; cands = res[parent[i]].Cast<Transform>(); }
                else cands = all.Where(t => t.name == leaf || Same(t.name, leaf));
                var used = new HashSet<Transform>(res.Where(x => x != null));
                res[i] = cands.FirstOrDefault(t => t.name == leaf && !used.Contains(t)) ?? cands.FirstOrDefault(t => Same(t.name, leaf) && !used.Contains(t));
                if (res[i] != null) hit++;
            }
            return hit >= joints.Length * 0.9 ? res : null;
        }

        static string Leaf(string j) { int k = j.LastIndexOf('/'); return k < 0 ? j : j.Substring(k + 1); }
        static string NKey(string n) => System.Text.RegularExpressions.Regex.Replace((n ?? "").ToLowerInvariant(), "[^a-z0-9]", "");
        static string ShapeName(string n) => System.Text.RegularExpressions.Regex.Replace(n ?? "", @"^__.+?__(?=.)", "");
        static string Safe(string s) => System.Text.RegularExpressions.Regex.Replace(s ?? "anim", @"[^\p{L}\p{Nd}_\-]", "_");   // 日本語の名前は残す

        static M4 Inv(M4 a)
        {
            // 4x4 の逆行列（ガウス・ジョルダン）
            var m = (double[])a.m.Clone(); var r = M4.Identity().m;
            for (int c = 0; c < 4; c++)
            {
                int piv = c; for (int i = c + 1; i < 4; i++) if (Math.Abs(m[i * 4 + c]) > Math.Abs(m[piv * 4 + c])) piv = i;
                if (piv != c) for (int k = 0; k < 4; k++) { var t = m[c * 4 + k]; m[c * 4 + k] = m[piv * 4 + k]; m[piv * 4 + k] = t; t = r[c * 4 + k]; r[c * 4 + k] = r[piv * 4 + k]; r[piv * 4 + k] = t; }
                double d = m[c * 4 + c]; if (Math.Abs(d) < 1e-15) d = 1e-15;
                for (int k = 0; k < 4; k++) { m[c * 4 + k] /= d; r[c * 4 + k] /= d; }
                for (int i = 0; i < 4; i++)
                {
                    if (i == c) continue;
                    double f = m[i * 4 + c];
                    if (f == 0) continue;
                    for (int k = 0; k < 4; k++) { m[i * 4 + k] -= f * m[c * 4 + k]; r[i * 4 + k] -= f * r[c * 4 + k]; }
                }
            }
            var o = new M4(); Array.Copy(r, o.m, 16); return o;
        }
#else
        public static AnimationClip Apply(GameObject go, string usdPath, string outDir, string clipName) => null;
#endif
    }
}
#endif
