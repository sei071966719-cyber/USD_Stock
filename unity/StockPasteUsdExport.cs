// Stock Paste USD - Unity Editor 用（ストック = 選択したオブジェクトを USD に書き出す）
// 置き場所: <プロジェクト>/Assets/Editor/StockPasteUSD/StockPasteUsdExport.cs
// USD（テキスト形式 .usda）を自前で書くので、追加のパッケージは不要です。
//   * Unity は左手系 Y-up なので、Z を反転して右手系の USD にします（面の向きも合わせて反転）
//   * マテリアルは UsdPreviewSurface と、Stock Paste USD 共通のマテリアル情報（stockPaste:material）の両方を書きます
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace StockPasteUsd
{
    public static class Exporter
    {
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
        static string F(float v) => v.ToString("R", Inv);
        static string F(double v) => v.ToString("R", Inv);

        static string Safe(string name, HashSet<string> used)
        {
            var sb = new StringBuilder();
            // 全角（日本語など）は元に戻せる形（__U + 16 進 4 桁）にする。Unity で貼り直すと元の名前に戻る
            foreach (var c in name ?? "") sb.Append(c >= 128 ? UsdNames.Encode(c.ToString()) : (char.IsLetterOrDigit(c) || c == '_') ? c.ToString() : "_");
            var s = sb.Length == 0 || char.IsDigit(sb[0]) ? "_" + sb : sb.ToString();
            var baseName = s; int i = 1;
            while (used != null && used.Contains(s)) s = baseName + "_" + (i++);
            used?.Add(s);
            return s;
        }

        static string Esc(string s) => (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"");

        static string _texDir;      // 書き出し中のストックの textures フォルダ
        static bool _relOnly;       // コピーせずに、書き出したときと同じ形のパス（./textures/<フォルダのハッシュ>/名前）を返す（貼った直後の記録用）

        /// <summary>貼った直後の記録（built）。画像のパスは書き出しと同じ形にする（書き出しの値と比べて「変えたか」を見るため）</summary>
        /// <summary>tile = UDIM のタイルごとの .mat のタイル番号。書き出しと同じく画像の名前のタイル番号を &lt;UDIM&gt; に戻した形で記録する
        /// （書き出しはタイル別の .mat を 1 つにまとめて &lt;UDIM&gt; で書くので、記録も同じ形でないと「変えた」と見なされる）</summary>
        internal static Dictionary<string, object> DescribeForRecord(Material m, string tile = null)
        {
            var keep = _texDir; var keepTile = _tile; _texDir = null; _relOnly = true; _tile = tile;
            try { return Describe(m, m.name, false); }
            finally { _relOnly = false; _texDir = keep; _tile = keepTile; }
        }

        /// <summary>貼ったときの記録から持ち越した画像（Unity が表現できない値・元のソフトの母語層の画像）を、新しいストックの textures に入れ直す。
        /// 元のストックのキャッシュ（../../texcache/...）を指したままだと、元のストックを消してキャッシュが片付くと見つからなくなる（自動点検 1209 No.2）。
        /// srcDir = 貼ったストック（プロジェクト内のコピー）のフォルダ</summary>
        /// <summary>貼ったストックのフォルダ。記録はプロジェクトからの相対（新しい記録）か絶対（前の記録）。
        /// 絶対のフォルダが無い（プロジェクトを移した）ときは、今の .mat の場所（&lt;ストック&gt;/Materials/x.mat）から戻す（自動点検 1248 No.2）</summary>
        static string OriginDir(string dir, Material m)
        {
            var projRoot = Path.GetFullPath(Application.dataPath + "/..");
            if (!string.IsNullOrEmpty(dir))
            {
                var p = Path.IsPathRooted(dir) ? dir : Path.Combine(projRoot, dir);
                if (Directory.Exists(p)) return Path.GetFullPath(p);
            }
            var a = AssetDatabase.GetAssetPath(m);
            if (string.IsNullOrEmpty(a)) return null;
            var guess = Path.GetDirectoryName(Path.GetDirectoryName(Path.GetFullPath(Path.Combine(projRoot, a))));
            return guess != null && File.Exists(Path.Combine(guess, "materials.json")) ? guess : null;
        }

        static void Rebundle(object o, string srcDir)
        {
            if (_texDir == null) return;
            if (o is List<object> l) { foreach (var x in l) Rebundle(x, srcDir); return; }
            if (!(o is Dictionary<string, object> d)) return;
            // 共通マテリアルの画像（{"file", "cs" / "ch"}）
            if (d.TryGetValue("file", out var fo) && fo is string f && (d.ContainsKey("cs") || d.ContainsKey("ch")))
            {
                // キャッシュ（file）が無ければ、貼ったときと同じく元の画像（src）を入れる（自動点検 1248 No.3）
                var p = BundleSrc(f, srcDir) ?? (d.TryGetValue("src", out var so) && so is string s && s != f ? BundleSrc(s, srcDir) : null);
                if (p != null) d["file"] = p;
            }
            // 母語層の画像（{"path", "bundled"}）
            if (d.TryGetValue("bundled", out var bo) && bo is string b)
            {
                var p = BundleSrc(b, srcDir) ?? (d.TryGetValue("path", out var po) && po is string pp ? BundleSrc(pp, srcDir) : null);
                if (p != null) d["bundled"] = p;
            }
            foreach (var v in d.Values.ToList()) if (v is Dictionary<string, object> || v is List<object>) Rebundle(v, srcDir);
        }

        /// <summary>f（ストックからの相対か絶対。&lt;UDIM&gt; も）を探して新しいストックの textures にコピーし、新しいパスを返す。見つからなければ null（元のまま）。
        /// "./textures/..."（元のストックに同梱の画像）は、新しいストックに同じ相対パスでコピーする（自動点検 1248 No.1: 前は何もせず、新しいストックに無かった）</summary>
        // パスの関数（Path.IsPathRooted など）は Unity の Mono で "<" を不正な文字として例外にする（UDIM の画像の書き出しで実測）。
        // パスを扱う間は <UDIM> を記号 UdimMark に置き換え、返すときに戻す
        const string UdimMark = "__SPU_UDIM__";
        static string BundleSrc(string f, string srcDir)
        {
            if (string.IsNullOrEmpty(f)) return null;
            return BundleSrcSafe(f.Replace("<UDIM>", UdimMark), srcDir)?.Replace(UdimMark, "<UDIM>");
        }
        static string BundleSrcSafe(string f, string srcDir)
        {
            if (string.IsNullOrEmpty(f)) return null;
            var newStock = Path.GetDirectoryName(_texDir.TrimEnd('\\', '/'));
            string full = null;
            if (f.StartsWith("./textures/"))
            {
                var dst0 = Path.GetFullPath(Path.Combine(newStock, f));
                var name0 = Path.GetFileName(dst0);
                var src0 = srcDir != null ? Path.GetFullPath(Path.Combine(srcDir, f)) : null;
                var sd = src0 != null ? Path.GetDirectoryName(src0) : null;
                if (sd == null || !Directory.Exists(sd))
                    return !name0.Contains(UdimMark) && File.Exists(dst0) ? f : null;   // 元が無い: 新しいストックにあればそれ（同じ書き出しで入れた）
                var re0 = new System.Text.RegularExpressions.Regex("^" + System.Text.RegularExpressions.Regex.Escape(name0).Replace(UdimMark, @"\d{4}") + "$");
                var srcs = Directory.GetFiles(sd).Where(t => re0.IsMatch(Path.GetFileName(t))).ToList();
                if (srcs.Count == 0) return !name0.Contains(UdimMark) && File.Exists(dst0) ? f : null;
                // 同じ相対パスに別の画像がもうある（別のストックの ./textures/abc/base.png など）: 上書きも共有もせず、
                // 元のフォルダごとのハッシュのフォルダに入れる（自動点検 1606 No.1。UDIM はタイル一式で判定）
                var dd = Path.GetDirectoryName(dst0);
                bool clash = srcs.Any(t => File.Exists(Path.Combine(dd, Path.GetFileName(t))) && !SameBytes(t, Path.Combine(dd, Path.GetFileName(t))));
                if (!clash && name0.Contains(UdimMark) && Directory.Exists(dd))
                {
                    // UDIM はタイルの組も同じときだけ共有する（別のストックの 1001 と 1002 が同じフォルダに混ざり、
                    // 片方のマテリアルからもう片方のタイルが見えた。2026-12-19 自動レビュー 1833 No.2）
                    var have = Directory.GetFiles(dd).Select(Path.GetFileName).Where(x => re0.IsMatch(x)).OrderBy(x => x).ToList();
                    var want = srcs.Select(Path.GetFileName).OrderBy(x => x).ToList();
                    clash = have.Count > 0 && !have.SequenceEqual(want);
                }
                if (!clash)
                {
                    Directory.CreateDirectory(dd);
                    foreach (var t in srcs) { var d0 = Path.Combine(dd, Path.GetFileName(t)); if (!File.Exists(d0)) File.Copy(t, d0); }
                    return f;
                }
                full = src0;                                                            // 下の通常の入れ方（textures/<元のフォルダのハッシュ>/）へ
            }
            if (full == null)
            foreach (var c in new[] { Path.IsPathRooted(f) ? f : null, srcDir != null && !Path.IsPathRooted(f) ? Path.Combine(srcDir, f) : null })
            {
                if (c == null) continue;
                var cf = Path.GetFullPath(c);
                // UDIM はタイルが 1 枚でもあるときだけ（フォルダだけあってタイルが無いのに同梱成功にしていた。2026-12-19 自動レビュー 2153 No.4）
                if (File.Exists(cf) || (cf.Contains(UdimMark) && UdimTiles(cf).Count > 0)) { full = cf; break; }
            }
            if (full == null) return null;
            var sub = SubDirOf(Path.GetDirectoryName(full));
            var dir = Path.Combine(_texDir, sub);
            Directory.CreateDirectory(dir);
            var name = Path.GetFileName(full);
            if (name.Contains(UdimMark))
            {
                foreach (var t in UdimTiles(full))
                    if (!File.Exists(Path.Combine(dir, Path.GetFileName(t)))) File.Copy(t, Path.Combine(dir, Path.GetFileName(t)));
            }
            else if (!File.Exists(Path.Combine(dir, name))) File.Copy(full, Path.Combine(dir, name));
            return "./textures/" + sub + "/" + name;
        }
        /// <summary>UdimMark を含むパスに当てはまるタイルの画像（フォルダが無ければ空）</summary>
        static List<string> UdimTiles(string pathWithMark)
        {
            var dir = Path.GetDirectoryName(pathWithMark);
            if (dir == null || !Directory.Exists(dir)) return new List<string>();
            var re = new System.Text.RegularExpressions.Regex("^" + System.Text.RegularExpressions.Regex.Escape(Path.GetFileName(pathWithMark)).Replace(UdimMark, @"\d{4}") + "$");
            return Directory.GetFiles(dir).Where(t => re.IsMatch(Path.GetFileName(t))).ToList();
        }
        static string _tile;        // 書き出し中のマテリアルが UDIM の 1 タイル分なら、そのタイル番号

        /// <summary>"名前_1001" のようなタイル別マテリアルなら (元の名前, タイル番号)</summary>
        static (string, string) TileOf(Material m)
        {
            var mm = System.Text.RegularExpressions.Regex.Match(m.name, @"^(.*)_(1\d{3})$");
            return mm.Success ? (mm.Groups[1].Value, mm.Groups[2].Value) : (m.name, null);
        }

        /// <summary>テクスチャをストックの textures フォルダにコピーし、ストックからの相対パスを返す（別の PC でも見つかるように）</summary>
        static string TexPath(Material m, params string[] props)
        {
            foreach (var p in props)
            {
                if (!m.HasProperty(p)) continue;
                var t = m.GetTexture(p);
                if (t == null) continue;
                var a = AssetDatabase.GetAssetPath(t);
                if (string.IsNullOrEmpty(a) || !File.Exists(a)) continue;
                var full = Path.GetFullPath(a);
                var fname = Path.GetFileName(full);
                // 元のフォルダごとに textures/<フォルダのハッシュ>/ へ分ける（別のフォルダの同じ名前の画像が混ざらない。
                // 外部レビュー 2026-12-17 No.4 で再現）
                var sub = SubDirOf(Path.GetDirectoryName(full));
                var texDir = _texDir == null ? null : Path.Combine(_texDir, sub);
                if (_tile != null)
                {
                    // UDIM タイル別に分かれていたマテリアル: ファイル名のタイル番号を <UDIM> に戻し、全タイルをコピーする
                    var rx = new System.Text.RegularExpressions.Regex(@"(?<=[._])" + _tile + @"(?=[._])");
                    if (rx.IsMatch(fname))
                    {
                        var pat = rx.Replace(fname, "<UDIM>", 1);
                        var re = new System.Text.RegularExpressions.Regex("^" + System.Text.RegularExpressions.Regex.Escape(pat).Replace("<UDIM>", @"\d{4}") + "$");
                        // pat は "<" を含むので Path.Combine を使わない（Mono が不正な文字として例外にする）
                        if (texDir == null) return _relOnly ? "./textures/" + sub + "/" + pat : Path.GetDirectoryName(full).Replace('\\', '/') + "/" + pat;
                        Directory.CreateDirectory(texDir);
                        foreach (var f in Directory.GetFiles(Path.GetDirectoryName(full)))
                        {
                            var n = Path.GetFileName(f);
                            if (re.IsMatch(n) && !File.Exists(Path.Combine(texDir, n))) File.Copy(f, Path.Combine(texDir, n));
                        }
                        return "./textures/" + sub + "/" + pat;
                    }
                }
                if (texDir == null) return _relOnly ? "./textures/" + sub + "/" + fname : full.Replace('\\', '/');
                Directory.CreateDirectory(texDir);
                var dst = Path.Combine(texDir, fname);
                if (!File.Exists(dst)) File.Copy(full, dst);
                return "./textures/" + sub + "/" + fname;
            }
            return null;
        }

        static bool SameBytes(string a, string b)
        {
            var fa = new FileInfo(a); var fb = new FileInfo(b);
            if (fa.Length != fb.Length) return false;
            using (var sa = File.OpenRead(a)) using (var sb = File.OpenRead(b))
            {
                var x = new byte[1 << 16]; var y = new byte[1 << 16];
                int n;
                while ((n = sa.Read(x, 0, x.Length)) > 0)
                {
                    int m = 0;
                    while (m < n) { int k = sb.Read(y, m, n - m); if (k <= 0) return false; m += k; }
                    for (int i = 0; i < n; i++) if (x[i] != y[i]) return false;
                }
            }
            return true;
        }

        static string SubDirOf(string dir)
        {
            using (var md5 = System.Security.Cryptography.MD5.Create())
            {
                var b = md5.ComputeHash(System.Text.Encoding.UTF8.GetBytes(Path.GetFullPath(dir).ToLowerInvariant()));
                return BitConverter.ToString(b, 0, 5).Replace("-", "").ToLowerInvariant();
            }
        }

        static string Cs(Material m, string prop)
        {
            if (!m.HasProperty(prop)) return "srgb_texture";
            var t = m.GetTexture(prop);
            var imp = t != null ? AssetImporter.GetAtPath(AssetDatabase.GetAssetPath(t)) as TextureImporter : null;
            return imp != null && !imp.sRGBTexture ? "raw" : "srgb_texture";
        }

        static float Float(Material m, float def, params string[] props)
        {
            foreach (var p in props) if (m.HasProperty(p)) return m.GetFloat(p);
            return def;
        }

        /// <summary>発光の色（リニア）。[HDR] の色プロパティは値がリニアのまま入っている（StockPasteUsdMaterials.SetEmissive と対）</summary>
        static Color EmissiveLinear(Material m, string p)
        {
            var c = m.GetColor(p);
            try
            {
                int i = m.shader.FindPropertyIndex(p);
                if (i >= 0 && (m.shader.GetPropertyFlags(i) & UnityEngine.Rendering.ShaderPropertyFlags.HDR) != 0) return c;
            }
            catch { }
            return c.linear;
        }

        /// <summary>Unity のマテリアルから読み取った値（書き出しの UsdPreviewSurface と共通マテリアルの両方で使う）</summary>
        class Look
        {
            public Color c, emi; public float metal, rough, nrmScale; public bool emission, transparent;
            public string baseTex, baseCs, nrmTex, metalTex, smoothTex, smoothCh, emiTex;
        }

        static Look ReadLook(Material m)
        {
            var L = new Look();
            Color c = Color.white;
            foreach (var p in new[] { "_BaseColor", "_Color" }) if (m.HasProperty(p)) { c = m.GetColor(p); break; }
            c = c.linear;                                   // Unity の色は sRGB。USD / 共通マテリアルはリニア
            // lilToon: 反射・ノーマル・発光は _Use* のスイッチで有効になる
            bool lil = m.HasProperty("_UseReflection") || (m.shader != null && m.shader.name.Contains("lilToon"));
            bool reflect = !lil || Float(m, 0f, "_UseReflection") > 0.5f;
            float metal = reflect ? Float(m, 0f, "_Metallic") : 0f;
            // 反射なしのトゥーンは、他のツールではつやの無い面（ラフネス 1）として渡す
            float smooth = reflect ? Float(m, 0.5f, "_Smoothness", "_Glossiness") : 0f;
            float rough = 1f - smooth;
            string baseTex = TexPath(m, "_BaseMap", "_MainTex", "_BaseColorMap");
            string baseCs = Cs(m, m.HasProperty("_BaseMap") ? "_BaseMap" : m.HasProperty("_MainTex") ? "_MainTex" : "_BaseColorMap");
            bool useNormal = !m.HasProperty("_UseBumpMap") || Float(m, 1f, "_UseBumpMap") > 0.5f;
            string nrmTex = useNormal ? TexPath(m, "_BumpMap", "_NormalMap") : null;
            float nrmScale = Float(m, 1f, "_BumpScale", "_NormalScale");
            string metalTex = reflect ? TexPath(m, "_MetallicGlossMap", "_MaskMap") : null;
            // スムースネスの場所: メタリックマップの A（既定）か、ベースマップの A。lilToon は専用の _SmoothnessTex（R）
            bool smoothFromBase = m.HasProperty("_SmoothnessTextureChannel") && m.GetFloat("_SmoothnessTextureChannel") > 0.5f;
            string smoothTex = lil ? (reflect ? TexPath(m, "_SmoothnessTex") : null) : smoothFromBase ? baseTex : metalTex;
            string smoothCh = lil ? "r" : "a";
            bool emission = m.HasProperty("_UseEmission") ? Float(m, 0f, "_UseEmission") > 0.5f : m.IsKeywordEnabled("_EMISSION");
            Color emi = emission && m.HasProperty("_EmissionColor") ? EmissiveLinear(m, "_EmissionColor") : Color.black;
            if (emission && emi.maxColorComponent <= 0f) emission = false;
            string emiTex = emission ? TexPath(m, "_EmissionMap") : null;
            bool transparent = m.HasProperty("_Surface") ? m.GetFloat("_Surface") > 0.5f
                             : m.HasProperty("_TransparentMode") ? m.GetFloat("_TransparentMode") >= 1f
                             : lil ? m.shader.name.Contains("Transparent") || m.shader.name.Contains("Cutout")
                             : (m.HasProperty("_Mode") && m.GetFloat("_Mode") >= 2f);
            L.c = c; L.emi = emi; L.metal = metal; L.rough = rough; L.nrmScale = nrmScale; L.emission = emission; L.transparent = transparent;
            L.baseTex = baseTex; L.baseCs = baseCs; L.nrmTex = nrmTex; L.metalTex = metalTex; L.smoothTex = smoothTex; L.smoothCh = smoothCh; L.emiTex = emiTex;
            return L;
        }

        static List<object> L3(Color c) => new List<object> { (double)c.r, (double)c.g, (double)c.b };
        static Dictionary<string, object> Tx(string file, string cs, string ch, bool invert = false)
        {
            var t = new Dictionary<string, object> { { "file", file }, { "cs", cs }, { "ch", ch } };
            if (invert) t["invert"] = true;
            return t;
        }

        /// <summary>Unity のマテリアル → 共通マテリアル v2（Unity が持てる値だけ。withNative なら母語層 = 全設定も）。
        /// 貼った直後の記録（built）にも使う（MaterialBuilder.RememberOrigin）</summary>
        internal static Dictionary<string, object> Describe(Material m, string name, bool withNative)
        {
            var L = ReadLook(m);
            var cm = new Dictionary<string, object> { { "schema", (double)MatLang.Schema }, { "units", new Dictionary<string, object> { { "length", "cm" }, { "thin_film", "um" }, { "luminance", "nit" } } },
                                                      { "name", name }, { "model", "unity" } };
            var bc = new Dictionary<string, object> { { "value", L3(L.c) } };
            if (L.baseTex != null) bc["tex"] = Tx(L.baseTex, L.baseCs, "rgb");
            cm["base_color"] = bc;
            var mt = new Dictionary<string, object> { { "value", (double)L.metal } };
            if (L.metalTex != null) mt["tex"] = Tx(L.metalTex, "raw", "r");
            cm["base_metalness"] = mt;
            var rg = new Dictionary<string, object> { { "value", (double)L.rough } };
            // Unity はスムースネス（= 1 - ラフネス）をテクスチャの A に持つので、反転して渡す
            if (L.smoothTex != null) rg["tex"] = Tx(L.smoothTex, "raw", L.smoothCh, true);
            cm["specular_roughness"] = rg;
            if (L.nrmTex != null)
                cm["geometry_normal"] = new Dictionary<string, object> { { "tex", Tx(L.nrmTex, "raw", "rgb") }, { "strength", (double)L.nrmScale }, { "flip_y", false } };
            if (L.emission)
            {
                // Unity の発光色（リニア）は「強さ 1 × 色」= 1000 nits × 色（共通言語の基準 display_nits_per_unit）
                cm["emission_luminance"] = new Dictionary<string, object> { { "value", MatLang.NitsPerUnit } };
                var ec = new Dictionary<string, object> { { "value", L3(L.emi) } };
                if (L.emiTex != null) ec["tex"] = Tx(L.emiTex, "srgb_texture", "rgb");
                cm["emission_color"] = ec;
            }
            if (L.transparent) cm["geometry_opacity"] = new Dictionary<string, object> { { "value", (double)L.c.a } };
            if (withNative)
            {
                try { cm["native"] = MaterialBuilder.ParseJson(NativeJson(m)); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] Unity のマテリアル設定をそのまま保存できません: " + m.name + ": " + e.Message); }
            }
            return cm;
        }

        /// <summary>貼ったときの記録（MaterialBuilder.RememberOrigin が .mat の meta の userData に書いたもの）</summary>
        static (Dictionary<string, object> origin, Dictionary<string, object> built, string dir) ReadOrigin(Material m)
        {
            try
            {
                var imp = AssetImporter.GetAtPath(AssetDatabase.GetAssetPath(m));
                var u = imp != null ? imp.userData : null;
                if (string.IsNullOrEmpty(u) || !u.StartsWith(MaterialBuilder.OriginTag)) return (null, null, null);
                var d = MaterialBuilder.ParseJson(u.Substring(MaterialBuilder.OriginTag.Length)) as Dictionary<string, object>;
                return (d?[MatLang.OriginKey] as Dictionary<string, object>, d != null && d.TryGetValue("built", out var b) ? b as Dictionary<string, object> : null,
                        OriginDir(d != null && d.TryGetValue("dir", out var dd) ? dd as string : null, m));
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 貼ったときのマテリアルの記録を読めません: " + m.name + ": " + e.Message); return (null, null, null); }
        }

        static void WriteMaterial(StringBuilder sb, Material m, string name)
        {
            var L = ReadLook(m);
            Color c = L.c; float metal = L.metal, rough = L.rough;
            string baseTex = L.baseTex, metalTex = L.metalTex, nrmTex = L.nrmTex;
            string path = "/Looks/" + name;

            // 共通マテリアル v2（他のツールはこれを読んで標準ノードを組み立てる）。
            // 貼ったマテリアルなら、Unity で表現できない値（SSS・コートなど）と元のソフトの母語層を貼ったときの記録から戻す（MatLang.Carry）
            var cm = Describe(m, name, true);
            var rec = ReadOrigin(m);
            if (rec.origin != null)
            {
                cm = MatLang.Carry(cm, rec.origin, MatLang.UnityExpressible, "unity", rec.built);
                Rebundle(cm, rec.dir);
            }
            _cms[name] = cm;

            sb.AppendLine("    def Material \"" + name + "\"");
            sb.AppendLine("    {");
            sb.AppendLine("        token outputs:surface.connect = <" + path + "/surface.outputs:surface>");
            sb.AppendLine("        custom string stockPaste:material = \"" + Esc(MatLang.Json(cm)) + "\"");
            sb.AppendLine("        def Shader \"surface\"");
            sb.AppendLine("        {");
            sb.AppendLine("            uniform token info:id = \"UsdPreviewSurface\"");
            sb.AppendLine("            color3f inputs:diffuseColor = (" + F(c.r) + ", " + F(c.g) + ", " + F(c.b) + ")");
            if (baseTex != null) sb.AppendLine("            color3f inputs:diffuseColor.connect = <" + path + "/texBase.outputs:rgb>");
            sb.AppendLine("            float inputs:metallic = " + F(metal));
            if (metalTex != null) sb.AppendLine("            float inputs:metallic.connect = <" + path + "/texMetal.outputs:r>");
            sb.AppendLine("            float inputs:roughness = " + F(rough));
            if (nrmTex != null) sb.AppendLine("            normal3f inputs:normal.connect = <" + path + "/texNormal.outputs:rgb>");
            sb.AppendLine("            token outputs:surface");
            sb.AppendLine("        }");
            sb.AppendLine("        def Shader \"uv\"");
            sb.AppendLine("        {");
            sb.AppendLine("            uniform token info:id = \"UsdPrimvarReader_float2\"");
            sb.AppendLine("            string inputs:varname = \"st\"");
            sb.AppendLine("            float2 outputs:result");
            sb.AppendLine("        }");
            WriteTexture(sb, path, "texBase", baseTex, "sRGB", false);
            WriteTexture(sb, path, "texMetal", metalTex, "raw", false);
            WriteTexture(sb, path, "texNormal", nrmTex, "raw", true);
            sb.AppendLine("    }");
        }

        /// <summary>Unity 専用データ: マテリアルの全設定（シェーダー・キーワード・全プロパティ）と、使うテクスチャ。
        /// Unity に戻したとき、同じプロジェクトなら元のマテリアルそのもの、別のプロジェクトでも同じシェーダーがあれば完全に同じ設定で作り直す</summary>
        static string NativeJson(Material m)
        {
            var ap = AssetDatabase.GetAssetPath(m);
            var nat = new StringBuilder();
            nat.Append("{\"app\": \"unity\", \"ver\": 1, \"shader\": \"" + Esc(m.shader ? m.shader.name : "") + "\"");
            nat.Append(", \"asset\": \"" + Esc(ap) + "\", \"guid\": \"" + (string.IsNullOrEmpty(ap) ? "" : AssetDatabase.AssetPathToGUID(ap)) + "\"");
            nat.Append(", \"project\": \"" + Esc(Application.dataPath) + "\"");
            nat.Append(", \"json\": \"" + EscJson(EditorJsonUtility.ToJson(m)) + "\"");
            nat.Append(", \"files\": [");
            bool first = true;
            foreach (var prop in m.GetTexturePropertyNames())
            {
                var t = m.HasProperty(prop) ? m.GetTexture(prop) : null;
                if (t == null) continue;
                var a = AssetDatabase.GetAssetPath(t);
                if (string.IsNullOrEmpty(a) || !File.Exists(a)) continue;
                var full = Path.GetFullPath(a).Replace('\\', '/');
                string bundled = null;
                if (_texDir != null)
                {
                    var sub = SubDirOf(Path.GetDirectoryName(full));     // TexPath と同じ分け方（No.4）
                    var dir = Path.Combine(_texDir, sub);
                    Directory.CreateDirectory(dir);
                    var dst = Path.Combine(dir, Path.GetFileName(full));
                    if (!File.Exists(dst)) File.Copy(full, dst);
                    bundled = "./textures/" + sub + "/" + Path.GetFileName(full);
                }
                var imp = AssetImporter.GetAtPath(a) as TextureImporter;
                nat.Append(first ? "" : ", ");
                first = false;
                nat.Append("{\"prop\": \"" + Esc(prop) + "\", \"path\": \"" + Esc(full) + "\", \"guid\": \"" + AssetDatabase.AssetPathToGUID(a) + "\"");
                if (bundled != null) nat.Append(", \"bundled\": \"" + Esc(bundled) + "\"");
                if (imp != null)
                    nat.Append(", \"normal\": " + (imp.textureType == TextureImporterType.NormalMap ? "true" : "false")
                               + ", \"srgb\": " + (imp.sRGBTexture ? "true" : "false")
                               + ", \"alpha\": " + (imp.alphaIsTransparency ? "true" : "false"));
                nat.Append("}");
            }
            nat.Append("]}");
            return nat.ToString();
        }

        /// JSON の文字列値として埋め込めるようにする（改行や制御文字も）
        static string EscJson(string s)
        {
            var sb = new StringBuilder();
            foreach (var c in s ?? "")
            {
                if (c == '\\') sb.Append("\\\\");
                else if (c == '"') sb.Append("\\\"");
                else if (c < 0x20) sb.Append("\\u" + ((int)c).ToString("x4"));
                else sb.Append(c);
            }
            return sb.ToString();
        }

        static void WriteTexture(StringBuilder sb, string matPath, string name, string file, string cs, bool normal)
        {
            if (file == null) return;
            sb.AppendLine("        def Shader \"" + name + "\"");
            sb.AppendLine("        {");
            sb.AppendLine("            uniform token info:id = \"UsdUVTexture\"");
            sb.AppendLine("            asset inputs:file = @" + file + "@");
            sb.AppendLine("            token inputs:sourceColorSpace = \"" + cs + "\"");
            sb.AppendLine("            token inputs:wrapS = \"repeat\"");
            sb.AppendLine("            token inputs:wrapT = \"repeat\"");
            if (normal)
            {
                sb.AppendLine("            float4 inputs:scale = (2, 2, 2, 1)");
                sb.AppendLine("            float4 inputs:bias = (-1, -1, -1, 0)");
            }
            sb.AppendLine("            float2 inputs:st.connect = <" + matPath + "/uv.outputs:result>");
            sb.AppendLine("            float3 outputs:rgb");
            sb.AppendLine("            float outputs:r");
            sb.AppendLine("        }");
        }

        static void AppendVec3(StringBuilder sb, Vector3[] v)
        {
            sb.Append('[');
            for (int i = 0; i < v.Length; i++)
            {
                if (i > 0) sb.Append(", ");
                sb.Append('(').Append(F(-v[i].x)).Append(", ").Append(F(v[i].y)).Append(", ").Append(F(v[i].z)).Append(')');
            }
            sb.Append(']');
        }


        /// <summary>メッシュの形状・UV・法線・マテリアル割り当てを書く（Mesh プリムの中身）</summary>
        static void WriteMeshBody(StringBuilder sb, Mesh mesh, Material[] mats, Dictionary<Material, string> matNames, string ind)
        {
            var counts = new StringBuilder("[");
            var indices = new StringBuilder("[");
            var subsets = new List<(string mat, int start, int count)>();
            int face = 0; bool first = true;
            for (int s = 0; s < mesh.subMeshCount; s++)
            {
                if (mesh.GetTopology(s) != MeshTopology.Triangles) continue;
                var tri = mesh.GetTriangles(s);
                int n = tri.Length / 3;
                for (int t = 0; t < n; t++)
                {
                    if (!first) { counts.Append(", "); indices.Append(", "); }
                    first = false;
                    counts.Append('3');
                    // X 反転で面が裏返るので、頂点の順番を入れ替える
                    indices.Append(tri[t * 3]).Append(", ").Append(tri[t * 3 + 2]).Append(", ").Append(tri[t * 3 + 1]);
                }
                var mat = s < mats.Length && mats[s] != null ? matNames[mats[s]] : null;
                subsets.Add((mat, face, n));
                face += n;
            }
            counts.Append(']'); indices.Append(']');

            sb.AppendLine(ind + "uniform token subdivisionScheme = \"none\"");
            sb.AppendLine(ind + "int[] faceVertexCounts = " + counts);
            sb.AppendLine(ind + "int[] faceVertexIndices = " + indices);
            sb.Append(ind + "point3f[] points = "); AppendVec3(sb, mesh.vertices); sb.AppendLine();
            var nrm = mesh.normals;
            if (nrm != null && nrm.Length == mesh.vertexCount)
            {
                sb.Append(ind + "normal3f[] normals = "); AppendVec3(sb, nrm); sb.AppendLine(" (");
                sb.AppendLine(ind + "    interpolation = \"vertex\"");
                sb.AppendLine(ind + ")");
            }
            var uv = mesh.uv;
            if (uv != null && uv.Length == mesh.vertexCount)
            {
                sb.Append(ind + "texCoord2f[] primvars:st = [");
                for (int i = 0; i < uv.Length; i++)
                    sb.Append(i > 0 ? ", (" : "(").Append(F(uv[i].x)).Append(", ").Append(F(uv[i].y)).Append(')');
                sb.AppendLine("] (");
                sb.AppendLine(ind + "    interpolation = \"vertex\"");
                sb.AppendLine(ind + ")");
            }
            // 同じマテリアル（UDIM のタイル別だったものを含む）のサブメッシュは 1 つの GeomSubset にまとめる
            var bound = subsets.Where(x => x.mat != null).GroupBy(x => x.mat)
                .Select(g => (mat: g.Key, faces: g.SelectMany(x => Enumerable.Range(x.start, x.count)).ToList())).ToList();
            int boundFaces = bound.Sum(x => x.faces.Count);
            if (bound.Count == 1 && boundFaces == face)
                sb.AppendLine(ind + "rel material:binding = </Looks/" + bound[0].mat + ">");
            else
                foreach (var x in bound)
                {
                    sb.AppendLine(ind + "def GeomSubset \"" + x.mat + "\" (prepend apiSchemas = [\"MaterialBindingAPI\"])");
                    sb.AppendLine(ind + "{");
                    sb.AppendLine(ind + "    uniform token elementType = \"face\"");
                    sb.AppendLine(ind + "    uniform token familyName = \"materialBind\"");
                    sb.AppendLine(ind + "    int[] indices = [" + string.Join(", ", x.faces) + "]");
                    sb.AppendLine(ind + "    rel material:binding = </Looks/" + x.mat + ">");
                    sb.AppendLine(ind + "}");
                }
        }

        // ---------------- スキンメッシュ（UsdSkel: Skeleton + ウェイト + ブレンドシェイプ + 今のポーズ） ----------------
        /// <summary>Unity の行列（列ベクトル・左手系）を USD の行列（行ベクトル・右手系、X 反転 = FBX と同じ向き）の文字列にする</summary>
        static string Mat(Matrix4x4 w)
        {
            var row = new StringBuilder("( ");
            for (int i = 0; i < 4; i++)
            {
                row.Append(i > 0 ? ", (" : "(");
                for (int k = 0; k < 4; k++)
                {
                    float v = w[k, i];
                    if ((i == 0) != (k == 0)) v = -v;
                    row.Append(k > 0 ? ", " : "").Append(F(v));
                }
                row.Append(')');
            }
            return row.Append(" )").ToString();
        }

        static void WriteSkinned(StringBuilder sb, List<SkinnedMeshRenderer> skins, Dictionary<Material, string> matNames,
                                 HashSet<string> used, GameObject[] selection)
        {
            // メッシュの親（キャラクターのルート）より上はジョイントにしない
            var meshAncestors = new HashSet<Transform>();
            foreach (var r in skins) for (var t = r.transform; t != null; t = t.parent) meshAncestors.Add(t);
            // ジョイント = ボーン + ボーンの親（キャラクターのルートの手前まで）
            var jointSet = new HashSet<Transform>();
            foreach (var r in skins)
                foreach (var b in r.bones)
                    for (var t = b; t != null && !meshAncestors.Contains(t); t = t.parent) jointSet.Add(t);
            if (jointSet.Count == 0) { foreach (var r in skins) WriteRigidSkin(sb, r, matNames, used); return; }
            // バインド時のワールド行列: bindpose = bone.worldToLocal * mesh.localToWorld なので bone.localToWorld = mesh.localToWorld * bindpose^-1
            var bindWorld = new Dictionary<Transform, Matrix4x4>();
            foreach (var r in skins)
            {
                var bp = r.sharedMesh.bindposes; var bones = r.bones;
                for (int i = 0; i < bones.Length && i < bp.Length; i++)
                    if (bones[i] != null && !bindWorld.ContainsKey(bones[i]))
                        bindWorld[bones[i]] = r.transform.localToWorldMatrix * bp[i].inverse;
            }
            // 親が先に並ぶ順（深さ優先）。パスは名前、兄弟で重なれば番号を付ける
            var order = new List<Transform>(); var path = new Dictionary<Transform, string>();
            void Visit(Transform t, string parentPath)
            {
                var sib = new HashSet<string>(order.Where(o => o.parent == t.parent).Select(o => path[o].Split('/').Last()));
                var nm = Safe(t.name, sib);
                path[t] = parentPath == null ? nm : parentPath + "/" + nm;
                order.Add(t);
                foreach (Transform c in t) if (jointSet.Contains(c)) Visit(c, path[t]);
            }
            foreach (var t in jointSet.Where(t => t.parent == null || !jointSet.Contains(t.parent)).OrderBy(t => t.GetSiblingIndex())) Visit(t, null);
            Matrix4x4 BW(Transform t) => bindWorld.TryGetValue(t, out var m) ? m : t.localToWorldMatrix;
            Matrix4x4 Rest(Transform t) => t.parent != null && jointSet.Contains(t.parent) ? BW(t.parent).inverse * BW(t) : BW(t);
            Matrix4x4 Pose(Transform t) => t.parent != null && jointSet.Contains(t.parent) ? t.parent.localToWorldMatrix.inverse * t.localToWorldMatrix : t.localToWorldMatrix;

            var rootName = Safe(selection.Length > 0 ? selection[0].name : "Skin", used);
            sb.AppendLine("def SkelRoot \"" + rootName + "\"");
            sb.AppendLine("{");
            sb.AppendLine("    def Skeleton \"Skel\" (");
            sb.AppendLine("        prepend apiSchemas = [\"SkelBindingAPI\"]");
            sb.AppendLine("    )");
            sb.AppendLine("    {");
            sb.AppendLine("        uniform token[] joints = [" + string.Join(", ", order.Select(t => "\"" + path[t] + "\"")) + "]");
            sb.AppendLine("        uniform matrix4d[] bindTransforms = [" + string.Join(", ", order.Select(t => Mat(BW(t)))) + "]");
            sb.AppendLine("        uniform matrix4d[] restTransforms = [" + string.Join(", ", order.Select(t => Mat(Rest(t)))) + "]");
            sb.AppendLine("        rel skel:animationSource = </" + rootName + "/Skel/Pose>");
            // ブレンドシェイプ（名前ごとに 1 つ。値は最後のフレームのウェイトを 1 とする: インポーターにより 1 か 100）
            var bsNames = new List<string>(); var bsSrc = new List<(SkinnedMeshRenderer r, int i, float full)>();
            foreach (var r in skins)
                for (int i = 0; i < r.sharedMesh.blendShapeCount; i++)
                {
                    var bn = "\"" + Esc(r.sharedMesh.GetBlendShapeName(i)) + "\"";
                    if (bsNames.Contains(bn)) continue;
                    float full = r.sharedMesh.GetBlendShapeFrameWeight(i, r.sharedMesh.GetBlendShapeFrameCount(i) - 1);
                    bsNames.Add(bn); bsSrc.Add((r, i, Mathf.Abs(full) > 1e-6f ? full : 100f));
                }
            // 1 フレーム分のポーズ（ジョイントの位置・回転・スケールとブレンドシェイプの値）
            (string tr, string rot, string sc, string bs) Sample()
            {
                var tr = new List<string>(); var rot = new List<string>(); var sc = new List<string>();
                foreach (var t in order)
                {
                    var m = Pose(t);
                    Vector3 p = m.GetColumn(3);
                    var q = m.rotation; var s3 = m.lossyScale;
                    tr.Add("(" + F(-p.x) + ", " + F(p.y) + ", " + F(p.z) + ")");
                    rot.Add("(" + F(q.w) + ", " + F(q.x) + ", " + F(-q.y) + ", " + F(-q.z) + ")");     // X 反転: (x, y, z, w) → (x, -y, -z, w)。USD は (w, x, y, z)
                    sc.Add("(" + F(s3.x) + ", " + F(s3.y) + ", " + F(s3.z) + ")");
                }
                var bs = bsSrc.Select(b => F(b.r.GetBlendShapeWeight(b.i) / b.full));
                return ("[" + string.Join(", ", tr) + "]", "[" + string.Join(", ", rot) + "]", "[" + string.Join(", ", sc) + "]", "[" + string.Join(", ", bs) + "]");
            }
            sb.AppendLine("        def SkelAnimation \"Pose\"");
            sb.AppendLine("        {");
            sb.AppendLine("            uniform token[] joints = [" + string.Join(", ", order.Select(t => "\"" + path[t] + "\"")) + "]");
            if (bsNames.Count > 0) sb.AppendLine("            uniform token[] blendShapes = [" + string.Join(", ", bsNames) + "]");
            var samples = _anim.clip != null ? SampleClip(Sample) : null;
            if (samples != null)
            {
                // アニメーション: フレームごとの値（timeSamples）。フレーム番号 = タイムコード
                void Ts(string type, string attr, Func<(string tr, string rot, string sc, string bs), string> pick)
                {
                    sb.AppendLine("            " + type + " " + attr + ".timeSamples = {");
                    for (int f = 0; f < samples.Count; f++) sb.AppendLine("                " + f + ": " + pick(samples[f]) + ",");
                    sb.AppendLine("            }");
                }
                Ts("float3[]", "translations", s => s.tr);
                Ts("quatf[]", "rotations", s => s.rot);
                Ts("half3[]", "scales", s => s.sc);
                if (bsNames.Count > 0) Ts("float[]", "blendShapeWeights", s => s.bs);
            }
            else
            {
                // 今のポーズ（Unity で付けているポーズをそのまま渡す）
                var s = Sample();
                sb.AppendLine("            float3[] translations = " + s.tr);
                sb.AppendLine("            quatf[] rotations = " + s.rot);
                sb.AppendLine("            half3[] scales = " + s.sc);
                if (bsNames.Count > 0) sb.AppendLine("            float[] blendShapeWeights = " + s.bs);
            }
            sb.AppendLine("        }");
            sb.AppendLine("    }");

            var meshUsed = new HashSet<string> { "Skel" };
            foreach (var r in skins)
            {
                var mesh = r.sharedMesh;
                var prim = Safe(r.name, meshUsed);
                sb.AppendLine("    def Mesh \"" + prim + "\" (");
                sb.AppendLine("        prepend apiSchemas = [\"SkelBindingAPI\", \"MaterialBindingAPI\"]");
                sb.AppendLine("    )");
                sb.AppendLine("    {");
                WriteMeshBody(sb, mesh, r.sharedMaterials, matNames, "        ");
                // ウェイト（1 頂点のボーン数は Unity に入っている分すべて）
                var per = mesh.GetBonesPerVertex(); var all = mesh.GetAllBoneWeights();
                int most = 1; foreach (var c in per) most = Math.Max(most, c);
                var ji = new StringBuilder("["); var jw = new StringBuilder("[");
                int o = 0;
                for (int v = 0; v < mesh.vertexCount; v++)
                {
                    int c = per.Length > v ? per[v] : 0;
                    for (int k = 0; k < most; k++)
                    {
                        if (v > 0 || k > 0) { ji.Append(", "); jw.Append(", "); }
                        if (k < c) { ji.Append(all[o + k].boneIndex); jw.Append(F(all[o + k].weight)); }
                        else { ji.Append('0'); jw.Append('0'); }
                    }
                    o += c;
                }
                ji.Append(']'); jw.Append(']');
                var bones = r.bones;
                sb.AppendLine("        uniform token[] skel:joints = [" + string.Join(", ", bones.Select(b => "\"" + (b != null && path.ContainsKey(b) ? path[b] : path[order[0]]) + "\"")) + "]");
                sb.AppendLine("        int[] primvars:skel:jointIndices = " + ji + " (");
                sb.AppendLine("            elementSize = " + most);
                sb.AppendLine("            interpolation = \"vertex\"");
                sb.AppendLine("        )");
                sb.AppendLine("        float[] primvars:skel:jointWeights = " + jw + " (");
                sb.AppendLine("            elementSize = " + most);
                sb.AppendLine("            interpolation = \"vertex\"");
                sb.AppendLine("        )");
                sb.AppendLine("        matrix4d primvars:skel:geomBindTransform = " + Mat(r.transform.localToWorldMatrix));
                sb.AppendLine("        rel skel:skeleton = </" + rootName + "/Skel>");
                // ブレンドシェイプ（最後のフレーム = 100% の形）
                if (mesh.blendShapeCount > 0)
                {
                    var names = new List<string>(); var targets = new List<string>();
                    var dv = new Vector3[mesh.vertexCount]; var dn = new Vector3[mesh.vertexCount];
                    var bsUsed = new HashSet<string>();
                    var body = new StringBuilder();
                    for (int i = 0; i < mesh.blendShapeCount; i++)
                    {
                        mesh.GetBlendShapeFrameVertices(i, mesh.GetBlendShapeFrameCount(i) - 1, dv, dn, null);
                        var idx = new List<int>();
                        for (int v = 0; v < dv.Length; v++) if (dv[v].sqrMagnitude > 1e-14f || dn[v].sqrMagnitude > 1e-10f) idx.Add(v);
                        if (idx.Count == 0) idx.Add(0);
                        var bn = Esc(mesh.GetBlendShapeName(i));
                        var pn = Safe(mesh.GetBlendShapeName(i), bsUsed);
                        names.Add("\"" + bn + "\""); targets.Add("</" + rootName + "/" + prim + "/" + pn + ">");
                        body.AppendLine("        def BlendShape \"" + pn + "\"");
                        body.AppendLine("        {");
                        body.Append("            uniform vector3f[] offsets = "); AppendVec3(body, idx.Select(v => dv[v]).ToArray()); body.AppendLine();
                        body.Append("            uniform vector3f[] normalOffsets = "); AppendVec3(body, idx.Select(v => dn[v]).ToArray()); body.AppendLine();
                        body.AppendLine("            uniform int[] pointIndices = [" + string.Join(", ", idx) + "]");
                        body.AppendLine("        }");
                    }
                    sb.AppendLine("        uniform token[] skel:blendShapes = [" + string.Join(", ", names) + "]");
                    sb.AppendLine("        rel skel:blendShapeTargets = [" + string.Join(", ", targets) + "]");
                    sb.Append(body);
                }
                sb.AppendLine("    }");
            }
            sb.AppendLine("}");
            sb.AppendLine();
        }

        /// <summary>ボーンが無いスキンメッシュ（ブレンドシェイプだけなど）は、今の形の普通のメッシュとして書く</summary>
        static void WriteRigidSkin(StringBuilder sb, SkinnedMeshRenderer r, Dictionary<Material, string> matNames, HashSet<string> used)
        {
            var baked = new Mesh(); r.BakeMesh(baked, true);
            sb.AppendLine("def Mesh \"" + Safe(r.name, used) + "\" (prepend apiSchemas = [\"MaterialBindingAPI\"])");
            sb.AppendLine("{");
            sb.AppendLine("    matrix4d xformOp:transform = " + Mat(Matrix4x4.TRS(r.transform.position, r.transform.rotation, Vector3.one)));
            sb.AppendLine("    uniform token[] xformOpOrder = [\"xformOp:transform\"]");
            WriteMeshBody(sb, baked, r.sharedMaterials, matNames, "    ");
            sb.AppendLine("}");
            sb.AppendLine();
            UnityEngine.Object.DestroyImmediate(baked);
        }

        static Dictionary<string, Dictionary<string, object>> _cms = new Dictionary<string, Dictionary<string, object>>();

        // 書き出すアニメーション（選択の Animator / Animation が持つクリップ）。frames = 最後のフレーム番号
        static (AnimationClip clip, GameObject root, int frames, float fps) _anim;

        /// 選択したオブジェクト（またはその親）の Animator / Animation から、書き出すクリップを探す
        static (AnimationClip, GameObject, int, float) FindClip(GameObject[] sel)
        {
            foreach (var g in sel)
            {
                var an = g.GetComponentInParent<Animator>(); if (an == null) an = g.GetComponentInChildren<Animator>();
                if (an != null && an.runtimeAnimatorController != null)
                {
                    var c = an.runtimeAnimatorController.animationClips.FirstOrDefault(x => x != null && x.length > 0);
                    if (c != null) return (c, an.gameObject, Mathf.Max(1, Mathf.RoundToInt(c.length * c.frameRate)), c.frameRate);
                }
                var la = g.GetComponentInParent<Animation>(); if (la == null) la = g.GetComponentInChildren<Animation>();
                if (la != null && la.clip != null && la.clip.length > 0)
                    return (la.clip, la.gameObject, Mathf.Max(1, Mathf.RoundToInt(la.clip.length * la.clip.frameRate)), la.clip.frameRate);
            }
            return (null, null, 0, 0);
        }

        /// クリップをフレームごとに再生して sample() の結果を集める。終わったら元のポーズに戻す
        static List<T> SampleClip<T>(Func<T> sample)
        {
            var root = _anim.root;
            var ts = root.GetComponentsInChildren<Transform>(true);
            var saved = ts.Select(t => (t, t.localPosition, t.localRotation, t.localScale)).ToList();
            var smrs = root.GetComponentsInChildren<SkinnedMeshRenderer>(true);
            var bsSaved = smrs.Where(r => r.sharedMesh != null)
                .SelectMany(r => Enumerable.Range(0, r.sharedMesh.blendShapeCount).Select(i => (r, i, r.GetBlendShapeWeight(i)))).ToList();
            var list = new List<T>();
            try
            {
                for (int f = 0; f <= _anim.frames; f++)
                {
                    _anim.clip.SampleAnimation(root, Mathf.Min(f / _anim.fps, _anim.clip.length));
                    list.Add(sample());
                }
            }
            finally
            {
                foreach (var (t, p, r, s) in saved) if (t != null) { t.localPosition = p; t.localRotation = r; t.localScale = s; }
                foreach (var (r, i, w) in bsSaved) if (r != null) r.SetBlendShapeWeight(i, w);
            }
            return list;
        }

        /// <summary>次のストックの名前（ウィンドウの名前欄。空なら選んだオブジェクトの名前）</summary>
        internal static string NextName;

        [MenuItem("Stock USD/Stock Selection", false, 0)]
        public static void StockSelection()
        {
            if (!Core.ProjectPathOk()) return;
            var filters = Selection.gameObjects.SelectMany(g => g.GetComponentsInChildren<MeshFilter>())
                .Where(f => f.sharedMesh != null).Distinct().ToList();
            var skins = Selection.gameObjects.SelectMany(g => g.GetComponentsInChildren<SkinnedMeshRenderer>())
                .Where(r => r.sharedMesh != null).Distinct().ToList();
            if (filters.Count == 0 && skins.Count == 0)
            {
                EditorUtility.DisplayDialog("Stock Paste USD", "メッシュを持つオブジェクトを選択してください。", "OK");
                return;
            }
            var roots = Selection.gameObjects.Select(g => g.name).ToArray();
            string name = !string.IsNullOrWhiteSpace(NextName) ? NextName.Trim() : roots.Length == 1 ? roots[0] : roots[0] + " +" + (roots.Length - 1);
            NextName = null;
            string id = DateTime.Now.ToString("yyyyMMdd_HHmmss") + "_" + Guid.NewGuid().ToString("N").Substring(0, 6);
            string stocks = Path.Combine(Core.StockRoot(), "stocks");
            string tmp = Path.Combine(stocks, "." + id);
            Directory.CreateDirectory(tmp);
            _texDir = Path.Combine(tmp, "textures");
            _cms.Clear();
            // スキンメッシュのアニメーション（Animator のクリップ）も書き出す
            _anim = skins.Count > 0 ? FindClip(Selection.gameObjects) : (null, null, 0, 0f);
            try
            {
                var sb = new StringBuilder();
                sb.AppendLine("#usda 1.0");
                sb.AppendLine("(");
                sb.AppendLine("    metersPerUnit = 1");
                sb.AppendLine("    upAxis = \"Y\"");
                if (_anim.clip != null)
                {
                    sb.AppendLine("    startTimeCode = 0");
                    sb.AppendLine("    endTimeCode = " + _anim.frames);
                    sb.AppendLine("    timeCodesPerSecond = " + F(_anim.fps));
                    sb.AppendLine("    framesPerSecond = " + F(_anim.fps));
                }
                sb.AppendLine(")");
                sb.AppendLine();
                var used = new HashSet<string> { "Looks" };
                var matNames = new Dictionary<Material, string>();
                var matUsed = new HashSet<string>();
                foreach (var r in filters.Select(f => (Renderer)f.GetComponent<MeshRenderer>()).Concat(skins))
                {
                    if (r == null) continue;
                    foreach (var m in r.sharedMaterials)
                    {
                        if (m == null || matNames.ContainsKey(m)) continue;
                        var (group, tile) = TileOf(m);
                        var existing = tile != null ? matNames.FirstOrDefault(kv => TileOf(kv.Key).Item1 == group && TileOf(kv.Key).Item2 != null) : default;
                        matNames[m] = existing.Key != null ? existing.Value : Safe(tile != null ? group : m.name, matUsed);
                    }
                }
                foreach (var f in filters)
                {
                    var mesh = f.sharedMesh;
                    string prim = Safe(f.gameObject.name, used);
                    // 行列: USD は行ベクトル。Unity（列ベクトル）の転置を取り、X 反転 S·M·S を掛ける（FBX と同じ: Unity の正面 +Z → Maya の正面 +Z）
                    var w = f.transform.localToWorldMatrix;
                    var row = new StringBuilder();
                    for (int i = 0; i < 4; i++)
                    {
                        row.Append(i > 0 ? ", (" : "(");
                        for (int k = 0; k < 4; k++)
                        {
                            float v = w[k, i];
                            if ((i == 0) != (k == 0)) v = -v;
                            row.Append(k > 0 ? ", " : "").Append(F(v));
                        }
                        row.Append(')');
                    }
                    var mats = f.GetComponent<MeshRenderer>() != null ? f.GetComponent<MeshRenderer>().sharedMaterials : new Material[0];
                    sb.AppendLine("def Mesh \"" + prim + "\" (prepend apiSchemas = [\"MaterialBindingAPI\"])");
                    sb.AppendLine("{");
                    sb.AppendLine("    matrix4d xformOp:transform = ( " + row + " )");
                    sb.AppendLine("    uniform token[] xformOpOrder = [\"xformOp:transform\"]");
                    WriteMeshBody(sb, mesh, mats, matNames, "    ");
                    sb.AppendLine("}");
                    sb.AppendLine();
                }
                if (skins.Count > 0) WriteSkinned(sb, skins, matNames, used, Selection.gameObjects);
                if (matNames.Count > 0)
                {
                    sb.AppendLine("def Scope \"Looks\"");
                    sb.AppendLine("{");
                    var written = new HashSet<string>();
                    foreach (var kv in matNames)
                    {
                        if (!written.Add(kv.Value)) continue;     // UDIM のタイル別マテリアルは 1 つにまとめる
                        _tile = TileOf(kv.Key).Item2;
                        WriteMaterial(sb, kv.Key, kv.Value);
                        _tile = null;
                    }
                    sb.AppendLine("}");
                }
                File.WriteAllText(Path.Combine(tmp, "stock.usda"), sb.ToString(), new UTF8Encoding(false));
                // USD を読めないツール向けに共通マテリアルを JSON でも置く（Python 版と同じ形式）
                // 割り当て表（メッシュ名 → サブメッシュ順のマテリアル名）も Python 版と同じ形で書く。
                // USD の読み込みがマテリアルを付けない環境（HDRP など）でも、貼り付け側がスロットを埋められるように
                var binds = MaterialBuilder.BindingsFromUsda(tmp) ?? new Dictionary<string, object>();
                // "materials" = v1 の写し（v3.x の Unity パッケージが読める形）、"materials_v2" = 共通言語 v2（Python の core.write_materials_json と同じ形）
                var mj = new Dictionary<string, object> { { "version", 1 }, { "schema", (double)MatLang.Schema }, { "working_space", "lin_rec709" },
                    { "materials", _cms.ToDictionary(kv => kv.Key, kv => (object)MatLang.ToV1(kv.Value)) },
                    { "materials_v2", _cms.ToDictionary(kv => kv.Key, kv => (object)kv.Value) }, { "bindings", binds } };
                File.WriteAllText(Path.Combine(tmp, "materials.json"), MatLang.Json(mj), new UTF8Encoding(false));

                double now = (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;
                string scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene().name;
                var meta = new StringBuilder();
                meta.Append("{\"id\": \"" + id + "\", \"name\": \"" + Esc(name) + "\", \"created\": " + F(now));
                meta.Append(", \"file\": \"stock.usda\", \"version\": \"" + Core.Version + "\"");
                meta.Append(", \"objects\": [" + string.Join(", ", roots.Select(r => "\"" + Esc(r) + "\"")) + "]");
                meta.Append(", \"up_axis\": \"Y\", \"meters_per_unit\": 1.0, \"working_space\": \"lin_rec709\"");
                meta.Append(", \"materials\": true, \"n_materials\": " + matNames.Count + ", \"textures\": 0, \"tex_dirs\": []");
                meta.Append(_anim.clip != null
                    ? ", \"animation\": true, \"time\": [0.0, " + F((double)_anim.frames) + ", " + F((double)_anim.fps) + "], \"kind\": \"model\""
                    : ", \"animation\": false, \"time\": null, \"kind\": \"model\"");
                meta.Append(", \"source\": {\"app\": \"unity\", \"label\": \"Unity " + Application.unityVersion + "\", \"scene\": \"" + Esc(scene) + "\"");
                meta.Append(", \"host\": \"" + Esc(Environment.MachineName) + "\", \"user\": \"" + Esc(Environment.UserName) + "\"}}");
                File.WriteAllText(Path.Combine(tmp, "meta.json"), meta.ToString(), new UTF8Encoding(false));
                _texDir = null;
                Directory.Move(tmp, Path.Combine(stocks, id));
                Debug.Log("[StockPasteUSD] ストックしました: " + name + " (" + (filters.Count + skins.Count) + " メッシュ" + (skins.Count > 0 ? "、スキン " + skins.Count : "") +
                          (_anim.clip != null ? "、アニメーション " + _anim.clip.name + " 0〜" + _anim.frames + " フレーム・" + _anim.fps + " fps" : "") + ")");
                _anim = default;
                foreach (SceneView v in SceneView.sceneViews) v.ShowNotification(new GUIContent("Stock USD: ストックしました  " + name));
            }
            catch (Exception e)
            {
                _texDir = null; _anim = default;
                try { Directory.Delete(tmp, true); } catch { }
                Debug.LogError("[StockPasteUSD] ストックに失敗しました: " + e);
            }
        }
    }
}
#endif
