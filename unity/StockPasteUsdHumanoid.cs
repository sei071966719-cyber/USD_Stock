// Stock Paste USD - Unity Editor 用（ペースト後の Humanoid Avatar 作成）
// 人型のキャラクターなら、ボーンを Unity の Humanoid に自動で割り当てて Avatar を作り、Animator に付ける。
//   * ボーン名から部位を判断する（Mixamo / VRM / Blender / Maya の一般的な名前に対応）
//   * 左右は名前ではなく位置で決める（名前の左右の書き間違いがあっても正しく割り当てる）
//   * Avatar は T ポーズ（スキンのバインドポーズ）から作る。ペースト時にポーズが付いていても構わない
//   * 同じ名前のボーンがあると Avatar を作れないので、重複した名前は別名にする（左右の取り違えは親の側に合わせて直す）
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace StockPasteUsd
{
    public static class HumanoidBuilder
    {
        static readonly HashSet<string> Noise = new HashSet<string> { "j", "bip", "c", "mixamorig", "def", "bone", "jnt", "joint", "b", "sk", "bn", "org" };
        static readonly HashSet<string> SideL = new HashSet<string> { "left", "l", "lft" };
        static readonly HashSet<string> SideR = new HashSet<string> { "right", "r", "rgt", "reft" };

        static List<string> Tokens(string name)
        {
            var n = name.Contains(":") ? name.Substring(name.LastIndexOf(':') + 1) : name;
            n = Regex.Replace(n, "([a-z0-9])([A-Z])", "$1 $2");                 // LeftUpLeg -> Left Up Leg
            n = Regex.Replace(n, "([A-Za-z])([0-9])", "$1 $2");
            return Regex.Split(n.ToLowerInvariant(), "[^a-z0-9]+").Where(t => t.Length > 0).ToList();
        }

        /// 部位（左右なし）。例: "UpperArm", "Index1"。わからなければ null
        static string Part(string name, out int sideHint)
        {
            var tk = Tokens(name);
            sideHint = tk.Any(SideL.Contains) ? -1 : tk.Any(SideR.Contains) ? 1 : 0;
            var core = tk.Where(t => !Noise.Contains(t) && !SideL.Contains(t) && !SideR.Contains(t)).ToList();
            var key = string.Join("", core);
            var fm = Regex.Match(key, @"^(?:hand)?(thumb|index|middle|ring|pinky|little)(proximal|intermediate|distal|\d)$");
            if (fm.Success)
            {
                var f = fm.Groups[1].Value == "pinky" ? "little" : fm.Groups[1].Value;
                var s = fm.Groups[2].Value;
                int k = s == "proximal" ? 1 : s == "intermediate" ? 2 : s == "distal" ? 3 : int.Parse(s);
                if (k < 1 || k > 3) return null;
                return char.ToUpper(f[0]) + f.Substring(1) + k;
            }
            switch (key)
            {
                case "hips": case "hip": case "pelvis": return "Hips";
                case "spine": case "spine0": return "Spine";
                case "spine1": case "chest": return "Chest";
                case "spine2": case "upperchest": return "UpperChest";
                case "neck": return "Neck";
                case "head": return "Head";
                case "eye": return "Eye";
                case "jaw": return "Jaw";
                case "upleg": case "upperleg": case "thigh": return "UpperLeg";
                case "leg": case "lowerleg": case "calf": case "shin": case "knee": return "LowerLeg";
                case "foot": case "ankle": return "Foot";
                case "toebase": case "toe": case "toes": case "ball": return "Toes";
                case "shoulder": case "clavicle": return "Shoulder";
                case "arm": case "upperarm": return "UpperArm";
                case "forearm": case "lowerarm": case "elbow": return "LowerArm";
                case "hand": case "wrist": return "Hand";
            }
            return null;
        }

        static readonly Dictionary<string, string> Center = new Dictionary<string, string>
        { { "Hips", "Hips" }, { "Spine", "Spine" }, { "Chest", "Chest" }, { "UpperChest", "UpperChest" }, { "Neck", "Neck" }, { "Head", "Head" }, { "Jaw", "Jaw" } };
        static readonly Dictionary<string, string> Limb = new Dictionary<string, string>
        {
            { "UpperLeg", "UpperLeg" }, { "LowerLeg", "LowerLeg" }, { "Foot", "Foot" }, { "Toes", "Toes" },
            { "Shoulder", "Shoulder" }, { "UpperArm", "UpperArm" }, { "LowerArm", "LowerArm" }, { "Hand", "Hand" }, { "Eye", "Eye" },
        };

        static string HumanName(string part, int side)
        {
            if (Center.ContainsKey(part)) return HumanTrait.BoneName.FirstOrDefault(n => n.Replace(" ", "") == part);
            var lr = side < 0 ? "Left" : "Right";
            if (Limb.ContainsKey(part)) return HumanTrait.BoneName.FirstOrDefault(n => n.Replace(" ", "") == lr + part);
            var m = Regex.Match(part, @"^(Thumb|Index|Middle|Ring|Little)(\d)$");
            if (m.Success)
            {
                var seg = m.Groups[2].Value == "1" ? "Proximal" : m.Groups[2].Value == "2" ? "Intermediate" : "Distal";
                return HumanTrait.BoneName.FirstOrDefault(n => n == lr + " " + m.Groups[1].Value + " " + seg);
            }
            return null;
        }

        static string SwapSide(string name, Transform parent)
        {
            var anc = new List<string>();
            for (var t = parent; t != null; t = t.parent) anc.Add(t.name.ToLowerInvariant());
            var a = string.Join(" ", anc); var low = name.ToLowerInvariant();
            foreach (var (x, y) in new[] { ("left", "right"), ("right", "left") })
                if (low.Contains(x) && a.Contains(y) && !a.Contains(x))
                    return Regex.Replace(name, x, m => m.Value == x.ToUpperInvariant() ? y.ToUpperInvariant()
                                                       : char.IsUpper(m.Value[0]) ? char.ToUpper(y[0]) + y.Substring(1) : y, RegexOptions.IgnoreCase);
            return null;
        }

        /// 同じ名前のトランスフォームを別名にする（Avatar はボーンを名前で探すため）
        public static int MakeNamesUnique(Transform root)
        {
            var all = root.GetComponentsInChildren<Transform>(true);
            var used = new HashSet<string>(); int renamed = 0;
            // 子が 1 つで同じ名前の入れ物（USD の Skeleton プリム "Hips" の下にジョイント "Hips" など）は入れ物の方を改名する
            foreach (var t in all)
                if (t.childCount == 1 && t.GetChild(0).name == t.name) { t.name += "_Skeleton"; renamed++; }
            foreach (var t in all)
            {
                if (used.Add(t.name)) continue;
                var n = SwapSide(t.name, t.parent);
                if (n == null || used.Contains(n)) { int k = 2; while (used.Contains(t.name + "_" + k)) k++; n = t.name + "_" + k; }
                t.name = n; used.Add(n); renamed++;
            }
            return renamed;
        }

        /// 人型なら Avatar を作って Animator に付ける。作ったら true
        public static bool Apply(GameObject go, string outDir)
        {
            var skins = go.GetComponentsInChildren<SkinnedMeshRenderer>(true).Where(r => r.sharedMesh != null && r.bones.Length > 0).ToList();
            if (skins.Count == 0) return false;
            MakeNamesUnique(go.transform);
            var bones = new HashSet<Transform>(skins.SelectMany(r => r.bones).Where(b => b != null));
            // バインドポーズ（T ポーズ）のワールド行列
            var bind = new Dictionary<Transform, Matrix4x4>();
            foreach (var r in skins)
            {
                var bp = r.sharedMesh.bindposes; var bs = r.bones;
                for (int i = 0; i < bs.Length && i < bp.Length; i++)
                    if (bs[i] != null && !bind.ContainsKey(bs[i])) bind[bs[i]] = r.transform.localToWorldMatrix * bp[i].inverse;
            }
            Matrix4x4 W(Transform t) => bind.TryGetValue(t, out var m) ? m : t.localToWorldMatrix;

            // 部位の候補
            var cands = new Dictionary<string, List<(Transform t, int hint)>>();
            foreach (var t in go.GetComponentsInChildren<Transform>(true))
            {
                if (!bones.Contains(t) && !t.GetComponentsInChildren<Transform>(true).Any(bones.Contains)) continue;
                var p = Part(t.name, out var hint);
                if (p == null) continue;
                if (!cands.TryGetValue(p, out var l)) cands[p] = l = new List<(Transform, int)>();
                l.Add((t, hint));
            }
            if (!cands.ContainsKey("Hips")) return false;
            var hips = cands["Hips"].OrderByDescending(c => c.t.childCount).ThenBy(c => Depth(c.t)).First().t;
            var rootInv = go.transform.localToWorldMatrix.inverse;
            Vector3 P(Transform t) => (rootInv * W(t)).GetColumn(3);
            // キャラクターの正面: 足首 → つま先の向き（無ければ Unity の人型の向き +Z）。
            // 名前の Left / Right より位置を優先する（名前の付け間違いがあっても左右を取り違えない）
            var fwd = Vector3.zero;
            if (cands.TryGetValue("Toes", out var toes))
                foreach (var (tt, _) in toes) if (tt.parent != null) { var d = P(tt) - P(tt.parent); d.y = 0; fwd += d; }
            if (fwd.sqrMagnitude < 1e-10f) fwd = Vector3.forward;
            fwd.Normalize();
            var right = Vector3.Cross(Vector3.up, fwd);          // 左手系: 正面 +Z のとき右は +X
            float Side(Transform t, int hint)
            {
                var x = Vector3.Dot(P(t) - P(hips), right);
                var size = Mathf.Max(1e-4f, Mathf.Abs(P(hips).y));
                return Mathf.Abs(x) > size * 0.01f ? Mathf.Sign(x) : hint;
            }
            var map = new Dictionary<string, Transform>();
            foreach (var kv in cands)
                foreach (var (t, hint) in kv.Value.OrderBy(c => Depth(c.t)))
                {
                    if (!t.IsChildOf(hips) && t != hips) continue;
                    int side = Center.ContainsKey(kv.Key) ? 0 : (int)Side(t, hint);
                    if (side == 0 && !Center.ContainsKey(kv.Key)) continue;
                    var hn = HumanName(kv.Key, side);
                    if (hn == null || map.ContainsKey(hn)) continue;
                    if (kv.Key == "Hips" && t != hips) continue;
                    map[hn] = t;
                }
            // 必須のボーンがそろっていなければ人型ではない
            foreach (var req in HumanTrait.BoneName.Where((n, i) => HumanTrait.RequiredBone(i)))
                if (!map.ContainsKey(req)) { Debug.Log("[StockPasteUSD] 人型のボーン「" + req + "」が見つからないので Humanoid にしません（Generic のまま）"); return false; }

            var desc = new HumanDescription
            {
                human = map.Select(kv => { var hb = new HumanBone { humanName = kv.Key, boneName = kv.Value.name }; hb.limit.useDefaultValues = true; return hb; }).ToArray(),
                skeleton = go.GetComponentsInChildren<Transform>(true).Select(t =>
                {
                    // ボーンはバインドポーズ（T ポーズ）、それ以外は今の値
                    if (t == go.transform || !(bind.ContainsKey(t) || bind.ContainsKey(t.parent)))
                        return new SkeletonBone { name = t.name, position = t.localPosition, rotation = t.localRotation, scale = t.localScale };
                    var local = W(t.parent).inverse * W(t);
                    Vector3 c0 = local.GetColumn(0), c1 = local.GetColumn(1), c2 = local.GetColumn(2);
                    var sc = new Vector3(c0.magnitude, c1.magnitude, c2.magnitude);
                    var rot = sc.x > 1e-8f && sc.y > 1e-8f && sc.z > 1e-8f ? Quaternion.LookRotation(c2 / sc.z, c1 / sc.y) : t.localRotation;
                    return new SkeletonBone { name = t.name, position = local.GetColumn(3), rotation = rot, scale = sc };
                }).ToArray(),
                upperArmTwist = 0.5f, lowerArmTwist = 0.5f, upperLegTwist = 0.5f, lowerLegTwist = 0.5f,
                armStretch = 0.05f, legStretch = 0.05f, feetSpacing = 0f, hasTranslationDoF = false,
            };
            var avatar = AvatarBuilder.BuildHumanAvatar(go, desc);
            if (avatar == null || !avatar.isValid || !avatar.isHuman)
            {
                Debug.LogWarning("[StockPasteUSD] Humanoid の Avatar を作れませんでした（Generic のまま）");
                return false;
            }
            avatar.name = go.name + "Avatar";
            var path = outDir + "/" + Regex.Replace(go.name, @"[^0-9A-Za-z_\-]", "_") + "_Avatar.asset";
            var old = AssetDatabase.LoadAssetAtPath<Avatar>(path);
            if (old != null) AssetDatabase.DeleteAsset(path);
            AssetDatabase.CreateAsset(avatar, path);
            // 読み込みで子に付いた Animator は外し、ルートに 1 つだけ付ける（Avatar はルートから作っているため）
            foreach (var a in go.GetComponentsInChildren<Animator>(true))
                if (a.gameObject != go) UnityEngine.Object.DestroyImmediate(a);
            var anim = go.GetComponent<Animator>();
            if (anim == null) anim = go.AddComponent<Animator>();
            anim.avatar = avatar;
            Debug.Log("[StockPasteUSD] Humanoid の Avatar を作りました: " + map.Count + " ボーン");
            return true;
        }

        static int Depth(Transform t) { int d = 0; for (; t.parent != null; t = t.parent) d++; return d; }
    }
}
#endif
