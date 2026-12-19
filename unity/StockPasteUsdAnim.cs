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
            var pcPrims = new List<pxr.UsdPrim>();      // 頂点アニメーション（毎フレームの頂点位置）のあるメッシュ
            var animXf = new List<pxr.UsdPrim>();
            var times = new SortedSet<double>();
            foreach (pxr.UsdPrim p in stage.Traverse())
            {
                string tn = (string)p.GetTypeName();
                if (tn == "Mesh")
                {
                    meshPrims.Add(p);
                    var pa = p.GetAttribute(new pxr.TfToken("points"));
                    if (pa != null && pa.IsValid() && pa.GetNumTimeSamples() > 1) { pcPrims.Add(p); foreach (var t in Times(pa)) times.Add(t); }
                }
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
            // Humanoid.MakeNamesUnique が改名した名前か（"<名前>_Skeleton"・重なった名前の "<名前>_2"）。
            // ルートと同じ名前の子も "_2" になる（2026-12-19 U12 で再現: /final_blender/pc_wave/pc_wave が見つからない）
            bool Renamed(string have, string want) =>
                have == want + "_Skeleton" || System.Text.RegularExpressions.Regex.IsMatch(have, "^" + System.Text.RegularExpressions.Regex.Escape(want) + "_[0-9]+$");
            var defPrim = stage.GetDefaultPrim();
            pxr.UsdPrim rootPrim = stage.GetPseudoRoot();
            if (defPrim != null && defPrim.IsValid())
            {
                var kids = new HashSet<string>(); foreach (pxr.UsdPrim c in defPrim.GetChildren()) kids.Add(UsdNames.Decode((string)c.GetName()));
                // 直下の子が全部改名されていても既定のプリムとみなす（自動点検 1625 No.1: A → A_2・B → B_Skeleton で /A/A が見つからなかった）
                int hit = 0; foreach (Transform c in root) if (kids.Contains(c.name) || kids.Any(k => Renamed(c.name, k))) hit++;
                if (hit > 0) rootPrim = defPrim;
            }
            Transform FindPrim(pxr.UsdPrim p)
            {
                string rp = rootPrim.GetPath().ToString();
                if (p.GetPath().ToString() == rp) return root;
                var chain = new List<string>();
                for (var q = p; q.IsValid() && q.GetPath().ToString() != rp && !q.IsPseudoRoot(); q = q.GetParent()) chain.Insert(0, UsdNames.Decode((string)q.GetName()));
                // 一番上の prim が 1 つだけで、それ自体が形（Maya は transform と shape を 1 つの Mesh に書く）のとき、
                // 読み込み側はそれを入れ物にせず root そのものにする → root を defaultPrim とみなす
                // （2026-12-19 実測: Maya で動く球 1 つをストック → Unity で「オブジェクトが見つかりません /maya_check_sphere」）
                if (chain.Count > 0 && defPrim != null && defPrim.IsValid() && rootPrim.IsPseudoRoot()
                    && chain[0] == UsdNames.Decode((string)defPrim.GetName()))
                {
                    bool asChild = false;
                    foreach (Transform c in root) if (c.name == chain[0] || c.name.Replace(':', '_') == chain[0] || Renamed(c.name, chain[0])) { asChild = true; break; }
                    if (!asChild) chain.RemoveAt(0);
                }
                var t = root;
                foreach (var n in chain)
                {
                    Transform nx = null;
                    foreach (Transform c in t) if (c.name == n || c.name.Replace(':', '_') == n) { nx = c; break; }
                    // Humanoid.MakeNamesUnique が改名したもの（同じ名前の子を 1 つ持つ入れ物 → "<名前>_Skeleton"、
                    // 重なった名前 → "<名前>_2" など）。完全に一致するものが無いときだけ
                    if (nx == null)
                        foreach (Transform c in t)
                            if (Renamed(c.name, n)) { nx = c; break; }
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
            // 静止時（読み込み側が置いた姿勢）の時刻: 動く xformOp に既定値（時刻なしの値）が無ければ、読み込み側は開始時刻の値で置く。
            // 既定の時刻で計算すると単位行列になり、オフセットがずれて動きが飛ぶ（2026-12-17 実測: Blender のカメラが y = 9.6 m に飛んだ）
            double RestT(pxr.UsdPrim p)
            {
                for (var q = p; q != null && q.IsValid() && !q.IsPseudoRoot(); q = q.GetParent())
                    foreach (pxr.UsdAttribute a in q.GetAttributes())
                    {
                        if (!((string)a.GetName()).StartsWith("xformOp:") || a.GetNumTimeSamples() == 0) continue;
                        var d = a.Get(pxr.UsdTimeCode.Default());
                        if (d == null || d.IsEmpty()) return timeList[0];
                    }
                return pxr.UsdTimeCode.Default().GetValue();
            }
            foreach (var p in animXf)
            {
                var tr = FindPrim(p);
                if (tr == null) { Debug.LogWarning("[StockPasteUSD] アニメーション: オブジェクトが見つかりません " + p.GetPath()); continue; }
                var pp = p;
                double rt = RestT(pp);
                if (tr == root)
                    nodes.Add((tr, t => WorldOf(pp, t), WorldOf(pp, rt)));
                else
                    nodes.Add((tr, t => WorldOf(pp, t) * RootInv(t), WorldOf(pp, rt) * (rootPrim.IsPseudoRoot() ? M4.Identity() : Inv(WorldOf(rootPrim, rt)))));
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
                        // 回転だけ（行列式 +1）。右手系 → 左手系の反転は ToUnity の X 反転で済んでいるので、G に反転が入ると
                        // 鏡に映した動きになる（Z-up で静止時のボーンが一直線のとき、反転と回転の区別がつかず反転が選ばれていた。
                        // 2026-12-17 実測: Blender の腕がカメラに向かって曲がるのに、Unity では反対向き）
                        if (g.determinant < 0) continue;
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
            var pathTr = new Dictionary<string, Transform>();
            // 貼った時点の値（カーブを書かないと、この値のまま残る）
            float Pasted(string path, string prop)
            {
                var tr = pathTr[path];
                var c = prop.Substring(prop.LastIndexOf('.') + 1);
                if (prop.StartsWith("m_LocalRotation")) { var q = tr.localRotation; return c == "x" ? q.x : c == "y" ? q.y : c == "z" ? q.z : q.w; }
                var v = prop.StartsWith("m_LocalPosition") ? tr.localPosition : tr.localScale;
                return c == "x" ? v.x : c == "y" ? v.y : v.z;
            }
            foreach (var t in timeList)
            {
                float sec = (float)((t - start) / tcps);
                foreach (var tr in usdOf.Keys)
                {
                    var local = tr == root ? UnityRel(tr, t) : ParentRel(tr, t).inverse * UnityRel(tr, t);                    Decompose(local, out var pos, out var rot, out var scl);
                    string path = AnimationUtility.CalculateTransformPath(tr, root);
                    pathTr[path] = tr;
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
                // 変化せず、貼った時点の値と同じものは書かない（クリップを小さくする）。ただし位置・回転・スケールは成分をそろえて書く
                // （Unity は Transform の位置・スケールを 3 成分まとめて扱い、書かなかった成分を 0 にしてしまう。
                //  例: 左右に離れたボーンの X が 0 になり、手足が中央に寄る）。
                // 動かなくても、貼った時点（レスト）と違う姿勢で止まっているボーンは書く（2026-12-17 実測: 焼き込んだリグの
                // スカート・リボンの先が、Blender・USD の正解から最大 32 cm ずれていた）
                var group = kv.Key.prop.Substring(0, kv.Key.prop.LastIndexOf('.'));
                var comps = group == "m_LocalRotation" ? new[] { "x", "y", "z", "w" } : new[] { "x", "y", "z" };
                bool still = comps.All(c => curves.TryGetValue((kv.Key.path, group + "." + c), out var cl) && cl.All(k => Mathf.Abs(k.value - cl[0].value) < 1e-6f));
                if (still)
                {
                    float sign = 1f;
                    if (group == "m_LocalRotation")
                    {
                        float dot = 0; foreach (var c in comps) dot += curves[(kv.Key.path, group + "." + c)][0].value * Pasted(kv.Key.path, group + "." + c);
                        sign = dot < 0 ? -1f : 1f;      // q と -q は同じ回転
                    }
                    if (comps.All(c => Mathf.Abs(curves[(kv.Key.path, group + "." + c)][0].value - sign * Pasted(kv.Key.path, group + "." + c)) < 1e-5f)) continue;
                }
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
            // ---- 頂点アニメーション（頂点キャッシュ） ----
            foreach (var mp in pcPrims)
            {
                var tr = FindPrim(mp);
                if (tr == null) { Debug.LogWarning("[StockPasteUSD] 頂点アニメーション: オブジェクトが見つかりません " + mp.GetPath()); continue; }
                try { keyed += PointCache(mp, tr, root, timeList, start, tcps, clip, outDir); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 頂点アニメーションを付けられません（" + tr.name + "）: " + e.Message); }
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

        // ---------------- 頂点キャッシュ → 複数フレームのブレンドシェイプ ----------------
        // Unity には Alembic / Geometry Cache に当たる標準の仕組みが無い。各フレームの頂点位置を 1 つのブレンドシェイプの
        // 中間フレーム（in-between）にして、クリップでウェイトを 100/N → 100 へ一定の速さで動かす。中間フレームの間は
        // Unity が直線で補間するので、各フレームでは元の頂点位置と一致し、間はフレーム間の直線補間になる（USD の補間と同じ）。
        // 頂点の数・つながりが変わるメッシュ（流体など）はできないので警告して飛ばす。
        const string PointCacheShape = "pointcache";
        const long PointCacheMaxValues = 30_000_000;    // 頂点数 × フレーム数の上限（約 360 MB。これを超えるとメッシュのアセットが大きすぎる）

        static Vector3[] Pts(pxr.UsdAttribute a, double t)
        {
            var v = Val<pxr.VtVec3fArray>(a, t);
            if (v == null) return null;
            var r = new Vector3[v.size()];
            for (int i = 0; i < r.Length; i++) { var p = v[i]; r[i] = new Vector3(p[0], p[1], p[2]); }
            return r;
        }

        /// <summary>USD の頂点 → Unity のメッシュの頂点の対応。軸の入れ替え・反転（48 通り、Z-up → Y-up や X 反転）と
        /// 一様なスケール・位置ずれを外接箱から求め、頂点位置で対応付ける。戻り値: Unity の頂点ごとの USD の頂点番号（-1 = 無し）</summary>
        internal static int[] MapPoints(Vector3[] verts, Bounds vb, Vector3[] pts, out Matrix4x4 xf, out int hits)
        {
            xf = Matrix4x4.identity; hits = -1;
            if (pts == null || pts.Length == 0 || verts.Length == 0) return null;
            int[] best = null;
            float cell = Mathf.Max(vb.size.magnitude, 1e-6f) * 2e-5f;
            var perms = new[] { new[] { 0, 1, 2 }, new[] { 0, 2, 1 }, new[] { 1, 0, 2 }, new[] { 1, 2, 0 }, new[] { 2, 0, 1 }, new[] { 2, 1, 0 } };
            foreach (var pm in perms)
                for (int sgn = 0; sgn < 8; sgn++)
                {
                    var g = Matrix4x4.zero; g[3, 3] = 1;
                    for (int r = 0; r < 3; r++) g[r, pm[r]] = (sgn >> r & 1) == 0 ? 1 : -1;
                    var pb = new Bounds(g.MultiplyVector(pts[0]), Vector3.zero);
                    for (int i = 1; i < pts.Length; i++) pb.Encapsulate(g.MultiplyVector(pts[i]));
                    // スケールの候補: 外接箱の比と、単位の換算でよくある値（読み込み側は頂点を中心に寄せないので、位置ずれ 0 も試す。
                    // 外接箱は読み込んだ時刻の形で少し違うことがあり、外接箱の中心から求めた位置ずれだけでは合わない）
                    float sb = vb.size.magnitude / Mathf.Max(1e-9f, pb.size.magnitude);
                    foreach (var s in new[] { sb, 1f, 0.01f, 100f })
                    {
                        // 外接箱の寸法が合わない向き・スケールは飛ばす（各軸の差が対角の 5% 以内）
                        float tol = vb.size.magnitude * 0.05f;
                        if (Mathf.Abs(pb.size.x * s - vb.size.x) > tol || Mathf.Abs(pb.size.y * s - vb.size.y) > tol || Mathf.Abs(pb.size.z * s - vb.size.z) > tol) continue;
                        foreach (var off in new[] { Vector3.zero, vb.center - pb.center * s })   // pb は向きを直した後の外接箱
                        {
                            var m = Matrix4x4.Scale(Vector3.one * s) * g;
                            m.SetColumn(3, new Vector4(off.x, off.y, off.z, 1));
                            var map = Match(m, out int h);
                            if (h > hits) { hits = h; best = map; xf = m; }
                            if (h == verts.Length) return best;
                        }
                    }
                }
            return best;

            int[] Match(Matrix4x4 m, out int h)
            {
                    var grid = new Dictionary<(long, long, long), int>(pts.Length);
                    for (int i = 0; i < pts.Length; i++)
                    {
                        var q = m.MultiplyPoint3x4(pts[i]);
                        var k = ((long)Math.Round(q.x / cell), (long)Math.Round(q.y / cell), (long)Math.Round(q.z / cell));
                        if (!grid.ContainsKey(k)) grid[k] = i;
                    }
                    var map = new int[verts.Length]; h = 0;
                    for (int v = 0; v < verts.Length; v++)
                    {
                        var p = verts[v]; long x = (long)Math.Round(p.x / cell), y = (long)Math.Round(p.y / cell), z = (long)Math.Round(p.z / cell);
                        if (!grid.TryGetValue((x, y, z), out int found))
                        {
                            found = -1;
                            for (int dx = -1; dx <= 1 && found < 0; dx++) for (int dy = -1; dy <= 1 && found < 0; dy++) for (int dz = -1; dz <= 1 && found < 0; dz++)
                                if (grid.TryGetValue((x + dx, y + dy, z + dz), out var f2)) found = f2;
                        }
                        map[v] = found; if (found >= 0) h++;
                    }
                    return map;
            }
        }

        static int PointCache(pxr.UsdPrim mp, Transform tr, Transform root, List<double> timeList, double start, double tcps, AnimationClip clip, string outDir)
        {
            var pa = mp.GetAttribute(new pxr.TfToken("points"));
            var fvi = mp.GetAttribute(new pxr.TfToken("faceVertexIndices"));
            if (fvi != null && fvi.IsValid() && fvi.GetNumTimeSamples() > 1)
            { Debug.LogWarning("[StockPasteUSD] 頂点アニメーション: " + tr.name + " は面のつながりが毎フレーム変わるので付けられません（Unity は頂点の数が変わるメッシュを再生できません）"); return 0; }
            var mf = tr.GetComponent<MeshFilter>(); var mr = tr.GetComponent<MeshRenderer>(); var smr = tr.GetComponent<SkinnedMeshRenderer>();
            var mesh = smr != null ? smr.sharedMesh : mf != null ? mf.sharedMesh : null;
            if (mesh == null) { Debug.LogWarning("[StockPasteUSD] 頂点アニメーション: " + tr.name + " にメッシュがありません"); return 0; }
            if ((long)mesh.vertexCount * timeList.Count > PointCacheMaxValues)
            { Debug.LogWarning("[StockPasteUSD] 頂点アニメーション: " + tr.name + " は大きすぎるので付けません（頂点 " + mesh.vertexCount + " × " + timeList.Count + " フレーム）"); return 0; }

            // 対応付け: 読み込み側がどの時刻の形を使ったか分からないので、既定の値と最初のフレームの両方を試す
            var verts = mesh.vertices; var vb = mesh.bounds;
            int[] map = null; Matrix4x4 xf = Matrix4x4.identity; int hits = -1;
            foreach (var pts0 in new[] { Pts(pa, pxr.UsdTimeCode.Default().GetValue()), Pts(pa, timeList[0]) })
            {
                var m = MapPoints(verts, vb, pts0, out var x, out var h);
                if (m != null && h > hits) { map = m; xf = x; hits = h; }
            }
            if (map == null || hits < verts.Length * 0.95f)
            { Debug.LogWarning("[StockPasteUSD] 頂点アニメーション: " + tr.name + " の頂点を対応付けられません（" + Math.Max(hits, 0) + "/" + verts.Length + "）"); return 0; }

            // 同じ形のメッシュの共有（インスタンス化）を外して、このオブジェクト用のメッシュにする
            var own = UnityEngine.Object.Instantiate(mesh); own.name = mesh.name + "_" + PointCacheShape;
            int si = own.GetBlendShapeIndex(PointCacheShape);
            if (si >= 0)
            {
                // 付け直し: 他のシェイプを残してこのシェイプだけ外す（Unity に「1 つだけ消す」API が無いので作り直す）
                var keep = new List<(string, List<(float, Vector3[], Vector3[], Vector3[])>)>();
                for (int s = 0; s < own.blendShapeCount; s++)
                {
                    if (s == si) continue;
                    var fr = new List<(float, Vector3[], Vector3[], Vector3[])>();
                    for (int f = 0; f < own.GetBlendShapeFrameCount(s); f++)
                    {
                        var d = new Vector3[own.vertexCount]; var n = new Vector3[own.vertexCount]; var tg = new Vector3[own.vertexCount];
                        own.GetBlendShapeFrameVertices(s, f, d, n, tg); fr.Add((own.GetBlendShapeFrameWeight(s, f), d, n, tg));
                    }
                    keep.Add((own.GetBlendShapeName(s), fr));
                }
                own.ClearBlendShapes();
                foreach (var (nm, fr) in keep) foreach (var (w, d, n, tg) in fr) own.AddBlendShapeFrame(nm, w, d, n, tg);
            }
            int N = timeList.Count;
            var dv = new Vector3[verts.Length];
            for (int k = 0; k < N; k++)
            {
                var pts = Pts(pa, timeList[k]);
                if (pts == null) throw new Exception("フレーム " + timeList[k] + " の頂点が読めません");
                for (int v = 0; v < verts.Length; v++)
                {
                    int pi = map[v];
                    dv[v] = pi >= 0 && pi < pts.Length ? xf.MultiplyPoint3x4(pts[pi]) - verts[v] : Vector3.zero;
                }
                // フレーム k はウェイト 100·(k+1)/N。ウェイト 0（元のメッシュ）は使わない（読み込んだ形が最初のフレームと違うことがあるため）
                own.AddBlendShapeFrame(PointCacheShape, 100f * (k + 1) / N, dv, null, null);
            }
            own.RecalculateBounds();
            Directory.CreateDirectory(outDir);
            var meshPath = outDir + "/" + Safe(tr.name) + "_" + PointCacheShape + ".asset";
            var oldMesh = AssetDatabase.LoadAssetAtPath<Mesh>(meshPath);
            if (oldMesh != null) { EditorUtility.CopySerialized(own, oldMesh); UnityEngine.Object.DestroyImmediate(own); own = oldMesh; }
            else AssetDatabase.CreateAsset(own, meshPath);

            // MeshRenderer → SkinnedMeshRenderer（ブレンドシェイプはスキンメッシュでしか再生できない）
            if (smr == null)
            {
                var mats = mr != null ? mr.sharedMaterials : new Material[0];
                var shadow = mr != null ? mr.shadowCastingMode : UnityEngine.Rendering.ShadowCastingMode.On;
                if (mr != null) UnityEngine.Object.DestroyImmediate(mr);
                if (mf != null) UnityEngine.Object.DestroyImmediate(mf);
                smr = tr.gameObject.AddComponent<SkinnedMeshRenderer>();
                smr.sharedMaterials = mats; smr.shadowCastingMode = shadow;
            }
            smr.sharedMesh = own;
            smr.updateWhenOffscreen = true;         // 外接箱はウェイト 0 の形なので、動いた形が画面外判定で消えないように
            si = own.GetBlendShapeIndex(PointCacheShape);
            smr.SetBlendShapeWeight(si, 100f / N);

            var keys = new Keyframe[N];
            for (int k = 0; k < N; k++) keys[k] = new Keyframe((float)((timeList[k] - start) / tcps), 100f * (k + 1) / N);
            var curve = new AnimationCurve(keys);
            for (int i = 0; i < curve.length; i++)
            {
                AnimationUtility.SetKeyLeftTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                AnimationUtility.SetKeyRightTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
            }
            clip.SetCurve(AnimationUtility.CalculateTransformPath(tr, root), typeof(SkinnedMeshRenderer), "blendShape." + PointCacheShape, curve);
            Debug.Log("[StockPasteUSD] 頂点アニメーション: " + tr.name + "（頂点 " + verts.Length + " × " + N + " フレーム）→ ブレンドシェイプ「" + PointCacheShape + "」 " + meshPath);
            return 1;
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
