// Stock Paste USD - Unity Editor 用（マテリアルのストックの割り当て）
// マテリアルのストック（meta.json の kind = "material"。メッシュは無く、Painter などのテクスチャから作ったマテリアルだけ）を、
// ヒエラルキーで選んだ GameObject（子の Renderer を含む）に割り当てる。
//   * 割り当て先の単位: Renderer × サブメッシュのマテリアルスロット
//   * 対応付けは Python 版（core.match_material_targets）と同じ:
//       1. 今付いているマテリアル名が同じ（既定の名前 lambert1 などは後回し）
//       2. オブジェクト名・メッシュ名が mesh_hints（Painter のメッシュ名）にある
//       3. ストックのマテリアルが 1 つだけならそれ
//       4. それでも決まらなければダイアログで選ぶ
//   * マテリアルは既存のペーストと同じ選び方（URP Lit / HDRP Lit / Standard、lilToon などは設定どおり）
//   * UDIM: メッシュの UV から使っているタイルごとにサブメッシュを分け、タイルのテクスチャのマテリアルを割り当てる。
//     分けたメッシュは新しいアセットとして保存して差し替える（元のメッシュ = FBX などは変えない）
//   * Undo できる。同じストックの同じマテリアルが作ってあれば、作り直さずにそのアセットを使う
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace StockPasteUsd
{
    public static partial class MaterialBuilder
    {
        // ---------------- マテリアルのストック用の入り口（MaterialStock から呼ぶ） ----------------
        // 作ってあるマテリアルを使い回すかの目印。テンプレートで組むときは、テンプレートが変わったら作り直すよう、その GUID と更新も含める
        internal static string KindLabel(bool character)
        {
            var k = Decide(character);
            if (k != Kind.Tmpl) return k.ToString();
            var p = AssetDatabase.GetAssetPath(Template);
            long t = 0; try { t = File.GetLastWriteTimeUtc(p).Ticks / TimeSpan.TicksPerSecond; } catch { }
            return k + ":" + AssetDatabase.AssetPathToGUID(p) + ":" + t;
        }

        internal static string FileNameFor(Dictionary<string, object> cm, string tile) => FileName(cm, tile);

        internal static void PrefetchForStock(Dictionary<string, object> mats, string dir)
        {
            try { PrefetchTextures(mats, dir); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] テクスチャの事前読み込みをスキップ: " + e.Message); }
        }

        internal static bool UsesUdim(Dictionary<string, object> cm) => HasUdim(cm);

        internal static string SafeName(string s) => Safe(s);

        /// <summary>マテリアルを作る（既存のペーストと同じ規則）。保存先は outDir/名前[_タイル].mat</summary>
        internal static Material BuildForStock(Dictionary<string, object> cm, string dir, string outDir, string tile, bool character)
            => Build(cm, dir, outDir, tile, Decide(character));

        /// <summary>UDIM のテクスチャが実際にあるタイル（1001, 1002, ...）</summary>
        internal static List<string> TilesOnDisk(Dictionary<string, object> cm, string dir)
        {
            var res = new SortedSet<string>();
            foreach (var p in cm.Values.OfType<Dictionary<string, object>>())
            {
                var t = TexOf(p);
                if (t == null || !t.file.Contains("<UDIM>")) continue;
                var fp = t.file.Replace("<UDIM>", "@UDIM@");
                var abs = Path.IsPathRooted(fp) ? fp : Path.GetFullPath(Path.Combine(dir, fp));
                var d = Path.GetDirectoryName(abs);
                if (!Directory.Exists(d)) continue;
                var name = Path.GetFileName(abs);
                var re = new Regex("^" + Regex.Escape(name).Replace("@UDIM@", @"(1\d{3})") + "$", RegexOptions.IgnoreCase);
                foreach (var f in Directory.GetFiles(d, name.Replace("@UDIM@", "????")))
                {
                    var m = re.Match(Path.GetFileName(f));
                    if (m.Success) res.Add(m.Groups[1].Value);
                }
            }
            return res.ToList();
        }

        /// <summary>キャッシュ（texcache）が無いテクスチャは、元の場所（src）を使う（Python の read_materials と同じ）</summary>
        internal static void FallbackToSource(Dictionary<string, object> mats, string stockDir)
        {
            foreach (var cm in mats.Values.OfType<Dictionary<string, object>>())
                foreach (var p in cm.Values.OfType<Dictionary<string, object>>())
                {
                    var t = D(p, "tex");
                    if (t == null || !(t.TryGetValue("file", out var fo) && fo is string f && f.Length > 0)) continue;
                    if (!(t.TryGetValue("src", out var so) && so is string src && src.Length > 0) || src == f) continue;
                    if (FilesExist(f, stockDir)) continue;
                    if (FilesExist(src, stockDir)) t["file"] = src;
                }
        }

        /// <summary>見つからないテクスチャ（ストックの時点で元の画像が無かったもの）は、つながっていないものとして扱う。
        /// 「ノーマルを使う」「発光」などを画像無しでオンにしない。オパシティは画像があるとき値が 0 のことがある（画像で上書き）ので、不透明（1）にする</summary>
        internal static int DropMissingTextures(Dictionary<string, object> mats, string stockDir)
        {
            int n = 0;
            foreach (var cm in mats.Values.OfType<Dictionary<string, object>>())
                foreach (var kv in cm.ToList())
                {
                    if (!(kv.Value is Dictionary<string, object> p)) continue;
                    var t = D(p, "tex");
                    if (t == null || !(t.TryGetValue("file", out var fo) && fo is string f && f.Length > 0)) continue;
                    if (FilesExist(f, stockDir)) continue;
                    p.Remove("tex"); p["_missing"] = f; n++;
                    // つながっていたときの値は意味が無い（DCC の既定値のまま）ことが多いので、目立たない値にする
                    if (kv.Key == "opacity") p["value"] = 1.0;                                                     // 不透明
                    else if (kv.Key == "base_color") p["value"] = new List<object> { 1.0, 1.0, 1.0 };              // 白（今までと同じ）
                    else if (kv.Key == "emission_color") p["value"] = new List<object> { 0.0, 0.0, 0.0 };          // 光らない
                }
            return n;
        }

        static bool FilesExist(string file, string dir)
        {
            var fp = file.Replace("<UDIM>", "@UDIM@");
            string abs;
            try { abs = Path.IsPathRooted(fp) ? fp : Path.GetFullPath(Path.Combine(dir, fp)); }
            catch { return false; }
            if (!fp.Contains("@UDIM@")) return File.Exists(abs);
            var d = Path.GetDirectoryName(abs);
            return Directory.Exists(d) && Directory.GetFiles(d, Path.GetFileName(abs).Replace("@UDIM@", "????")).Length > 0;
        }

        internal static Dictionary<string, object> Dict(object o, string k) => D(o, k);
    }

    /// <summary>マテリアルのストック（kind = "material"）を Unity で使う</summary>
    public static class MaterialStock
    {
        const string AssetRoot = "Assets/StockPasteUSD";
        const string LabelPrefix = "spu_stock:";

        // 各ツールの既定のマテリアル名（照合キー）。Python の core.DEFAULT_MATERIAL_KEYS ＋ Unity の既定マテリアル
        static readonly HashSet<string> DefaultKeys = new HashSet<string> {
            "lambert1", "initialshadinggroup", "openpbrshader1", "standardsurface1", "defaultmaterial",
            "material", "none", "default", "physicalmaterial", "01default", "02default",
            "lit", "newmaterial", "defaultdiffuse", "standard" };

        /// <summary>テスト・自動化用: 対応の分からないスロットに割り当てるマテリアルを選ぶ関数（戻り値: キー、null = 割り当てない）。
        /// 未設定ならダイアログ（バッチモードでは最初のマテリアル）</summary>
        public static Func<IList<string>, IList<string>, string> AskOverride;

        internal static bool IsMaterialStock(Meta m) => m != null && m.kind == "material";

        // ---------------- ストックの読み込み ----------------
        class StockData
        {
            public Meta meta; public string dir;
            public Dictionary<string, Dictionary<string, object>> mats = new Dictionary<string, Dictionary<string, object>>();   // 照合キー → 共通マテリアル
            public Dictionary<string, object> raw;
            // 照合キー → 貼ったときの共通マテリアル v2（作った .mat に覚え、書き出しで Unity が表現できない値を戻す。Codex 通し点検 1219 No.1）
            public Dictionary<string, Dictionary<string, object>> origins = new Dictionary<string, Dictionary<string, object>>();
            public Dictionary<string, List<string>> hints = new Dictionary<string, List<string>>();
            public string Name(string key) => mats[key].TryGetValue("name", out var n) && n is string s && s.Length > 0 ? s : key;
        }

        /// ストックの materials.json と使うテクスチャをプロジェクト（Assets/StockPasteUSD/stocks/<id>）へコピーして読む
        static StockData Load(Meta m)
        {
            var src = Core.StockDir(m);       // 一覧を読んだ場所（Core.Paste と同じ。自動レビュー 2026-12-19 No.4）
            var stockRoot = Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(src)));
            var jp = Path.Combine(src, "materials.json");
            if (!File.Exists(jp)) { Debug.LogError("[StockPasteUSD] materials.json がありません: " + src); return null; }
            var dst = AssetRoot + "/stocks/" + m.id;
            Directory.CreateDirectory(dst);
            foreach (var f in new[] { "materials.json", "meta.json", "thumb.png" })
                if (File.Exists(Path.Combine(src, f))) File.Copy(Path.Combine(src, f), Path.Combine(dst, f), true);
            if (!Core.CopyUsedTextures(src, dst))
                foreach (var h in m.tex_dirs ?? new string[0])
                {
                    var t = Path.Combine(stockRoot, "texcache", h);
                    if (Directory.Exists(t)) Core.CopyDir(t, Path.Combine(AssetRoot, "texcache", h));
                }
            var tx = Path.Combine(src, "textures");
            if (Directory.Exists(tx)) Core.CopyDir(tx, Path.Combine(dst, "textures"));
            AssetDatabase.Refresh();

            var sd = new StockData { meta = m, dir = dst };
            try
            {
                var root = MaterialBuilder.ParseJson(File.ReadAllText(Path.Combine(dst, "materials.json")));
                // 共通言語 v2 があればそれから（Unity の母語層が natives に残っていれば native に戻す。MaterialBuilder.Apply と同じ）
                var v2 = MaterialBuilder.Dict(root, "materials_v2");
                var src0 = v2 != null && v2.Count > 0 ? v2 : MaterialBuilder.Dict(root, "materials");
                if (src0 != null)
                {
                    sd.raw = new Dictionary<string, object>();
                    foreach (var kv in src0)
                        if (kv.Value is Dictionary<string, object> d)
                        {
                            sd.origins[MaterialBuilder.MKey(kv.Key)] = MatLang.Upgrade(d);
                            sd.raw[kv.Key] = MatLang.ToV1(MatLang.NativeFor(MatLang.Upgrade(d), "unity"));
                        }
                }
            }
            catch (Exception e) { Debug.LogError("[StockPasteUSD] materials.json を読めません: " + e.Message); return null; }
            if (sd.raw == null || sd.raw.Count == 0) { Debug.LogError("[StockPasteUSD] このストックにはマテリアルがありません: " + m.name); return null; }
            MaterialBuilder.FallbackToSource(sd.raw, dst);
            int miss = MaterialBuilder.DropMissingTextures(sd.raw, dst);
            if (miss > 0) Debug.LogWarning("[StockPasteUSD] 見つからないテクスチャ " + miss + " 個は、無いものとして組みます");
            foreach (var kv in sd.raw)
                if (kv.Value is Dictionary<string, object> cm)
                {
                    if (!cm.ContainsKey("name")) cm["name"] = kv.Key;
                    sd.mats[MaterialBuilder.MKey(kv.Key)] = cm;
                }
            MaterialBuilder.UniqueFileNames(sd.mats);   // 同じ名前で中身の違うマテリアルは別の .mat に
            // mesh_hints（{マテリアル名: [メッシュ名]}）は meta.json から
            try
            {
                var mj = MaterialBuilder.ParseJson(File.ReadAllText(Path.Combine(src, "meta.json")));
                var hints = MaterialBuilder.Dict(mj, "mesh_hints");
                if (hints != null)
                    foreach (var kv in hints)
                        sd.hints[kv.Key] = (kv.Value as List<object> ?? new List<object>()).OfType<string>().ToList();
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] meta.json の mesh_hints を読めません: " + e.Message); }
            return sd;
        }

        // ---------------- 割り当て先 ----------------
        internal class Target
        {
            public Renderer renderer; public int slot;
            public List<string> materials = new List<string>();
            public List<string> objects = new List<string>();
            public string Label => renderer.name + (slot > 0 ? "[" + slot + "]" : "");
        }

        static Mesh MeshOf(Renderer r) =>
            r is SkinnedMeshRenderer s ? s.sharedMesh : r.GetComponent<MeshFilter>() is MeshFilter mf ? mf.sharedMesh : null;

        static string StripTile(string n) => Regex.Replace(n ?? "", @"_1\d{3}$", "");          // 前に割り当てた UDIM のマテリアル（名前_1001）

        internal static List<Target> CollectTargets(IEnumerable<GameObject> selection)
        {
            var res = new List<Target>();
            var seen = new HashSet<Renderer>();
            foreach (var go in selection)
            {
                if (go == null) continue;
                foreach (var r in go.GetComponentsInChildren<Renderer>(true))
                {
                    if (!(r is MeshRenderer || r is SkinnedMeshRenderer) || !seen.Add(r)) continue;
                    var mesh = MeshOf(r);
                    if (mesh == null) continue;
                    var mats = r.sharedMaterials;
                    int n = Math.Max(1, mesh.subMeshCount);
                    var objs = new List<string> { r.name };
                    var mn = Regex.Replace(mesh.name, @"(_UDIM)+$", "");
                    mn = Regex.Replace(mn, @"\s+Instance$", "");
                    if (mn.Length > 0 && mn != r.name) objs.Add(mn);
                    for (int s = 0; s < n; s++)
                    {
                        var t = new Target { renderer = r, slot = s, objects = objs };
                        if (s < mats.Length && mats[s] != null) t.materials.Add(StripTile(mats[s].name));
                        res.Add(t);
                    }
                }
            }
            return res;
        }

        static string Last(string n)
        {
            n = n ?? "";
            n = n.Substring(n.LastIndexOf('|') + 1);
            return n.Substring(n.LastIndexOf(':') + 1);
        }

        /// <summary>core.match_material_targets と同じ規則で、割り当て先 → ストックのマテリアル（照合キー）を決める</summary>
        internal static void Match(List<Target> targets, ICollection<string> matKeys, Dictionary<string, List<string>> hints,
                                   out List<(Target t, string key)> plan, out List<Target> unmatched)
        {
            var byMesh = new Dictionary<string, string>(); var many = new HashSet<string>();
            foreach (var kv in hints ?? new Dictionary<string, List<string>>())
                foreach (var m in kv.Value)
                {
                    var k = MaterialBuilder.MKey(Last(m));
                    var v = MaterialBuilder.MKey(kv.Key);
                    if (byMesh.TryGetValue(k, out var prev) && prev != v) many.Add(k);   // 複数のテクスチャセットにまたがるメッシュは名前だけでは決めない
                    byMesh[k] = v;
                }
            foreach (var k in many) byMesh.Remove(k);
            string single = matKeys.Count == 1 ? matKeys.First() : null;
            plan = new List<(Target, string)>(); unmatched = new List<Target>();
            foreach (var t in targets)
            {
                string key = null, fallback = null;
                foreach (var nm in t.materials)
                {
                    var k = MaterialBuilder.MKey(nm.Substring(nm.LastIndexOf(':') + 1));
                    if (!matKeys.Contains(k)) continue;
                    if (DefaultKeys.Contains(k)) fallback = fallback ?? k;   // 既定の名前は、メッシュ名で決まらないときだけ使う
                    else { key = k; break; }
                }
                if (key == null)
                    foreach (var nm in t.objects)
                        if (byMesh.TryGetValue(MaterialBuilder.MKey(Last(nm)), out var k) && matKeys.Contains(k)) { key = k; break; }
                if (key == null) key = fallback ?? single;
                if (key == null) unmatched.Add(t); else plan.Add((t, key));
            }
        }

        // ---------------- 対応の分からないものを聞く ----------------
        class AskWindow : EditorWindow
        {
            string _msg; string[] _items; int _sel; internal int result = -1;
            internal static int Ask(string msg, string[] items)
            {
                var w = CreateInstance<AskWindow>();
                w._msg = msg; w._items = items; w.titleContent = new GUIContent("Stock Paste USD");
                w.minSize = w.maxSize = new Vector2(420, 150);
                w.ShowModalUtility();
                return w.result;
            }
            void OnGUI()
            {
                EditorGUILayout.LabelField(_msg, EditorStyles.wordWrappedLabel);
                GUILayout.Space(6);
                _sel = EditorGUILayout.Popup("マテリアル", _sel, _items);
                GUILayout.FlexibleSpace();
                EditorGUILayout.BeginHorizontal();
                GUILayout.FlexibleSpace();
                if (GUILayout.Button("割り当てる", GUILayout.Width(100))) { result = _sel; Close(); }
                if (GUILayout.Button("割り当てない", GUILayout.Width(100))) { result = -1; Close(); }
                EditorGUILayout.EndHorizontal();
            }
        }

        static string AskMaterial(StockData sd, List<Target> unmatched)
        {
            var keys = sd.mats.Keys.OrderBy(k => sd.Name(k)).ToList();
            var objs = unmatched.Select(t => t.Label).Distinct().ToList();
            if (AskOverride != null) return AskOverride(keys, objs);
            if (Application.isBatchMode)
            {
                Debug.Log("[StockPasteUSD] 対応の分からないスロット " + unmatched.Count + " 個に「" + sd.Name(keys[0]) + "」を割り当てます");
                return keys[0];
            }
            var msg = "どのマテリアルか分からないオブジェクトがあります（" + objs.Count + " 個: " +
                      string.Join(", ", objs.Take(4)) + (objs.Count > 4 ? " ほか" : "") + "）。\n割り当てるマテリアル:";
            int i = AskWindow.Ask(msg, keys.Select(sd.Name).ToArray());
            return i >= 0 && i < keys.Count ? keys[i] : null;
        }

        // ---------------- マテリアルを作る（作ってあれば使う） ----------------
        class Builder
        {
            readonly StockData sd; readonly bool character; readonly string outDir;
            readonly Dictionary<string, Material> cache = new Dictionary<string, Material>();
            public readonly List<Material> created = new List<Material>(), reused = new List<Material>();
            public Builder(StockData sd, bool character)
            {
                this.sd = sd; this.character = character;
                outDir = sd.dir + "/Materials";
                Directory.CreateDirectory(outDir);
                MaterialBuilder.PrefetchForStock(sd.raw, sd.dir);
            }
            public Material Get(string key, string tile)
            {
                var ck = key + "|" + tile;
                if (cache.TryGetValue(ck, out var m)) return m;
                var cm = sd.mats[key];
                var label = LabelPrefix + sd.meta.id + "/" + key + (tile != null ? "/" + tile : "");
                var kindLabel = "spu_kind:" + MaterialBuilder.KindLabel(character);
                var path = outDir + "/" + MaterialBuilder.FileNameFor(cm, tile) + ".mat";
                var ex = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (ex != null && ex.shader != null && ex.shader.isSupported)
                {
                    var labels = AssetDatabase.GetLabels(ex);
                    if (labels.Contains(label) && labels.Contains(kindLabel)) { reused.Add(ex); return cache[ck] = ex; }
                }
                m = MaterialBuilder.BuildForStock(cm, sd.dir, outDir, tile, character);
                if (m != null)
                {
                    // 新しく作ったものだけ記録する（作ってあったものを使うときは、利用者が変えた値を「貼った直後」にしない）
                    if (sd.origins.TryGetValue(key, out var org)) MaterialBuilder.RememberOriginTile(m, org, outDir, tile);
                    AssetDatabase.SetLabels(m, new[] { label, kindLabel });
                    created.Add(m);
                }
                return cache[ck] = m;
            }
        }

        // ---------------- UDIM: 使っているタイルごとに三角形を分ける ----------------
        static SortedDictionary<int, List<int>> TrianglesByTile(Mesh mesh, int sub, Vector2[] uv)
        {
            var groups = new SortedDictionary<int, List<int>>();
            var t = mesh.GetTriangles(sub);
            bool hasUv = uv != null && uv.Length == mesh.vertexCount && uv.Length > 0;
            for (int i = 0; i + 2 < t.Length; i += 3)
            {
                int tile = 1001;
                if (hasUv)
                {
                    var c = (uv[t[i]] + uv[t[i + 1]] + uv[t[i + 2]]) / 3f;
                    tile = 1001 + Mathf.Clamp(Mathf.FloorToInt(c.x), 0, 9) + 10 * Mathf.Max(0, Mathf.FloorToInt(c.y));
                }
                if (!groups.TryGetValue(tile, out var l)) groups[tile] = l = new List<int>();
                l.Add(t[i]); l.Add(t[i + 1]); l.Add(t[i + 2]);
            }
            return groups;
        }

        // ---------------- 割り当て ----------------
        /// <summary>選んだオブジェクト（子の Renderer を含む）に割り当てる。戻り値: 割り当てたスロットの数（-1 = 失敗）</summary>
        internal static int AssignToSelection(Meta m) => Assign(m, Selection.gameObjects);

        internal static int Assign(Meta m, IEnumerable<GameObject> objects)
        {
            var targets = CollectTargets(objects ?? new GameObject[0]);
            if (targets.Count == 0)
            {
                var msg = "マテリアルを割り当てるオブジェクト（Renderer のあるもの）をヒエラルキーで選んでください（割り当てずに作るだけなら「作るだけ」）";
                Debug.LogError("[StockPasteUSD] " + msg);
                if (!Application.isBatchMode) EditorUtility.DisplayDialog("Stock Paste USD", msg, "OK");
                return -1;
            }
            var sd = Load(m);
            if (sd == null) return -1;
            var t0 = DateTime.Now;
            Match(targets, sd.mats.Keys, sd.hints, out var plan, out var unmatched);
            if (unmatched.Count > 0)
            {
                var k = AskMaterial(sd, unmatched);
                if (k != null) plan.AddRange(unmatched.Select(t => (t, k)));
            }
            if (plan.Count == 0) { Debug.Log("[StockPasteUSD] 割り当てるものがありません"); return 0; }

            bool character = plan.Any(p => p.t.renderer is SkinnedMeshRenderer s && s.bones != null && s.bones.Length > 0);
            var builder = new Builder(sd, character);
            Undo.IncrementCurrentGroup();
            int group = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Stock Paste USD: マテリアルを割り当て（" + m.name + "）");
            int done = 0, newMeshes = 0;
            var meshDir = sd.dir + "/Meshes";
            var splitCache = new Dictionary<(Mesh, string), Mesh>();
            try
            {
                foreach (var g in plan.GroupBy(p => p.t.renderer))
                {
                    var r = g.Key;
                    var mesh = MeshOf(r);
                    int nSub = Math.Max(1, mesh.subMeshCount);
                    var bySlot = g.ToDictionary(p => p.t.slot, p => p.key);
                    var cur = r.sharedMaterials;
                    // スロットごと: そのまま 1 つのマテリアルか、UDIM のタイルごとに分けるか
                    var uv = mesh.uv;
                    var perSlot = new List<(string key, List<(string tile, int[] tris)> parts)>();
                    bool needSplit = false;
                    for (int s = 0; s < nSub; s++)
                    {
                        string key = bySlot.TryGetValue(s, out var kk) ? kk : null;
                        List<(string, int[])> parts = null;
                        if (key != null && MaterialBuilder.UsesUdim(sd.mats[key]) && s < mesh.subMeshCount && mesh.GetTopology(s) == MeshTopology.Triangles)
                        {
                            var groups = TrianglesByTile(mesh, s, uv);
                            parts = groups.Select(x => (x.Key.ToString(), x.Value.ToArray())).ToList();
                            if (parts.Count == 0) parts.Add(("1001", mesh.GetTriangles(s)));
                            if (parts.Count > 1) needSplit = true;
                        }
                        perSlot.Add((key, parts));
                    }
                    Undo.RecordObject(r, "Stock Paste USD");
                    var newMats = new List<Material>();
                    if (needSplit)
                    {
                        // 分けたメッシュを新しいアセットとして作る（元のメッシュは変えない）。同じメッシュ・同じ分け方なら使い回す
                        var sig = (mesh, string.Join(",", perSlot.Select(p => p.key + ":" + (p.parts != null ? string.Join("+", p.parts.Select(x => x.tile)) : "-"))));
                        var subTris = new List<int[]>();
                        for (int s = 0; s < nSub; s++)
                        {
                            var (key, parts) = perSlot[s];
                            if (parts != null)
                                foreach (var (tile, tris) in parts) { subTris.Add(tris); newMats.Add(builder.Get(key, tile)); }
                            else
                            {
                                subTris.Add(s < mesh.subMeshCount ? mesh.GetTriangles(s) : new int[0]);
                                newMats.Add(key != null ? builder.Get(key, null) : s < cur.Length ? cur[s] : null);
                            }
                        }
                        if (!splitCache.TryGetValue(sig, out var m2))
                        {
                            m2 = UnityEngine.Object.Instantiate(mesh);
                            m2.name = Regex.Replace(mesh.name, @"(_UDIM)+$", "") + "_UDIM";
                            m2.subMeshCount = subTris.Count;
                            for (int i = 0; i < subTris.Count; i++) m2.SetTriangles(subTris[i], i, false);
                            m2.RecalculateBounds();
                            Directory.CreateDirectory(meshDir);
                            var mp = AssetDatabase.GenerateUniqueAssetPath(meshDir + "/" + MaterialBuilder.SafeName(m2.name) + ".asset");
                            AssetDatabase.CreateAsset(m2, mp);
                            splitCache[sig] = m2; newMeshes++;
                        }
                        if (r is SkinnedMeshRenderer smr) { Undo.RecordObject(smr, "Stock Paste USD"); smr.sharedMesh = m2; }
                        else { var mf = r.GetComponent<MeshFilter>(); Undo.RecordObject(mf, "Stock Paste USD"); mf.sharedMesh = m2; }
                    }
                    else
                    {
                        for (int s = 0; s < Math.Max(nSub, cur.Length); s++)
                        {
                            string key = null; List<(string tile, int[] tris)> parts = null;
                            if (s < perSlot.Count) (key, parts) = perSlot[s];
                            if (key == null) { newMats.Add(s < cur.Length ? cur[s] : null); continue; }
                            newMats.Add(builder.Get(key, parts != null ? parts[0].tile : null));
                        }
                    }
                    r.sharedMaterials = newMats.ToArray();
                    PrefabUtility.RecordPrefabInstancePropertyModifications(r);
                    done += g.Count();
                }
            }
            finally
            {
                AssetDatabase.SaveAssets();
                Undo.CollapseUndoOperations(group);
            }
            Debug.Log("[StockPasteUSD] マテリアルを割り当てました: " + m.name + "（スロット " + done + " 個 / 新しく作ったマテリアル " + builder.created.Count +
                      " 個・作ってあったものを使用 " + builder.reused.Distinct().Count() + " 個" + (newMeshes > 0 ? " / UDIM で分けたメッシュ " + newMeshes + " 個" : "") +
                      " / " + (DateTime.Now - t0).TotalSeconds.ToString("0.0") + "s）");
            return done;
        }

        /// <summary>割り当てずにマテリアルだけを作る（UDIM はテクスチャのあるタイルごと）。戻り値: 作った（作ってあった）マテリアル</summary>
        internal static List<Material> CreateOnly(Meta m)
        {
            var res = new List<Material>();
            var sd = Load(m);
            if (sd == null) return res;
            var builder = new Builder(sd, false);
            foreach (var key in sd.mats.Keys.OrderBy(k => sd.Name(k)))
            {
                var cm = sd.mats[key];
                if (MaterialBuilder.UsesUdim(cm))
                {
                    var tiles = MaterialBuilder.TilesOnDisk(cm, sd.dir);
                    if (tiles.Count == 0) tiles.Add("1001");
                    foreach (var t in tiles) { var mm = builder.Get(key, t); if (mm) res.Add(mm); }
                }
                else { var mm = builder.Get(key, null); if (mm) res.Add(mm); }
            }
            AssetDatabase.SaveAssets();
            if (res.Count > 0 && !Application.isBatchMode)
            {
                Selection.objects = res.ToArray();
                EditorGUIUtility.PingObject(res[0]);
            }
            Debug.Log("[StockPasteUSD] マテリアルを作りました: " + m.name + "（" + res.Count + " 個 / うち作ってあったもの " + builder.reused.Count + " 個）→ " + sd.dir + "/Materials");
            return res;
        }

        // スクリプト・テストから使う入り口（ストックの id で指定）
        public static int AssignById(string stockId, GameObject[] objects)
        {
            var m = Core.List().FirstOrDefault(x => x.id == stockId);
            if (m == null) { Debug.LogError("[StockPasteUSD] ストックが見つかりません: " + stockId); return -1; }
            return Assign(m, objects);
        }

        public static List<Material> CreateOnlyById(string stockId)
        {
            var m = Core.List().FirstOrDefault(x => x.id == stockId);
            if (m == null) { Debug.LogError("[StockPasteUSD] ストックが見つかりません: " + stockId); return new List<Material>(); }
            return CreateOnly(m);
        }

        /// <summary>ペースト（他のツールから届いたときも）: 選択があれば割り当て、無ければ作るだけ</summary>
        internal static GameObject Paste(Meta m)
        {
            if (CollectTargets(Selection.gameObjects).Count > 0) AssignToSelection(m);
            else CreateOnly(m);
            return Selection.activeGameObject;
        }
    }
}
#endif
