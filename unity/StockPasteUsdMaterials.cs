// Stock Paste USD - Unity Editor 用（ペースト後のマテリアル組み立て）
// ストックの materials.json（Stock Paste USD 共通のマテリアル情報）から、プロジェクトのレンダーパイプラインに合った
// Lit マテリアルを作り直す。
//   * URP: Universal Render Pipeline/Lit   * HDRP: HDRP/Lit   * Built-in: Standard
//   * カラーは sRGB、データ（ラフネス・メタルネス・ノーマル）はリニアで読み込む
//   * ラフネスとメタルネスは Unity の形式（R = メタル、A = スムースネス）に GPU で詰め直す
//   * Unity は UDIM に対応していないため、UDIM のメッシュはタイルごとのサブメッシュに分け、タイルごとにマテリアルを作る
//   * lilToon が入っているプロジェクトでは lilToon で組む（トゥーン用プリセット）。
//     「テンプレートマテリアル」を指定すると、そのマテリアルを複製してテクスチャだけ差し替える（見た目をそろえたいとき）
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace StockPasteUsd
{
    // マテリアルのストック（kind = "material"）の割り当ては StockPasteUsdMatStock.cs（同じクラスの続き）
    public static partial class MaterialBuilder
    {
        // ---------------- 最小限の JSON 読み取り（JsonUtility は辞書を読めないため） ----------------
        internal static object ParseJson(string s)
        {
            int i = 0;
            return Val(s, ref i);
        }

        static void Ws(string s, ref int i) { while (i < s.Length && char.IsWhiteSpace(s[i])) i++; }

        static object Val(string s, ref int i)
        {
            Ws(s, ref i);
            char c = s[i];
            if (c == '{')
            {
                var d = new Dictionary<string, object>(); i++;
                Ws(s, ref i);
                if (s[i] == '}') { i++; return d; }
                while (true)
                {
                    Ws(s, ref i); var k = (string)Val(s, ref i); Ws(s, ref i); i++; // ':'
                    d[k] = Val(s, ref i); Ws(s, ref i);
                    if (s[i] == ',') { i++; continue; }
                    i++; return d;
                }
            }
            if (c == '[')
            {
                var l = new List<object>(); i++;
                Ws(s, ref i);
                if (s[i] == ']') { i++; return l; }
                while (true)
                {
                    l.Add(Val(s, ref i)); Ws(s, ref i);
                    if (s[i] == ',') { i++; continue; }
                    i++; return l;
                }
            }
            if (c == '"')
            {
                var sb = new System.Text.StringBuilder(); i++;
                while (s[i] != '"')
                {
                    if (s[i] == '\\')
                    {
                        i++;
                        char e = s[i];
                        if (e == 'u') { sb.Append((char)Convert.ToInt32(s.Substring(i + 1, 4), 16)); i += 4; }
                        else sb.Append(e == 'n' ? '\n' : e == 't' ? '\t' : e == 'r' ? '\r' : e == 'b' ? '\b' : e == 'f' ? '\f' : e);
                    }
                    else sb.Append(s[i]);
                    i++;
                }
                i++; return sb.ToString();
            }
            // Substring で残り全部を切り出すと大きな JSON で極端に遅くなるので、その場で比べる
            if (string.CompareOrdinal(s, i, "true", 0, 4) == 0) { i += 4; return true; }
            if (string.CompareOrdinal(s, i, "false", 0, 5) == 0) { i += 5; return false; }
            if (string.CompareOrdinal(s, i, "null", 0, 4) == 0) { i += 4; return null; }
            int st = i;
            while (i < s.Length && "+-0123456789.eE".IndexOf(s[i]) >= 0) i++;
            return double.Parse(s.Substring(st, i - st), CultureInfo.InvariantCulture);
        }

        static Dictionary<string, object> D(object o, string k) =>
            (o as Dictionary<string, object>) != null && ((Dictionary<string, object>)o).TryGetValue(k, out var v) ? v as Dictionary<string, object> : null;

        static float Num(object o, float def) => o is double d ? (float)d : def;

        static Color Col(object o, Color def)
        {
            var l = o as List<object>;
            if (l == null || l.Count < 3) return def;
            return new Color(Num(l[0], 0), Num(l[1], 0), Num(l[2], 0), 1);
        }

        public static string NKey(string n)
        {
            n = Regex.Replace(n ?? "", @"\.\d{3}$", "");
            n = Regex.Replace(n, @"\s*\(Instance\)$", "");
            return Regex.Replace(n.ToLowerInvariant(), "[^a-z0-9]", "");
        }

        /// <summary>マテリアル名の照合キー: NKey と同じ（Blender の .001 を外す）だが、全角の文字も残す</summary>
        public static string MKey(string n) => UKey(Regex.Replace(n ?? "", @"\.\d{3}$", ""));

        /// <summary>照合キー（全角の文字も残す）。NKey は半角英数字だけにするので、日本語だけの名前（「髪」「顔」）がどれも空の同じキーになる</summary>
        public static string UKey(string n)
        {
            n = Regex.Replace(n ?? "", @"\s*\(Instance\)$", "");
            return Regex.Replace(n.ToLowerInvariant(), @"[^\p{L}\p{Nd}]", "");
        }

        // ---------------- シェーダーの種類（名前ではなく、持っているプロパティで見分ける） ----------------
        internal enum Fam { Lil, Std, Urp, Hdrp, Other }

        static bool HasProp(Shader s, string p) => s != null && s.FindPropertyIndex(p) >= 0;

        internal static Fam FamOf(Shader s)
        {
            if (s == null) return Fam.Other;
            if (s.name.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) >= 0 || HasProp(s, "_lilToonVersion")) return Fam.Lil;
            if (HasProp(s, "_BaseColorMap") && HasProp(s, "_NormalMap")) return Fam.Hdrp;      // HDRP/Lit・LayeredLit など
            if (HasProp(s, "_BaseMap") && HasProp(s, "_BumpMap")) return Fam.Urp;              // URP Lit / Complex Lit / Simple Lit
            if (HasProp(s, "_MainTex") && HasProp(s, "_BumpMap") && (HasProp(s, "_Glossiness") || HasProp(s, "_MetallicGlossMap") || HasProp(s, "_SpecGlossMap"))) return Fam.Std;
            return Fam.Other;
        }

        /// <summary>マテリアルとして使えるシェーダーか（無い・今のパイプラインで動かない・エラー表示はピンクになる）。
        /// isSupported は GPU が対応しているかだけなので、URP に Standard、ビルトインに URP Lit なども true になる。
        /// 今のパイプライン用のサブシェーダー（RenderPipeline タグ）か、そのパイプラインが描くパス（LightMode）があるかで見る</summary>
        internal static bool Usable(Shader s)
        {
            if (s == null || !s.isSupported) return false;
            var n = s.name;
            if (n.StartsWith("Hidden/InternalErrorShader") || n.Contains("FallbackError")) return false;
            var pipe = Pipeline();
            var key = (s, pipe);
            if (UsableCache.TryGetValue(key, out var ok)) return ok;
            ok = false;
            try
            {
                var sd = ShaderUtil.GetShaderData(s);
                var rpTag = new ShaderTagId("RenderPipeline"); var lmTag = new ShaderTagId("LightMode");
                for (int i = 0; i < sd.SubshaderCount && !ok; i++)
                {
                    var rp = s.FindSubshaderTagValue(i, rpTag).name ?? "";
                    if (pipe == Pipe.Builtin) { ok = rp == ""; continue; }
                    if (rp != "") { ok = pipe == Pipe.Urp ? rp.StartsWith("Universal") : rp.StartsWith("HD"); continue; }
                    // タグの無いサブシェーダー: SRP が描くパス（タグ無し = SRPDefaultUnlit、URP の UniversalForward、HDRP の Forward）があるか
                    var ss = sd.GetSubshader(i);
                    for (int j = 0; j < ss.PassCount && !ok; j++)
                    {
                        var lm = ss.GetPass(j).FindTagValue(lmTag).name ?? "";
                        ok = lm == "" || lm == "SRPDefaultUnlit" || (pipe == Pipe.Urp ? lm.StartsWith("Universal") : lm == "Forward" || lm == "ForwardOnly");
                    }
                }
            }
            catch { ok = true; }   // 調べられないときは、今までどおり使う
            UsableCache[key] = ok;
            return ok;
        }
        static readonly Dictionary<(Shader, Pipe), bool> UsableCache = new Dictionary<(Shader, Pipe), bool>();

        // ベースカラー（メイン）のテクスチャ・色のプロパティ名
        static string MainTexProp(Material m, Fam f)
        {
            switch (f)
            {
                case Fam.Std: case Fam.Lil: return "_MainTex";
                case Fam.Urp: return "_BaseMap";
                case Fam.Hdrp: return "_BaseColorMap";
            }
            foreach (var p in new[] { "_BaseMap", "_BaseColorMap", "_MainTex", "_BaseTex", "_Albedo", "_AlbedoMap", "_ColorMap" }) if (m.HasProperty(p)) return p;
            var tp = m.GetTexturePropertyNames();
            return tp.Length > 0 ? tp[0] : null;
        }

        static string ColorProp(Material m, Fam f)
        {
            if (f == Fam.Std || f == Fam.Lil) return "_Color";
            if (f == Fam.Urp || f == Fam.Hdrp) return "_BaseColor";
            foreach (var p in new[] { "_BaseColor", "_Color", "_MainColor", "_Tint" }) if (m.HasProperty(p)) return p;
            return null;
        }

        static Texture MainTexOf(Material m)
        {
            if (!m) return null;
            var p = MainTexProp(m, FamOf(m.shader));
            return p != null && m.HasProperty(p) ? m.GetTexture(p) : null;
        }

        // ---------------- テクスチャ ----------------
        class Tex { public string file; public string cs; public string ch; public bool invert; }

        static Tex TexOf(Dictionary<string, object> p)
        {
            var t = D(p, "tex");
            if (t == null || !(t.TryGetValue("file", out var f)) || f == null) return null;
            return new Tex
            {
                file = (string)f, cs = t.TryGetValue("cs", out var cs) ? cs as string : null,
                ch = t.TryGetValue("ch", out var ch) ? ch as string : "rgb",
                invert = t.TryGetValue("invert", out var inv) && inv is bool b && b
            };
        }

        /// <summary>データ（メタル・ラフネスなど）の画像を sRGB で読むか: 元の DCC で sRGB として読んでいた（cs が sRGB）ときだけ。
        /// 元のツールは sRGB の画像の値をリニアに直してから使うので、Unity でも同じに読まないと値がずれる</summary>
        static bool DataSrgb(Tex t) => t != null && t.cs != null && t.cs.IndexOf("srgb", StringComparison.OrdinalIgnoreCase) >= 0;

        /// <summary>色の画像が sRGB（ガンマ）か。raw / lin_* / acescg（ノード層の焼いた EXR など）はリニア</summary>
        static bool ColorSrgb(Tex t)
        {
            var cs = (t?.cs ?? "srgb_texture").ToLowerInvariant();
            return !(cs == "raw" || cs.StartsWith("lin") || cs.StartsWith("aces"));
        }

        // ACEScg（AP1）→ リニア Rec.709 の行列。stock_paste_usd/usdkit.py の AP1_TO_709 と同じ値（ACES の公開値、白色点の順応込み）
        static readonly float[,] Ap1To709 = { { 1.70505f, -0.62179f, -0.08326f }, { -0.13026f, 1.14080f, -0.01055f }, { -0.02400f, -0.12897f, 1.15297f } };

        /// <summary>色の画像を読む。ACEScg の画像（Maya のノード層を焼いた EXR）は、Unity が色空間を持てないので
        /// Rec.709 に直したコピー（名前_rec709.exr）を作って読む</summary>
        static Texture2D LoadColor(string assetPath, Tex t)
        {
            var cs = (t?.cs ?? "").ToLowerInvariant();
            if (cs == "acescg" && assetPath != null && File.Exists(assetPath))
            {
                try { assetPath = ConvertAp1(assetPath); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] ACEScg の画像を Rec.709 に直せません（そのまま使います）: " + Path.GetFileName(assetPath) + ": " + e.Message); }
            }
            return LoadTex(assetPath, ColorSrgb(t), false);
        }

        static string ConvertAp1(string assetPath)
        {
            var alt = Path.Combine(Path.GetDirectoryName(assetPath), Path.GetFileNameWithoutExtension(assetPath) + "_rec709.exr").Replace('\\', '/');
            if (File.Exists(alt) && File.GetLastWriteTimeUtc(alt) >= File.GetLastWriteTimeUtc(assetPath)) return alt;
            var imp = AssetImporter.GetAtPath(assetPath) as TextureImporter;
            if (imp == null) { AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceSynchronousImport); imp = AssetImporter.GetAtPath(assetPath) as TextureImporter; }
            if (imp == null) return assetPath;
            if (!imp.isReadable || imp.sRGBTexture || imp.textureCompression != TextureImporterCompression.Uncompressed)
            {
                imp.isReadable = true; imp.sRGBTexture = false; imp.textureCompression = TextureImporterCompression.Uncompressed;
                imp.SaveAndReimport();
            }
            var src = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
            var px = src.GetPixels();
            for (int i = 0; i < px.Length; i++)
            {
                var c = px[i];
                px[i] = new Color(Ap1To709[0, 0] * c.r + Ap1To709[0, 1] * c.g + Ap1To709[0, 2] * c.b,
                                  Ap1To709[1, 0] * c.r + Ap1To709[1, 1] * c.g + Ap1To709[1, 2] * c.b,
                                  Ap1To709[2, 0] * c.r + Ap1To709[2, 1] * c.g + Ap1To709[2, 2] * c.b, c.a);
            }
            var dst = new Texture2D(src.width, src.height, TextureFormat.RGBAFloat, false, true);
            dst.SetPixels(px); dst.Apply();
            File.WriteAllBytes(alt, dst.EncodeToEXR(Texture2D.EXRFlags.OutputAsFloat | Texture2D.EXRFlags.CompressZIP));
            UnityEngine.Object.DestroyImmediate(dst);
            Want[alt] = (false, false);
            AssetDatabase.ImportAsset(alt, ImportAssetOptions.ForceSynchronousImport);
            return alt;
        }

        static string Resolve(string stockAssetDir, string file, string tile)
        {
            if (string.IsNullOrEmpty(file)) return null;
            if (tile != null) file = file.Replace("<UDIM>", tile);
            string full = Path.IsPathRooted(file) ? file : Path.GetFullPath(Path.Combine(stockAssetDir, file));
            full = full.Replace('\\', '/');
            string proj = Path.GetFullPath(".").Replace('\\', '/') + "/";
            if (full.StartsWith(proj, StringComparison.OrdinalIgnoreCase)) return full.Substring(proj.Length);
            // プロジェクトの外: Assets/StockPasteUSD/external にコピーして使う
            if (!File.Exists(full)) return null;
            var dstDir = "Assets/StockPasteUSD/external/" + Path.GetFileName(Path.GetDirectoryName(full));
            Directory.CreateDirectory(dstDir);
            var dst = dstDir + "/" + Path.GetFileName(full);
            if (!File.Exists(dst)) { File.Copy(full, dst); AssetDatabase.ImportAsset(dst, ImportAssetOptions.ForceSynchronousImport); }
            return dst;
        }

        // ---------------- テクスチャの一括読み込み ----------------
        // 1 枚ずつ「読み込み → 設定を変えて読み込み直し」をすると、大きな背景ではテクスチャの数だけ 2 回ずつ読み込んで遅い。
        // 先に使うテクスチャと設定（sRGB / リニア / ノーマルマップ）を集め、設定済みの状態で 1 回だけ、まとめて読み込む
        internal static readonly Dictionary<string, (bool srgb, bool normal)> Want = new Dictionary<string, (bool, bool)>();

        /// <summary>貼り付けで画像をプロジェクトに入れる前（AssetDatabase.Refresh の前）に、各画像の使い方（sRGB / リニア / ノーマル）を決めておく。
        /// 決めずに Refresh すると既定の設定で 1 回読み込み、マテリアルを組むときに設定を変えてもう 1 回読み込む（実リグ 22 枚・549 MB で
        /// 初めての貼り付けが 13.5 秒 → 決めておくと 6 秒。2026-12-19 実測）</summary>
        internal static void PrepareTextureRoles(string stockAssetDir)
        {
            Want.Clear();
            var mats = LoadMatsForTextures(stockAssetDir);
            if (mats != null) CollectWant(mats, stockAssetDir);
        }

        // Apply と同じ手順で materials.json を読み、テクスチャの場所を決めたもの（Want を集めるためだけ。マテリアルは作らない）
        static Dictionary<string, object> LoadMatsForTextures(string stockAssetDir)
        {
            var jsonPath = Path.Combine(stockAssetDir, "materials.json");
            if (!File.Exists(jsonPath)) return null;
            var root0 = ParseJson(File.ReadAllText(jsonPath));
            var v2 = D(root0, "materials_v2");
            var src0 = v2 != null && v2.Count > 0 ? v2 : D(root0, "materials");
            if (src0 == null || src0.Count == 0) return null;
            var mats = new Dictionary<string, object>();
            foreach (var kv in src0)
                if (kv.Value is Dictionary<string, object> d) mats[kv.Key] = MatLang.ToV1(MatLang.NativeFor(MatLang.Upgrade(d), "unity"));
            FallbackToSource(mats, stockAssetDir);
            DropMissingTextures(mats, stockAssetDir);
            ApproximateSubsurface(mats);
            return mats;
        }

        static void PrefetchTextures(Dictionary<string, object> mats, string stockAssetDir)
        {
            Want.Clear();
            CollectWant(mats, stockAssetDir);
            ImportWanted();
        }

        static void CollectWant(Dictionary<string, object> mats, string stockAssetDir)
        {
            foreach (var mv in mats.Values)
            {
                if (!(mv is Dictionary<string, object> cm)) continue;
                foreach (var kv in cm)
                {
                    if (!(kv.Value is Dictionary<string, object> p)) continue;
                    var t = TexOf(p);
                    if (t == null) continue;
                    bool normal = kv.Key == "normal";
                    bool color = kv.Key == "base_color" || kv.Key == "emission_color" || kv.Key == "specular_color" ||
                                 kv.Key == "subsurface_color" || kv.Key == "sheen_color" || kv.Key == "coat_color";
                    bool srgb = color ? ColorSrgb(t) : DataSrgb(t);
                    var files = new List<string>();
                    if (t.file.Contains("<UDIM>"))
                    {
                        var fp = t.file.Replace("<UDIM>", "@UDIM@");       // 「<>」は .NET のパス関数で使えない
                        var abs = Path.IsPathRooted(fp) ? fp : Path.GetFullPath(Path.Combine(stockAssetDir, fp));
                        var dir = Path.GetDirectoryName(abs);
                        if (Directory.Exists(dir))
                            foreach (var f in Directory.GetFiles(dir, Path.GetFileName(abs).Replace("@UDIM@", "????")))
                            {
                                var m = Regex.Match(Path.GetFileName(f), @"(\d{4})");
                                if (m.Success) files.Add(Resolve(stockAssetDir, t.file, m.Groups[1].Value));
                            }
                    }
                    else files.Add(Resolve(stockAssetDir, t.file, null));
                    foreach (var ap in files)
                        if (ap != null && !Want.ContainsKey(ap)) Want[ap] = (srgb, normal);
                }
            }
        }

        static void ImportWanted()
        {
            if (Want.Count == 0) return;
            AssetDatabase.StartAssetEditing();
            try
            {
                foreach (var kv in Want)
                {
                    if (!File.Exists(kv.Key)) continue;
                    var imp = AssetImporter.GetAtPath(kv.Key) as TextureImporter;
                    if (imp == null) { AssetDatabase.ImportAsset(kv.Key); continue; }      // 新しい画像: 設定は前処理（下の Postprocessor）で入る
                    var type = kv.Value.normal ? TextureImporterType.NormalMap : TextureImporterType.Default;
                    if (imp.textureType != type || (!kv.Value.normal && imp.sRGBTexture != kv.Value.srgb) || imp.wrapMode != TextureWrapMode.Repeat)
                    {
                        imp.textureType = type;
                        if (!kv.Value.normal) imp.sRGBTexture = kv.Value.srgb;
                        imp.wrapMode = TextureWrapMode.Repeat;
                        imp.SaveAndReimport();
                    }
                }
            }
            finally { AssetDatabase.StopAssetEditing(); }
        }

        internal class TexturePre : AssetPostprocessor
        {
            void OnPreprocessTexture()
            {
                if (!Want.TryGetValue(assetPath, out var w)) return;
                var imp = (TextureImporter)assetImporter;
                imp.textureType = w.normal ? TextureImporterType.NormalMap : TextureImporterType.Default;
                if (!w.normal) imp.sRGBTexture = w.srgb;
                imp.wrapMode = TextureWrapMode.Repeat;
            }
        }

        // 同じ画像を「色（sRGB）」と「データ（リニア）」や「ノーマル」の両方に使うと、読み込み設定（1 画像に 1 つ）を取り合う。
        // 先に決まった使い方と違うときは、同じフォルダの「名前_lin / _srgb / _nrm」のコピーを読む（ノーマルの「_dx」と同じ考え方）
        static string RoleAlt(string assetPath, bool srgb, bool normal)
        {
            if (assetPath == null || !File.Exists(assetPath)) return assetPath;
            if (!Want.TryGetValue(assetPath, out var w)) { Want[assetPath] = (srgb, normal); return assetPath; }
            if (w.normal == normal && (normal || w.srgb == srgb)) return assetPath;
            var suf = normal ? "_nrm" : srgb ? "_srgb" : "_lin";
            var alt = Path.Combine(Path.GetDirectoryName(assetPath), Path.GetFileNameWithoutExtension(assetPath) + suf + Path.GetExtension(assetPath)).Replace('\\', '/');
            Want[alt] = (srgb, normal);
            if (!File.Exists(alt) || File.GetLastWriteTimeUtc(alt) < File.GetLastWriteTimeUtc(assetPath))
            {
                File.Copy(assetPath, alt, true);
                AssetDatabase.ImportAsset(alt, ImportAssetOptions.ForceSynchronousImport);
            }
            return alt;
        }

        static Texture2D LoadTex(string assetPath, bool srgb, bool normal)
        {
            assetPath = RoleAlt(assetPath, srgb, normal);
            if (assetPath == null || !File.Exists(assetPath)) return null;  // 元のシーンでも見つからなかった画像
            var imp = AssetImporter.GetAtPath(assetPath) as TextureImporter;
            if (imp == null) { AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceSynchronousImport); imp = AssetImporter.GetAtPath(assetPath) as TextureImporter; }
            if (imp != null)
            {
                bool dirty = false;
                var type = normal ? TextureImporterType.NormalMap : TextureImporterType.Default;
                if (imp.textureType != type) { imp.textureType = type; dirty = true; }
                if (!normal && imp.sRGBTexture != srgb) { imp.sRGBTexture = srgb; dirty = true; }
                if (imp.wrapMode != TextureWrapMode.Repeat) { imp.wrapMode = TextureWrapMode.Repeat; dirty = true; }
                if (dirty) imp.SaveAndReimport();
            }
            return AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
        }

        // ---------------- メタル / スムースネスの詰め直し（GPU） ----------------
        static Texture2D Pack(string outPath, Texture2D metal, Tex metalT, float metalVal,
                              Texture2D rough, Tex roughT, float roughVal, bool hdrp)
        {
            var sh = Shader.Find("Hidden/StockPasteUSD/Pack");
            if (sh == null) return null;
            int w = Math.Max(metal ? metal.width : 4, rough ? rough.width : 4);
            int h = Math.Max(metal ? metal.height : 4, rough ? rough.height : 4);
            var mat = new Material(sh);
            mat.SetTexture("_Metal", metal ? (Texture)metal : Texture2D.blackTexture);
            mat.SetTexture("_Rough", rough ? (Texture)rough : Texture2D.blackTexture);
            mat.SetFloat("_UseMetal", metal ? 1 : 0); mat.SetFloat("_UseRough", rough ? 1 : 0);
            mat.SetFloat("_MetalVal", metalVal); mat.SetFloat("_RoughVal", roughVal);
            mat.SetVector("_MetalCh", ChMask(metalT)); mat.SetVector("_RoughCh", ChMask(roughT));
            mat.SetFloat("_RoughInvert", roughT != null && roughT.invert ? 1 : 0);
            mat.SetFloat("_Hdrp", hdrp ? 1 : 0);
            var rt = RenderTexture.GetTemporary(w, h, 0, RenderTextureFormat.ARGB32, RenderTextureReadWrite.Linear);
            Graphics.Blit(null, rt, mat);
            var prev = RenderTexture.active; RenderTexture.active = rt;
            var t = new Texture2D(w, h, TextureFormat.RGBA32, false, true);
            t.ReadPixels(new Rect(0, 0, w, h), 0, 0); t.Apply();
            RenderTexture.active = prev; RenderTexture.ReleaseTemporary(rt);
            UnityEngine.Object.DestroyImmediate(mat);
            File.WriteAllBytes(outPath, t.EncodeToPNG());
            UnityEngine.Object.DestroyImmediate(t);
            AssetDatabase.ImportAsset(outPath, ImportAssetOptions.ForceSynchronousImport);
            return LoadTex(outPath, false, false);
        }

        static Vector4 ChMask(Tex t)
        {
            switch (t?.ch)
            {
                case "g": return new Vector4(0, 1, 0, 0);
                case "b": return new Vector4(0, 0, 1, 0);
                case "a": return new Vector4(0, 0, 0, 1);
                default: return new Vector4(1, 0, 0, 0);
            }
        }

        // ---------------- オパシティをベースカラーのアルファに詰める ----------------
        // Unity の Lit / Standard はベースカラーのアルファで抜くので、別画像のオパシティ（Painter の Opacity など）を
        // ベースカラーの A に入れた画像を作る。画素はファイルから直接読む（インポート設定や色空間の変換を通さない）
        static Color32[] ReadPixelsRaw(string assetPath, bool srgb, out int w, out int h)
        {
            w = h = 0;
            if (assetPath == null || !File.Exists(assetPath)) return null;
            var ext = Path.GetExtension(assetPath).ToLowerInvariant();
            if (ext == ".png" || ext == ".jpg" || ext == ".jpeg")
            {
                var t = new Texture2D(2, 2, TextureFormat.RGBA32, false, true);
                try
                {
                    if (t.LoadImage(File.ReadAllBytes(assetPath))) { w = t.width; h = t.height; return t.GetPixels32(); }
                }
                finally { UnityEngine.Object.DestroyImmediate(t); }
            }
            // PNG / JPG 以外（TGA・EXR など）は、読み込んだテクスチャを描き写して読む
            var tex = AssetDatabase.LoadAssetAtPath<Texture2D>(assetPath);
            if (tex == null) return null;
            w = tex.width; h = tex.height;
            var rt = RenderTexture.GetTemporary(w, h, 0, RenderTextureFormat.ARGB32, srgb ? RenderTextureReadWrite.sRGB : RenderTextureReadWrite.Linear);
            Graphics.Blit(tex, rt);
            var prev = RenderTexture.active; RenderTexture.active = rt;
            var r = new Texture2D(w, h, TextureFormat.RGBA32, false, !srgb);
            r.ReadPixels(new Rect(0, 0, w, h), 0, 0); r.Apply();
            RenderTexture.active = prev; RenderTexture.ReleaseTemporary(rt);
            var px = r.GetPixels32();
            UnityEngine.Object.DestroyImmediate(r);
            return px;
        }

        static Texture2D PackBaseAlpha(string outPath, string basePath, Color baseGamma, string opaPath, Tex opaT, float opaVal)
        {
            // 先にまとめて作ってあれば（PrepackBaseAlpha）、それを使う。同じ入力で作ったものだけ
            bool pre = Prepacked.TryGetValue(outPath, out var sig);
            Prepacked.Remove(outPath);
            if (pre && basePath != null && sig == PackSig(basePath, opaPath, opaT, opaVal))
            {
                var done = AssetDatabase.LoadAssetAtPath<Texture2D>(outPath);
                if (done != null) return done;
            }
            var outPx = ComposeBaseAlpha(basePath, baseGamma, opaPath, opaT, opaVal, out int w, out int h);
            if (outPx == null) return null;
            var t = new Texture2D(w, h, TextureFormat.RGBA32, false, true);
            t.SetPixels32(outPx); t.Apply();
            File.WriteAllBytes(outPath, t.EncodeToPNG());
            UnityEngine.Object.DestroyImmediate(t);
            Want[outPath] = (true, false);
            AssetDatabase.ImportAsset(outPath, ImportAssetOptions.ForceSynchronousImport);
            FixBaseAlphaImporter(outPath);
            return AssetDatabase.LoadAssetAtPath<Texture2D>(outPath);
        }

        static void FixBaseAlphaImporter(string outPath)
        {
            if (AssetImporter.GetAtPath(outPath) is TextureImporter ti &&
                (ti.alphaSource != TextureImporterAlphaSource.FromInput || !ti.sRGBTexture || ti.textureType != TextureImporterType.Default))
            {
                ti.textureType = TextureImporterType.Default; ti.sRGBTexture = true;
                ti.alphaSource = TextureImporterAlphaSource.FromInput; ti.wrapMode = TextureWrapMode.Repeat;
                ti.SaveAndReimport();
            }
        }

        // ---------------- ベースカラー + オパシティの画像を先にまとめて作る ----------------
        // 1 枚ずつ作ると PNG の書き出し（2K で 0.3 秒）が順番に並ぶ。先に全部の画素を用意し、PNG の書き出しを並列にして、
        // 読み込みもまとめる（実リグ 4 枚で 2026-12-19 実測）。中身は 1 枚ずつ作るときと同じ（EncodeArrayToPNG と EncodeToPNG は同じバイト列）
        static readonly Dictionary<string, string> Prepacked = new Dictionary<string, string>();   // 作った画像 → 入力の印
        static readonly HashSet<string> PrepackedNew = new HashSet<string>();                    // このとき新しく作ったファイル

        static string PackSig(string basePath, string opaPath, Tex opaT, float opaVal) =>
            basePath + "|" + opaPath + "|" + (opaT?.ch ?? "") + "|" + (opaT != null && opaT.invert) + "|" +
            opaVal.ToString("R", System.Globalization.CultureInfo.InvariantCulture);

        static void PrepackBaseAlpha(Dictionary<string, object> mats, string dir, string outDir)
        {
            Prepacked.Clear(); PrepackedNew.Clear();
            var jobs = new List<(string path, string sig, Color32[] px, int w, int h)>();
            foreach (var mv in mats.Values)
            {
                if (!(mv is Dictionary<string, object> cm)) continue;
                var opa = D(cm, "opacity"); var opT = opa != null ? TexOf(opa) : null;
                var bc = D(cm, "base_color"); var bcT = bc != null ? TexOf(bc) : null;
                if (opT == null || bcT == null || opT.file.Contains("<UDIM>") || bcT.file.Contains("<UDIM>")) continue;
                float ov = opa.TryGetValue("value", out var o) ? Num(o, 1) : 1;
                var basePath = Resolve(dir, bcT.file, null); var opaPath = Resolve(dir, opT.file, null);
                if (basePath == null || opaPath == null) continue;
                var path = outDir + "/" + FileName(cm, null) + "_BaseAlpha.png";
                if (jobs.Any(j => j.path == path)) continue;
                var px = ComposeBaseAlpha(basePath, Color.white, opaPath, opT, ov, out int w, out int h);
                if (px != null) jobs.Add((path, PackSig(basePath, opaPath, opT, ov), px, w, h));
            }
            if (jobs.Count < 2) return;               // 1 枚なら並列にしても変わらない（いつもの作り方）
            var enc = jobs.Select(j => System.Threading.Tasks.Task.Run(() =>
            {
                var raw = new byte[j.px.Length * 4];
                for (int i = 0, k = 0; i < j.px.Length; i++) { var c = j.px[i]; raw[k++] = c.r; raw[k++] = c.g; raw[k++] = c.b; raw[k++] = c.a; }
                return ImageConversion.EncodeArrayToPNG(raw, UnityEngine.Experimental.Rendering.GraphicsFormat.R8G8B8A8_UNorm, (uint)j.w, (uint)j.h);
            })).ToArray();
            System.Threading.Tasks.Task.WaitAll(enc);
            AssetDatabase.StartAssetEditing();
            try
            {
                for (int i = 0; i < jobs.Count; i++)
                {
                    if (!File.Exists(jobs[i].path)) PrepackedNew.Add(jobs[i].path);
                    File.WriteAllBytes(jobs[i].path, enc[i].Result);
                    Want[jobs[i].path] = (true, false);
                    AssetDatabase.ImportAsset(jobs[i].path);
                    Prepacked[jobs[i].path] = jobs[i].sig;
                }
            }
            finally { AssetDatabase.StopAssetEditing(); }
            foreach (var j in jobs) FixBaseAlphaImporter(j.path);
        }

        /// <summary>先に作ったのに使われなかった画像（このとき新しく作ったものだけ）を消す</summary>
        static void DropUnusedPrepacked()
        {
            foreach (var p in Prepacked.Keys.Where(PrepackedNew.Contains).ToList()) AssetDatabase.DeleteAsset(p);
            Prepacked.Clear(); PrepackedNew.Clear();
        }

        /// <summary>ベースカラー（無ければ baseGamma の色）の RGB と、オパシティの 1 チャンネルを A にした画素</summary>
        static Color32[] ComposeBaseAlpha(string basePath, Color baseGamma, string opaPath, Tex opaT, float opaVal, out int w, out int h)
        {
            w = h = 0;
            var op = ReadPixelsRaw(opaPath, false, out int ow, out int oh);
            if (op == null) return null;
            var bp = ReadPixelsRaw(basePath, true, out int bw, out int bh);
            w = bp != null ? bw : ow; h = bp != null ? bh : oh;
            var outPx = new Color32[w * h];
            var bc = (Color32)baseGamma;
            int ch = opaT?.ch == "g" ? 1 : opaT?.ch == "b" ? 2 : opaT?.ch == "a" ? 3 : 0;
            bool inv = opaT != null && opaT.invert;
            for (int y = 0; y < h; y++)
            {
                int oy = oh == h ? y : Math.Min(oh - 1, y * oh / h);
                for (int x = 0; x < w; x++)
                {
                    int ox = ow == w ? x : Math.Min(ow - 1, x * ow / w);
                    var o = op[oy * ow + ox];
                    byte a = ch == 1 ? o.g : ch == 2 ? o.b : ch == 3 ? o.a : o.r;
                    if (inv) a = (byte)(255 - a);
                    if (opaVal < 0.999f) a = (byte)Mathf.RoundToInt(a * Mathf.Clamp01(opaVal));
                    var c = bp != null ? bp[y * w + x] : bc;
                    c.a = a;
                    outPx[y * w + x] = c;
                }
            }
            return outPx;
        }

        /// <summary>オパシティのテクスチャがあれば、ベースカラー + アルファの画像を作って返す（無ければ null）</summary>
        static Texture2D BaseWithOpacity(Dictionary<string, object> cm, string dir, string outDir, string tile, Tex bcT, Color baseGamma)
        {
            var opa = D(cm, "opacity"); var opT = opa != null ? TexOf(opa) : null;
            if (opT == null) return null;
            float ov = opa.TryGetValue("value", out var o) ? Num(o, 1) : 1;
            var name = FileName(cm, null) + "_BaseAlpha" + (tile != null ? "." + tile : "") + ".png";
            try
            {
                return PackBaseAlpha(outDir + "/" + name, bcT != null ? Resolve(dir, bcT.file, tile) : null, baseGamma,
                                     Resolve(dir, opT.file, tile), opT, ov);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] オパシティをアルファに詰められません: " + e.Message); return null; }
        }

        // 透過の設定（パイプラインごとのプロパティ・キーワード）
        static void SetCutout(Material m, Pipe pipe)
        {
            SetF(m, "_Cutoff", 0.5f); SetF(m, "_AlphaCutoff", 0.5f);
            if (pipe == Pipe.Builtin) SetF(m, "_Mode", 1);
            else if (pipe == Pipe.Urp) SetF(m, "_AlphaClip", 1);
            else SetF(m, "_AlphaCutoffEnable", 1);
            m.EnableKeyword("_ALPHATEST_ON");
            m.SetOverrideTag("RenderType", "TransparentCutout");
            m.renderQueue = (int)RenderQueue.AlphaTest;
        }

        static void SetTransparent(Material m, Pipe pipe, bool premultiply)
        {
            if (pipe == Pipe.Urp)
            {
                m.SetFloat("_Surface", 1); SetF(m, "_Blend", premultiply ? 1 : 0);
                m.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
                if (premultiply) m.EnableKeyword("_ALPHAPREMULTIPLY_ON");
                m.SetFloat("_ZWrite", 0);
                m.SetFloat("_SrcBlend", premultiply ? (float)BlendMode.One : (float)BlendMode.SrcAlpha);
                m.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                m.SetShaderPassEnabled("DepthOnly", false); m.SetShaderPassEnabled("ShadowCaster", false);
            }
            else if (pipe == Pipe.Builtin)
            {
                // Standard の Transparent（プリマルチプライ。反射は残る）/ Fade
                m.SetFloat("_Mode", premultiply ? 3 : 2);
                m.EnableKeyword(premultiply ? "_ALPHAPREMULTIPLY_ON" : "_ALPHABLEND_ON");
                m.SetFloat("_ZWrite", 0);
                m.SetFloat("_SrcBlend", premultiply ? (float)BlendMode.One : (float)BlendMode.SrcAlpha);
                m.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
            }
            else
            {
                SetF(m, "_SurfaceType", 1); SetF(m, "_BlendMode", premultiply ? 4 : 0);
                m.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            }
            m.SetOverrideTag("RenderType", "Transparent");
            m.renderQueue = (int)RenderQueue.Transparent;
        }

        // URP はキーワード・ブレンド・パスの整合を URP 自身の関数（BaseShaderGUI.SetMaterialKeywords + LitGUI）に任せる。
        // URP のバージョンでキーワードが変わる（Unity 6 の Lit には _ALPHAPREMULTIPLY_ON が無いなど）ため。無ければ上の手設定のまま
        static void ValidateUrp(Material m)
        {
            try
            {
                Type baseGui = null, litGui = null;
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    if (!asm.GetName().Name.StartsWith("Unity.RenderPipelines.Universal.Editor")) continue;
                    baseGui = baseGui ?? asm.GetType("UnityEditor.BaseShaderGUI", false);
                    litGui = litGui ?? asm.GetType("UnityEditor.Rendering.Universal.ShaderGUI.LitGUI", false);
                }
                var set = baseGui?.GetMethods(System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public)
                                  .FirstOrDefault(x => x.Name == "SetMaterialKeywords" && x.GetParameters().Length == 3);
                var lit = litGui?.GetMethod("SetMaterialKeywords", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public, null, new[] { typeof(Material) }, null);
                if (set == null) return;
                Action<Material> litFn = lit != null ? (Action<Material>)Delegate.CreateDelegate(typeof(Action<Material>), lit) : null;
                set.Invoke(null, new object[] { m, litFn, null });
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] URP のマテリアル設定を整えられません: " + e.Message); }
        }

        // HDRP はキーワード・パスの整合を HDRP 自身の関数（HDMaterial.ValidateMaterial）に任せる（無ければ何もしない）
        static void ValidateHdrp(Material m)
        {
            try
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    var t = asm.GetType("UnityEditor.Rendering.HighDefinition.HDMaterial", false);
                    var mi = t?.GetMethod("ValidateMaterial", new[] { typeof(Material) });
                    if (mi != null) { mi.Invoke(null, new object[] { m }); return; }
                }
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] HDRP のマテリアル設定を整えられません: " + e.Message); }
        }

        // ---------------- マテリアル ----------------

        // ---------------- 設定（プロジェクトごと: ProjectSettings/StockPasteUSD.json） ----------------
        public enum Mode { Auto, LilToon, Lit, Template, Toon }
        [Serializable] class SettingsData { public string material_mode = "Auto"; public string template = ""; public bool humanoid = true; public bool include_hidden = false; }
        const string SettingsPath = "ProjectSettings/StockPasteUSD.json";
        static SettingsData Load()
        {
            try { if (File.Exists(SettingsPath)) return JsonUtility.FromJson<SettingsData>(File.ReadAllText(SettingsPath)) ?? new SettingsData(); }
            catch { }
            return new SettingsData();
        }
        static void Save(SettingsData d) { try { File.WriteAllText(SettingsPath, JsonUtility.ToJson(d, true)); } catch { } }
        public static Mode MaterialMode
        {
            get { return Enum.TryParse(Load().material_mode, out Mode m) ? m : Mode.Auto; }
            set { var d = Load(); d.material_mode = value.ToString(); Save(d); }
        }
        /// 非表示のオブジェクトも読み込む（オフなら捨てる。大きな背景で速い）
        public static bool IncludeHidden
        {
            get { return Load().include_hidden; }
            set { var d = Load(); d.include_hidden = value; Save(d); }
        }
        /// 人型のキャラクターなら Humanoid の Avatar を作る
        public static bool Humanoid
        {
            get { return Load().humanoid; }
            set { var d = Load(); d.humanoid = value; Save(d); }
        }
        public static Material Template
        {
            get { var p = Load().template; return string.IsNullOrEmpty(p) ? null : AssetDatabase.LoadAssetAtPath<Material>(p); }
            set { var d = Load(); d.template = value ? AssetDatabase.GetAssetPath(value) : ""; Save(d); }
        }
        /// <summary>lilToon（今のパイプラインで使えるときだけ。lilToon がパイプラインに合わせて組み直されていないとピンクになる）</summary>
        public static Shader LilShader() { var s = Shader.Find("lilToon"); return Usable(s) ? s : null; }
        /// <summary>同梱のトゥーン（ビルトイン / URP 用。HDRP では使えない）</summary>
        public static Shader ToonShader()
        {
            if (Pipeline() == Pipe.Hdrp) return null;
            var sh = Shader.Find("StockPasteUSD/Toon");
            return Usable(sh) ? sh : null;
        }

        // lilToon のレンダリングモード設定（lilToon エディタの関数をリフレクションで呼ぶ。無ければ何もしない）
        static void LilSetup(Material m, string renderingMode, bool outline)
        {
            try
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    if (!asm.GetName().Name.StartsWith("lilToon")) continue;
                    foreach (var tn in new[] { "lilToon.lilMaterialConvertUtility", "lilToon.lilMaterialUtils" })
                    {
                        var t = asm.GetType(tn);
                        if (t == null) continue;
                        var mi = t.GetMethods(System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic)
                                  .FirstOrDefault(x => x.Name == "SetupMaterialWithRenderingMode" && x.GetParameters().Length == 7);
                        if (mi == null) continue;
                        var ps = mi.GetParameters();
                        var sn = m.shader ? m.shader.name : "";
                        var rm = Enum.Parse(ps[1].ParameterType, renderingMode);
                        mi.Invoke(null, new object[] {
                            m, rm, Enum.Parse(ps[2].ParameterType, "Normal"),
                            outline, sn.Contains("Lite"), sn.Contains("Tessellation"), sn.Contains("Multi") });
                        // この関数はシェーダー・描画順だけを変える。インスペクター（と Multi のキーワード）が見る「描画モード」の値も合わせる
                        // （lilToon の GUI と同じ: 不透明 0 / カットアウト 1 / 半透明 2）
                        SetF(m, "_TransparentMode", Convert.ToInt32(rm));
                        return;
                    }
                }
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] lilToon の設定関数を呼べませんでした: " + e.Message); }
        }

        // lilToon Multi は「使う機能」をシェーダーキーワードで切り替える。プロパティ（_UseBumpMap など）を変えたら
        // lilToon 自身の関数でキーワードを合わせる（.mat を新しく作ったときは lilToon の読み込み処理が合わせるが、
        // 同じ .mat の作り直しでは合わないまま残り、ノーマルや発光が効かない / 残る）
        static void LilSyncKeywords(Material m)
        {
            if (!m || !m.shader || !m.shader.name.Contains("lilToon") || !m.shader.name.Contains("Multi")) return;
            try
            {
                foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    if (!asm.GetName().Name.StartsWith("lilToon")) continue;
                    var t = asm.GetType("lilToon.lilMaterialUtils");
                    var mi = t?.GetMethod("SetupMultiMaterial", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic,
                                          null, new[] { typeof(Material) }, null);
                    if (mi != null) { mi.Invoke(null, new object[] { m }); return; }
                }
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] lilToon のキーワードを合わせられません: " + e.Message); }
        }

        // ---------------- 部位ごとのテンプレート ----------------
        // テンプレートと同じフォルダに、部位と同じ名前のマテリアル（hair_m → hair.mat、face_1 → face.mat、M_4 → M_4.mat）があれば、
        // その部位はそれを複製する（体のマテリアル 1 つを髪・顔にも使うと、影色・リム・ノーマル・発光などの部位ごとの設定が消える）
        // 名前の末尾の連番・SG・_mat などを外した部位のキー（全角の名前もそのまま比べる。1 文字の「髪」「顔」も部位として扱う）
        static string PartKey(string n)
        {
            n = Regex.Replace(n ?? "", @"\s*\(Instance\)$", "");
            n = n.Substring(n.LastIndexOf(':') + 1);                       // Maya の名前空間
            while (true)
            {
                var s = Regex.Replace(n, @"(?i)(?:[_\-. ]?\d+|[_\-. ]?sg|[_\-. ](?:m|mat|mtl|material|マテリアル|材質))$", "");
                if (s == n || UKey(s).Length < (Regex.IsMatch(s, @"[^\x00-\x7f]") ? 1 : 2)) break;
                n = s;
            }
            return UKey(n);
        }

        static Material PartTemplate(Dictionary<string, object> cm, Material template)
        {
            if (template == null || cm.ContainsKey("_default")) return null;
            var name = cm.TryGetValue("name", out var nn) ? nn as string : null;
            if (string.IsNullOrEmpty(name) || UKey(name).Length == 0) return null;
            var tp = AssetDatabase.GetAssetPath(template);
            if (string.IsNullOrEmpty(tp)) return null;
            var dir = Path.GetDirectoryName(tp).Replace('\\', '/');
            var mats = AssetDatabase.FindAssets("t:Material", new[] { dir })
                .Select(AssetDatabase.GUIDToAssetPath)
                .Where(p => Path.GetDirectoryName(p).Replace('\\', '/') == dir)
                .Select(p => AssetDatabase.LoadAssetAtPath<Material>(p))
                .Where(x => x != null && Usable(x.shader)).ToList();
            var exact = mats.Where(x => UKey(x.name) == UKey(name)).ToList();
            if (exact.Count == 1) return exact[0];
            var pk = PartKey(name);
            if (pk.Length == 0) return null;
            var near = mats.Where(x => PartKey(x.name) == pk).ToList();
            return near.Count == 1 ? near[0] : null;
        }

        /// <summary>このマテリアルの元にするテンプレート（部位のマテリアルがあればそれ）。
        /// keep: 部位のマテリアルのベースカラーがストックと同じ画像（UV も同じ）なので、ノーマル・マスク類もそのまま使ってよい</summary>
        static Material ResolveTemplate(Dictionary<string, object> cm, Material template, string dir, string tile, out bool keep)
        {
            keep = false;
            if (template == null) return null;
            var part = PartTemplate(cm, template);
            if (part == null) return template;
            var bc0 = D(cm, "base_color"); var bcT0 = bc0 != null ? TexOf(bc0) : null;
            keep = bcT0 != null && SameImage(MainTexOf(part), Resolve(dir, bcT0.file, tile));
            if (part != template) Debug.Log("[StockPasteUSD] 「" + (cm.TryGetValue("name", out var pn) ? pn : "") + "」は部位のテンプレート " + part.name + " を使います" + (keep ? "（ノーマル・マスクも）" : ""));
            return part;
        }

        // テンプレートの複製から、メッシュ固有のテクスチャ（UV が違うかもしれないもの）を外す。
        // lilToon のマットキャップ（UV を使わない）と、ディザ（画面）のテクスチャは残す
        static void StripTextures(Material m)
        {
            foreach (var p in m.GetTexturePropertyNames())
                if (m.HasProperty(p) && !(p.Contains("MatCap") && !p.Contains("Mask")) && p != "_DitherTex") m.SetTexture(p, null);
        }

        // 部位のマテリアルのベースカラーの画像が、ストックの画像と同じ中身か（同じなら UV も同じなので、ノーマルやマスクもそのまま使える）
        static bool SameImage(Texture tex, string stockAssetPath)
        {
            try
            {
                if (!tex || stockAssetPath == null || !File.Exists(stockAssetPath)) return false;
                var p = AssetDatabase.GetAssetPath(tex);
                if (string.IsNullOrEmpty(p) || !File.Exists(p)) return false;
                if (Path.GetFullPath(p) == Path.GetFullPath(stockAssetPath)) return true;
                var a = new FileInfo(p); var b = new FileInfo(stockAssetPath);
                if (a.Length != b.Length) return false;
                using (var sha = System.Security.Cryptography.SHA1.Create())
                {
                    byte[] ha, hb;
                    using (var fa = File.OpenRead(p)) ha = sha.ComputeHash(fa);
                    using (var fb = File.OpenRead(stockAssetPath)) hb = sha.ComputeHash(fb);
                    return ha.SequenceEqual(hb);
                }
            }
            catch { return false; }
        }

        static void SetF(Material m, string p, float v) { if (m.HasProperty(p)) m.SetFloat(p, v); }
        static void SetC(Material m, string p, Color v) { if (m.HasProperty(p)) m.SetColor(p, v); }

        /// <summary>HDRP の発光: 共通マテリアルの画像の値 1 = 683 nit（ライトの換算 lights.py K_LM と同じ尺度）</summary>
        const float HdrpNitsPerUnit = 683f;

        /// <summary>発光の色を入れる（gamma = sRGB の色）。[HDR] の色プロパティ（URP / ビルトインの _EmissionColor、HDRP の _EmissiveColor）は
        /// SetColor の値がそのままシェーダーに渡る（sRGB → リニアの変換が無い）ので、リニアの値を入れる。
        /// 実測（2026-12-17 Unity 6000.6 URP）: sRGB のまま入れると発光 0.5 が画素値 0.735 になっていた</summary>
        static void SetEmissive(Material m, string p, Color gamma)
        {
            if (!m.HasProperty(p)) return;
            bool hdr = false;
            try
            {
                int i = m.shader.FindPropertyIndex(p);
                hdr = i >= 0 && (m.shader.GetPropertyFlags(i) & UnityEngine.Rendering.ShaderPropertyFlags.HDR) != 0;
            }
            catch { }
            m.SetColor(p, hdr ? gamma.linear : gamma);
        }
        static void SetT(Material m, string p, Texture v) { if (m.HasProperty(p)) m.SetTexture(p, v); }

        // トゥーン用の既定値（リファレンスのキャラクター設定: 両面・1影・リム・アウトライン）
        static void LilPreset(Material m)
        {
            SetF(m, "_Cull", 0);
            SetF(m, "_UseShadow", 1); SetF(m, "_ShadowStrength", 1); SetF(m, "_ShadowBorder", 0.5f); SetF(m, "_ShadowBlur", 0.1f);
            SetC(m, "_ShadowColor", new Color(1f, 0.9103774f, 0.9189129f, 1f));
            SetC(m, "_ShadowBorderColor", new Color(1f, 0.7882353f, 0.85423166f, 1f));
            SetC(m, "_Shadow2ndColor", new Color(0.9622641f, 0.9123354f, 0.949125f, 1f)); SetF(m, "_Shadow2ndBorder", 0.45f);
            SetF(m, "_ShadowMainStrength", 0); SetF(m, "_ShadowEnvStrength", 0); SetF(m, "_ShadowReceive", 1);
            SetF(m, "_UseRim", 1); SetC(m, "_RimColor", new Color(1f, 1f, 1f, 0.325f));
            SetF(m, "_LightMinLimit", 0.05f); SetF(m, "_LightMaxLimit", 1f);
            SetF(m, "_OutlineWidth", 0.1f); SetC(m, "_OutlineColor", new Color(0.20754719f, 0.20754719f, 0.20754719f, 1f));
        }

        /// <summary>発光するか。強さ（emission_weight。書かれていなければ画像があるとき 1）が 0 より大きく、
        /// 画像が読めるか色が黒でないとき。色（sRGB）は、画像があれば白 × 強さ、無ければ色 × 強さ</summary>
        static bool Emission(Dictionary<string, object> cm, string dir, string tile, out Color gamma, out Texture2D tex)
        {
            gamma = Color.black; tex = null;
            var ec = D(cm, "emission_color"); var ecT = ec != null ? TexOf(ec) : null;
            var ew = D(cm, "emission_weight");
            float w = ew != null && ew.TryGetValue("value", out var wo) ? Num(wo, 0) : ecT != null ? 1 : 0;
            if (w <= 0) return false;
            if (ecT != null) tex = LoadColor(Resolve(dir, ecT.file, tile), ecT);
            var c = tex != null ? Color.white : ec != null && ec.TryGetValue("value", out var v) ? Col(v, Color.white) : Color.white;
            c *= w; c.a = 1;
            if (tex == null && c.maxColorComponent <= 0) return false;
            gamma = c.gamma;
            return true;
        }

        static bool IsTransparent(Dictionary<string, object> cm, out float alpha)
        {
            var opa = D(cm, "opacity");
            // 画像がつながっているときの値は意味が無い（画像で上書き。DCC によっては 0 のまま）
            alpha = opa != null && TexOf(opa) == null && opa.TryGetValue("value", out var ov) ? Num(ov, 1) : 1;
            // トランスミッション（ガラスなど）: トゥーンには屈折が無いので、Lit の URP / ビルトインと同じく半透明にする
            var tw = D(cm, "transmission_weight");
            float twv = tw != null && tw.TryGetValue("value", out var two) ? Num(two, 0) : 0;
            if (twv > 0.01f) alpha = Mathf.Min(alpha, Mathf.Max(0.1f, 1 - twv));
            return alpha < 0.999f || (opa != null && TexOf(opa) != null);
        }

        // lilToon（またはテンプレートを複製したマテリアル）にテクスチャと値を流し込む
        // template: 複製の元（部位のテンプレートは ResolveTemplate で選んだもの）。keepPartTex: その部位のノーマル・マスク類を残す
        static Material BuildToon(Dictionary<string, object> cm, string dir, string outDir, string tile, Material template, bool builtinToon = false, bool keepPartTex = false)
        {
            Material m;
            bool transparent = IsTransparent(cm, out var alpha);
            if (builtinToon)
            {
                m = new Material(ToonShader());
                LilPreset(m);
                if (transparent)
                {
                    m.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha); m.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
                    m.SetFloat("_ZWrite", 0); m.SetOverrideTag("RenderType", "Transparent"); m.renderQueue = (int)RenderQueue.Transparent;
                    m.SetFloat("_OutlineWidth", 0);
                }
            }
            else if (template != null)
            {
                m = new Material(template);
                // テンプレート固有のマスク類（メッシュごとに違うもの）は外す。マットキャップなど汎用のものは残す
                // （同じ部位の、同じ画像を使うマテリアルなら UV も同じなので全部残す）
                if (!keepPartTex) StripTextures(m);
                bool opaTex = D(cm, "opacity") is Dictionary<string, object> od && TexOf(od) != null;   // 画像のオパシティは下でカットアウトにする
                if (transparent && (!opaTex || alpha < 0.999f) && m.renderQueue < 2450) LilSetup(m, "Transparent", m.shader.name.Contains("Outline"));
            }
            else
            {
                m = new Material(LilShader());
                LilPreset(m);
                LilSetup(m, transparent ? "Transparent" : "Opaque", true);
                LilPreset(m);   // シェーダーが差し替わったあとにもう一度
            }
            m.name = FileName(cm, tile);

            var bc = D(cm, "base_color"); var bcT = bc != null ? TexOf(bc) : null;
            var col = bc != null && bc.TryGetValue("value", out var bcv) ? Col(bcv, Color.white) : Color.white;
            if (bcT != null) col = Color.white;
            var cg = col.gamma; cg.a = alpha;
            if (template == null || bcT == null || alpha < 0.999f) SetC(m, "_Color", cg);
            // オパシティのテクスチャはベースカラーのアルファに詰める（lilToon はカットアウトにする）
            var main = BaseWithOpacity(cm, dir, outDir, tile, bcT, bcT != null ? Color.white : cg);
            // ただし全体も半透明（オパシティの値 < 1・トランスミッション）なら半透明のまま（Lit と同じ）
            bool semi = alpha < 0.999f;
            if (main != null && !builtinToon && template == null && !semi) { LilSetup(m, "Cutout", true); LilPreset(m); }
            else if (main != null && template != null && m.renderQueue < 2450 && !semi) LilSetup(m, "Cutout", m.shader.name.Contains("Outline"));
            if (main == null) main = bcT != null ? LoadColor(Resolve(dir, bcT.file, tile), bcT) : null;
            foreach (var p in new[] { "_MainTex", "_BaseMap", "_BaseColorMap" }) SetT(m, p, main);

            var nr = D(cm, "normal"); var nrT = nr != null ? TexOf(nr) : null;
            var ntex = nrT != null ? LoadNormal(nr, nrT, dir, tile) : null;
            if (ntex != null)
            {
                SetT(m, "_BumpMap", ntex);
                SetF(m, "_BumpScale", nr.TryGetValue("strength", out var sv) ? Num(sv, 1) : 1);
                SetF(m, "_UseBumpMap", 1);
            }
            else if (!keepPartTex) SetF(m, "_UseBumpMap", 0);   // 同じ部位のマテリアルなら、そのノーマルのまま

            if (Emission(cm, dir, tile, out var eg, out var etex))
            {
                SetF(m, "_UseEmission", 1);
                SetEmissive(m, "_EmissionColor", eg);
                SetT(m, "_EmissionMap", etex);
            }
            else if (!keepPartTex) { SetF(m, "_UseEmission", 0); SetC(m, "_EmissionColor", Color.black); SetT(m, "_EmissionMap", null); }   // 同じ部位のマテリアルなら、その発光のまま

            // トゥーンでは反射は基本オフ。メタルの指定があるときだけ反射を有効にする（スムースネス = 1 - ラフネス）
            var me = D(cm, "metalness"); var meT = me != null ? TexOf(me) : null;
            float metal = me != null && me.TryGetValue("value", out var mv) ? Num(mv, 0) : 0;
            var ro = D(cm, "specular_roughness");
            float rough = ro != null && ro.TryGetValue("value", out var rv) ? Num(rv, 0.5f) : 0.5f;
            if (metal > 0.001f || meT != null)
            {
                SetF(m, "_UseReflection", 1); SetF(m, "_Metallic", meT != null ? 1 : metal); SetF(m, "_Smoothness", 1 - rough);
                if (meT != null) SetT(m, "_MetallicGlossMap", LoadTex(Resolve(dir, meT.file, tile), DataSrgb(meT), false));
            }
            else if (template == null) SetF(m, "_UseReflection", 0);

            LilSyncKeywords(m);
            return SaveMat(m, outDir + "/" + m.name + ".mat");
        }

        /// <summary>.mat のファイル名（拡張子なし）。同じ名前で中身の違うマテリアルが同じストックにあるときは、
        /// 呼び出し側が cm["_file"] に重ならない名前を入れておく（UniqueFileNames）</summary>
        static string FileName(Dictionary<string, object> cm, string tile)
        {
            var b = cm.TryGetValue("_file", out var f) && f is string fs && fs.Length > 0 ? fs
                  : Safe(cm.TryGetValue("name", out var n) ? n as string : "material");
            return b + (tile != null ? "_" + tile : "");
        }

        /// <summary>ストックの各マテリアル（キー → 共通マテリアル）に、重ならない .mat の名前を付ける（cm["_file"]）。
        /// 名前が同じでも中身が違うもの（Maya の名前空間違いの aiStandardSurface1 など）は、ストックのキー（SG の名前）で分ける</summary>
        internal static void UniqueFileNames(IEnumerable<KeyValuePair<string, Dictionary<string, object>>> mats)
        {
            var list = mats.ToList();
            string Base(Dictionary<string, object> cm, string key) => Safe(cm.TryGetValue("name", out var n) && n is string s && s.Length > 0 ? s : key);
            var count = list.GroupBy(kv => Base(kv.Value, kv.Key).ToLowerInvariant()).ToDictionary(g => g.Key, g => g.Count());
            var used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var kv in list)
            {
                var b = Base(kv.Value, kv.Key);
                var f = count[b.ToLowerInvariant()] > 1 ? Safe(kv.Key) : b;
                var u = f; int i = 2;
                while (!used.Add(u)) u = f + "_" + i++;
                kv.Value["_file"] = u;
            }
        }

        // 同じストックを何度ペーストしても同じマテリアルアセットを使う（増え続けないように、中身だけ更新する）
        /// <summary>Unity から来たマテリアルを元どおりに: 同じプロジェクトに元のマテリアルがあればそれ、
        /// 無ければ同じシェーダーで全設定（EditorJsonUtility の内容）を入れ直す。シェーダーが無ければ null（標準で組む）</summary>
        public static bool NativeEnabled
        {
            get => EditorPrefs.GetBool("StockPasteUSD.NativeMaterials", true);
            set => EditorPrefs.SetBool("StockPasteUSD.NativeMaterials", value);
        }

        static Material Native(Dictionary<string, object> cm, string stockAssetDir, string outDir)
        {
            var nat = D(cm, "native");
            if (nat == null || !(nat.TryGetValue("app", out var app) && app as string == "unity")) return null;
            string Str(string k) => nat.TryGetValue(k, out var v) ? v as string ?? "" : "";
            var shaderName = Str("shader");
            var guid = Str("guid");
            if (guid.Length > 0)
            {
                var p = AssetDatabase.GUIDToAssetPath(guid);
                var orig = string.IsNullOrEmpty(p) ? null : AssetDatabase.LoadAssetAtPath<Material>(p);
                if (orig != null && Usable(orig.shader) && orig.shader.name == shaderName) return orig;
            }
            var sh = Shader.Find(shaderName);
            if (!Usable(sh)) return null;      // 別のパイプラインのシェーダー（ビルトインに URP Lit など）はピンクになるので、標準の規則で組む
            var m = new Material(sh);
            var json = Str("json");
            if (json.Length > 0) EditorJsonUtility.FromJsonOverwrite(json, m);
            if (m.shader != sh) m.shader = sh;
            if (nat.TryGetValue("files", out var fo) && fo is List<object> files)
            {
                foreach (var f in files.OfType<Dictionary<string, object>>())
                {
                    string FS(string k) => f.TryGetValue(k, out var v) ? v as string ?? "" : "";
                    bool FB(string k) => f.TryGetValue(k, out var v) && v is bool b && b;
                    var prop = FS("prop");
                    if (!m.HasProperty(prop)) continue;
                    Texture tex = null;
                    var tg = FS("guid");
                    if (tg.Length > 0)
                    {
                        var tp = AssetDatabase.GUIDToAssetPath(tg);
                        if (!string.IsNullOrEmpty(tp)) tex = AssetDatabase.LoadAssetAtPath<Texture>(tp);
                    }
                    if (tex == null && FS("bundled").Length > 0)
                    {
                        var ap = (stockAssetDir.Replace('\\', '/') + "/" + FS("bundled").TrimStart('.', '/')).Replace("//", "/");
                        if (File.Exists(ap))
                        {
                            if (!(AssetImporter.GetAtPath(ap) is TextureImporter)) AssetDatabase.ImportAsset(ap, ImportAssetOptions.ForceSynchronousImport);
                            if (AssetImporter.GetAtPath(ap) is TextureImporter ti)
                            {
                                var type = FB("normal") ? TextureImporterType.NormalMap : TextureImporterType.Default;
                                if (ti.textureType != type || ti.sRGBTexture != FB("srgb") || ti.alphaIsTransparency != FB("alpha"))
                                {
                                    ti.textureType = type; ti.sRGBTexture = FB("srgb"); ti.alphaIsTransparency = FB("alpha");
                                    ti.SaveAndReimport();
                                }
                            }
                            tex = AssetDatabase.LoadAssetAtPath<Texture>(ap);
                        }
                    }
                    if (tex != null) m.SetTexture(prop, tex);
                }
            }
            m.name = FileName(cm, null);
            return SaveMat(m, outDir + "/" + m.name + ".mat");
        }

        static Material SaveMat(Material m, string path)
        {
            var existing = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (existing != null)
            {
                // 同じ .mat を上書きする。トゥーン ⇔ Lit の切り替えは Undo で前のシェーダー・設定に戻せるように記録する
                // （同じシェーダーの作り直しまで記録すると、Undo / Redo のたびに .mat が書き直される）
                if (existing.shader != m.shader) Undo.RecordObject(existing, "Stock Paste USD: マテリアルを更新");
                existing.shader = m.shader;
                existing.CopyPropertiesFromMaterial(m);
                existing.shaderKeywords = m.shaderKeywords;
                existing.renderQueue = m.renderQueue;
                EditorUtility.SetDirty(existing);
                UnityEngine.Object.DestroyImmediate(m);
                return existing;
            }
            AssetDatabase.CreateAsset(m, path);
            return m;
        }

        static Texture2D LoadNormal(Dictionary<string, object> nr, Tex nrT, string dir, string tile)
        {
            var path = Resolve(dir, nrT.file, tile);
            bool flip = nr.TryGetValue("flip_y", out var fy) && fy is bool fb && fb;
            // 緑の反転はテクスチャの読み込み設定なので、同じ画像を DirectX 形式と OpenGL 形式の両方で使うと取り合いになる
            // （テクスチャのキャッシュは中身で共有される）。DirectX 形式は「名前_dx」のコピーを読む
            if (flip && path != null && File.Exists(path))
            {
                var dx = Path.Combine(Path.GetDirectoryName(path), Path.GetFileNameWithoutExtension(path) + "_dx" + Path.GetExtension(path)).Replace('\\', '/');
                if (!File.Exists(dx) || File.GetLastWriteTimeUtc(dx) < File.GetLastWriteTimeUtc(path))
                {
                    File.Copy(path, dx, true);
                    AssetDatabase.ImportAsset(dx, ImportAssetOptions.ForceSynchronousImport);
                }
                path = dx;
            }
            // 先に読み込んで（新しくコピーした画像は、ここで初めて読み込み設定ができる）から、緑の反転を合わせる
            path = RoleAlt(path, false, true);
            var tex = LoadTex(path, false, true);
            var imp = path != null ? AssetImporter.GetAtPath(path) as TextureImporter : null;
            if (imp != null)
            {
                // Unity は OpenGL 形式（Y+）。DirectX 形式なら緑を反転して読み込む
                var prop = typeof(TextureImporter).GetProperty("flipGreenChannel");
                if (prop != null && (bool)prop.GetValue(imp) != flip)
                {
                    prop.SetValue(imp, flip); imp.SaveAndReimport();
                    tex = AssetDatabase.LoadAssetAtPath<Texture2D>(path);
                }
            }
            return tex;
        }

        enum Pipe { Builtin, Urp, Hdrp }

        static Pipe Pipeline()
        {
            var rp = GraphicsSettings.currentRenderPipeline;
            if (rp == null) return Pipe.Builtin;
            return rp.GetType().Name.Contains("HD") ? Pipe.Hdrp : Pipe.Urp;
        }

        /// <summary>このペーストで使うマテリアルの種類。自動のときは、キャラ（ボーン付きスキン）だけトゥーン、背景・小物は標準 Lit</summary>
        enum Kind { Lit, Lil, Tmpl, Toon }
        // トゥーンが使えないとき: lilToon → 同梱トゥーン → 標準 Lit の順に代わりを探す
        static Kind AnyToon() => LilShader() != null ? Kind.Lil : ToonShader() != null ? Kind.Toon : Kind.Lit;

        /// <summary>テンプレートが使えるか。今のパイプラインで動かないシェーダー（URP のプロジェクトに Standard など）は
        /// 複製してもピンクになるので、テンプレートが無いときと同じに組む</summary>
        internal static bool TemplateUsable(out string why)
        {
            why = null;
            var t = Template;
            if (t == null) return false;
            if (!Usable(t.shader)) { why = "テンプレート「" + t.name + "」のシェーダー（" + (t.shader ? t.shader.name : "なし") + "）はこのプロジェクトでは使えません。テンプレート無しで組みます"; return false; }
            return true;
        }
        static bool _warned;
        static bool TemplateOk()
        {
            var ok = TemplateUsable(out var why);
            if (why != null && !_warned) { Debug.LogWarning("[StockPasteUSD] " + why); _warned = true; }
            return ok;
        }

        static Kind Decide(bool character)
        {
            var mode = MaterialMode;
            if (mode == Mode.Lit) return Kind.Lit;
            if (mode == Mode.Template) return TemplateOk() ? Kind.Tmpl : character ? AnyToon() : Kind.Lit;
            if (mode == Mode.LilToon) return AnyToon();
            if (mode == Mode.Toon) return ToonShader() != null ? Kind.Toon : AnyToon();
            if (!character) return Kind.Lit;
            return TemplateOk() ? Kind.Tmpl : AnyToon();
        }

        static Material Build(Dictionary<string, object> cm, string stockAssetDir, string outDir, string tile, Kind kind)
        {
            if (kind == Kind.Tmpl)
            {
                // テンプレート（部位のマテリアルがあればそれ）のシェーダーの種類で組み方を選ぶ: lilToon はトゥーン、それ以外は Lit と同じ入力に入れる
                var src = ResolveTemplate(cm, Template, stockAssetDir, tile, out var keep);
                if (src != null && Usable(src.shader))
                    return FamOf(src.shader) == Fam.Lil ? BuildToon(cm, stockAssetDir, outDir, tile, src, false, keep)
                                                        : BuildLit(cm, stockAssetDir, outDir, tile, src, keep);
                kind = AnyToon();
            }
            if (kind == Kind.Lil) return BuildToon(cm, stockAssetDir, outDir, tile, null);
            if (kind == Kind.Toon) return BuildToon(cm, stockAssetDir, outDir, tile, null, true);
            return BuildLit(cm, stockAssetDir, outDir, tile, null, false);
        }

        static Pipe PipeOf(Fam f) => f == Fam.Hdrp ? Pipe.Hdrp : f == Fam.Urp ? Pipe.Urp : Pipe.Builtin;

        /// <summary>Lit（Standard / URP Lit / HDRP Lit、テンプレートならそのシェーダー）で組む。
        /// 入れる先のプロパティはシェーダーの種類（FamOf）で決める。template: 複製の元（null ならパイプラインの Lit を新しく作る）</summary>
        static Material BuildLit(Dictionary<string, object> cm, string stockAssetDir, string outDir, string tile, Material template, bool keep)
        {
            Material m;
            if (template != null)
            {
                m = new Material(template);
                if (!keep) StripTextures(m);
            }
            else
            {
                var pipe0 = Pipeline();
                var shader = Shader.Find(pipe0 == Pipe.Urp ? "Universal Render Pipeline/Lit" : pipe0 == Pipe.Hdrp ? "HDRP/Lit" : "Standard");
                if (!Usable(shader))
                {
                    // パイプラインのシェーダーが見つからないとピンク（エラー）表示になるので、使えるものを探す
                    shader = new[] { "Universal Render Pipeline/Lit", "HDRP/Lit", "Standard" }.Select(Shader.Find).FirstOrDefault(Usable);
                    if (shader == null) { Debug.LogError("[StockPasteUSD] Lit シェーダーが見つかりません"); return null; }
                }
                m = new Material(shader);
            }
            var fam = FamOf(m.shader);
            var pipe = PipeOf(fam);
            m.name = FileName(cm, tile);

            var bc = D(cm, "base_color"); var bcT = bc != null ? TexOf(bc) : null;
            var col = bc != null && bc.TryGetValue("value", out var bcv) ? Col(bcv, Color.white) : Color.white;
            if (bcT != null) col = Color.white;           // テクスチャがあるときは色を掛けない（他のツールと同じ見た目にする）
            var colGamma = col.gamma;                      // Unity の色プロパティは sRGB で持つ
            var opa = D(cm, "opacity"); float alpha = opa != null && opa.TryGetValue("value", out var ov) ? Num(ov, 1) : 1;
            colGamma.a = alpha;
            string colorProp = ColorProp(m, fam);
            string mapProp = MainTexProp(m, fam);
            // トランスミッション（ガラスなど）: HDRP は屈折、URP / ビルトインには無いので、近い見た目（反射の残る半透明）にする
            var tw = D(cm, "transmission_weight");
            float twv = tw != null && tw.TryGetValue("value", out var two) ? Num(two, 0) : 0;
            bool transmission = twv > 0.01f;
            if (transmission && pipe != Pipe.Hdrp) colGamma.a = Mathf.Min(colGamma.a, Mathf.Max(0.1f, 1 - twv));
            // テンプレートの色（色味の調整）は、テクスチャがあるときはそのまま残す（lilToon のテンプレートと同じ）
            bool setColor = template == null || bcT == null || colGamma.a < 0.999f;
            if (setColor && colorProp != null) SetC(m, colorProp, colGamma);
            // オパシティのテクスチャ: ベースカラーのアルファに詰めて、アルファクリップで抜く
            var baseAlpha = BaseWithOpacity(cm, stockAssetDir, outDir, tile, bcT, bcT != null ? Color.white : colGamma);
            bool cutout = baseAlpha != null;
            Texture main = cutout ? baseAlpha : bcT != null ? LoadColor(Resolve(stockAssetDir, bcT.file, tile), bcT) : null;
            if (mapProp != null && (main != null || !keep)) SetT(m, mapProp, main);
            if (fam == Fam.Urp) SetT(m, "_MainTex", main);   // URP の隠しプロパティ（ライトマップ焼きなどで使う）
            if (cutout && colorProp != null && m.HasProperty(colorProp))
            {
                var c = m.GetColor(colorProp); c.a = 1; if (!transmission) m.SetColor(colorProp, c);
            }

            var me = D(cm, "metalness"); var meT = me != null ? TexOf(me) : null;
            float metal = me != null && me.TryGetValue("value", out var mv) ? Num(mv, 0) : 0;
            var ro = D(cm, "specular_roughness"); var roT = ro != null ? TexOf(ro) : null;
            float rough = ro != null && ro.TryGetValue("value", out var rv) ? Num(rv, 0.5f) : 0.5f;
            Texture2D packed = null;
            if ((meT != null || roT != null) && (fam == Fam.Std || fam == Fam.Urp || fam == Fam.Hdrp))
            {
                var metalTex = meT != null ? LoadTex(Resolve(stockAssetDir, meT.file, tile), DataSrgb(meT), false) : null;
                var roughTex = roT != null ? LoadTex(Resolve(stockAssetDir, roT.file, tile), DataSrgb(roT), false) : null;
                // UDIM の標準的な名前（名前.1001.png）にしておくと、他のツールに戻したときも UDIM として読まれる
                var baseName = FileName(cm, null) + (fam == Fam.Hdrp ? "_MaskMap" : "_MetalSmooth");
                packed = Pack(outDir + "/" + baseName + (tile != null ? "." + tile : "") + ".png", metalTex, meT, metal, roughTex, roT, rough, fam == Fam.Hdrp);
            }
            if (packed != null)
            {
                if (fam == Fam.Hdrp)
                {
                    m.SetTexture("_MaskMap", packed);
                    SetF(m, "_Metallic", 1); SetF(m, "_Smoothness", 1);
                    SetF(m, "_MetallicRemapMin", 0); SetF(m, "_MetallicRemapMax", 1);
                    SetF(m, "_SmoothnessRemapMin", 0); SetF(m, "_SmoothnessRemapMax", 1);
                    SetF(m, "_AORemapMin", 0); SetF(m, "_AORemapMax", 1);
                }
                else
                {
                    m.SetTexture("_MetallicGlossMap", packed);
                    SetF(m, "_Smoothness", 1); SetF(m, "_GlossMapScale", 1); SetF(m, "_Metallic", 1);
                    SetF(m, "_SmoothnessTextureChannel", 0);
                }
            }
            else
            {
                if (!keep) { SetT(m, "_MetallicGlossMap", null); SetT(m, "_MaskMap", null); }
                SetF(m, "_Metallic", metal);
                SetF(m, fam == Fam.Std ? "_Glossiness" : "_Smoothness", 1 - rough);
                if (fam == Fam.Std || fam == Fam.Urp) SetF(m, "_GlossMapScale", 1);
            }

            // スペキュラなし（specular_weight = 0、金属でない）: URP / ビルトインはハイライトと環境の映り込みを切る
            // （Lit はメタリックの流儀でスペキュラの強さを持たないため。HDRP は対応する切り替えが無いのでそのまま）
            var sw = D(cm, "specular_weight");
            bool noSpec = sw != null && TexOf(sw) == null && sw.TryGetValue("value", out var swv) && Num(swv, 1) <= 0.001f && metal <= 0.001f && meT == null;
            if (fam == Fam.Urp || fam == Fam.Std)
            {
                SetF(m, "_SpecularHighlights", noSpec ? 0 : 1);
                SetF(m, fam == Fam.Urp ? "_EnvironmentReflections" : "_GlossyReflections", noSpec ? 0 : 1);
                Kw(m, "_SPECULARHIGHLIGHTS_OFF", noSpec);
                Kw(m, fam == Fam.Urp ? "_ENVIRONMENTREFLECTIONS_OFF" : "_GLOSSYREFLECTIONS_OFF", noSpec);
            }

            var nr = D(cm, "normal"); var nrT = nr != null ? TexOf(nr) : null;
            string nProp = fam == Fam.Hdrp ? "_NormalMap" : m.HasProperty("_BumpMap") ? "_BumpMap" : m.HasProperty("_NormalMap") ? "_NormalMap" : null;
            if (nrT != null && nProp != null)
            {
                m.SetTexture(nProp, LoadNormal(nr, nrT, stockAssetDir, tile));
                float str = nr.TryGetValue("strength", out var sv) ? Num(sv, 1) : 1;
                SetF(m, nProp == "_NormalMap" ? "_NormalScale" : "_BumpScale", str);
            }

            string ep = fam == Fam.Hdrp ? "_EmissiveColor" : "_EmissionColor";
            string emProp = fam == Fam.Hdrp ? "_EmissiveColorMap" : "_EmissionMap";
            if (Emission(cm, stockAssetDir, tile, out var e, out var etex))   // e は sRGB。[HDR] のプロパティにはリニアで入れる（SetEmissive）
            {
                if (fam == Fam.Hdrp)
                {
                    // HDRP は物理単位。ライト（LightBuilder: 平行光源 = q × 683 lux）と同じ尺度にするため、画像の値 1 = 683 nit で入れる
                    // （Unreal と同じ。Unreal は実測で確認、_test\matrix\units_emission_sss.md）。HDRP の材質 UI と同じ形:
                    // _EmissiveColor = _EmissiveColorLDR（リニア）× _EmissiveIntensity（単位 Nits = 0）。HDRP 実機で確認（画素 1 = 683 nit の露出で 1.000 / 0.500、_test\matrix\lights_unity_hdrp.md）
                    var lin = e.linear; float k = Mathf.Max(lin.maxColorComponent, 1e-6f);
                    var ldr = new Color(lin.r / k, lin.g / k, lin.b / k, 1);
                    SetC(m, "_EmissiveColorLDR", ldr.gamma);
                    SetF(m, "_UseEmissiveIntensity", 1); SetF(m, "_EmissiveIntensityUnit", 0); SetF(m, "_EmissiveIntensity", k * HdrpNitsPerUnit);
                    m.SetColor(ep, new Color(ldr.r * k * HdrpNitsPerUnit, ldr.g * k * HdrpNitsPerUnit, ldr.b * k * HdrpNitsPerUnit, 1));
                }
                else SetEmissive(m, ep, e);
                SetT(m, emProp, etex);
                SetF(m, "_EmissionEnabled", 1);
                m.globalIlluminationFlags = MaterialGlobalIlluminationFlags.RealtimeEmissive;
            }
            else if (!keep && template != null)
            {
                // テンプレートの発光（マップは外したので、残すと面全体が光る）は消す。同じ部位のマテリアルならそのまま
                SetC(m, ep, Color.black); SetC(m, "_EmissiveColorLDR", Color.black); SetF(m, "_EmissionEnabled", 0);
                m.globalIlluminationFlags = MaterialGlobalIlluminationFlags.EmissiveIsBlack;
            }
            if (transmission)
            {
                if (pipe == Pipe.Hdrp)
                {
                    // HDRP: 透明 + 薄い屈折（Thin）。IOR と透過色も渡す
                    SetTransparent(m, pipe, false);
                    SetF(m, "_RefractionModel", 3);
                    var ior = D(cm, "specular_ior");
                    SetF(m, "_Ior", ior != null && ior.TryGetValue("value", out var iv) ? Num(iv, 1.5f) : 1.5f);
                    var tc = D(cm, "transmission_color");
                    SetC(m, "_TransmittanceColor", tc != null && tc.TryGetValue("value", out var tcv) ? Col(tcv, Color.white).gamma : Color.white);
                    if (colorProp != null && m.HasProperty(colorProp)) { var c2 = m.GetColor(colorProp); c2.a = Mathf.Clamp01(1 - twv); m.SetColor(colorProp, c2); }
                }
                else SetTransparent(m, pipe, true);
                if (cutout) { SetF(m, "_Cutoff", 0.5f); SetF(m, "_AlphaClip", 1); SetF(m, "_AlphaCutoffEnable", 1); m.EnableKeyword("_ALPHATEST_ON"); }
            }
            else if (cutout) SetCutout(m, pipe);
            else if (alpha < 0.999f) SetTransparent(m, pipe, pipe == Pipe.Builtin);
            // （不透明のストックは、テンプレートの描画モードのまま）
            SyncKeywords(m);
            var saved = SaveMat(m, outDir + "/" + m.name + ".mat");
            // HDRP の SSS: Diffusion Profile の参照はマテリアルのサブアセットとして付くので、保存したあとに付ける
            if (fam == Fam.Hdrp && !transmission && HdrpSubsurface(saved, cm, outDir)) { SyncKeywords(saved); EditorUtility.SetDirty(saved); }
            return saved;
        }

        static Type FindTypeAny(string full)
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(full, false);
                if (t != null) return t;
            }
            return null;
        }

        /// <summary>Burley の形のあてはめ s(A)（拡散面の透過、Christensen &amp; Burley 2015 の式 (6)）。d = 平均自由行程 / s。
        /// 出典: Blender Cycles intern/cycles/kernel/closure/bssrdf.h の bssrdf_burley_fitting（論文 http://graphics.pixar.com/library/ApproxBSSRDF/paper.pdf を引用）
        /// https://projects.blender.org/blender/blender/src/branch/main/intern/cycles/kernel/closure/bssrdf.h
        /// （Cycles はさらに「見た目の互換」のため 0.25/π を掛けるが、これは Cycles 独自なので使わない）</summary>
        static float BurleyS(float a) { a = Mathf.Clamp01(a); return 1.9f - a + 3.5f * (a - 0.8f) * (a - 0.8f); }

        /// <summary>HDRP の透過の厚みの範囲（mm）。マテリアルの _Thickness（0〜1）がこの範囲に写る。
        /// G バッファーの厚みは 8 ビットなので、範囲を広くすると細かさが落ちる（範囲 1000 mm・値 5 mm で明るさが約 5% ずれた。
        /// 実測 _test\matrix\sss_match.md）。50 mm = 0.2 mm 刻み。HDRP のインスペクターの厚みのスライダーも 0〜50 mm</summary>
        const float HdrpThickMaxMm = 50f;
        /// <summary>透過の厚み（mm）= メッシュの最も薄い向きの大きさ（mm）× この値。
        /// 実測（_test\matrix\sss_match.md）: 半径 5 cm の球・横からの平行光源で、Arnold（randomwalk、既定）の影側の明るさに
        /// 最も近いのが厚み 5 mm（= 直径 100 mm × 0.05）。MFP を ×0.25〜×2 にしても 5 mm が最良かそれに近く（誤差 0.016〜0.085、
        /// 透過なしは 0.084〜0.160）、HDRP は大きさ・MFP・厚みを一緒に 2 倍にしても同じ結果（差 0.01 以下）なので、大きさに比例させる</summary>
        const float HdrpThickPerSize = 0.05f;
        /// <summary>今回の貼り付けで SSS（透過あり）にしたマテリアル。貼ったあと HdrpThickness が厚みを決める</summary>
        static readonly HashSet<Material> HdrpSss = new HashSet<Material>();

        /// <summary>HDRP の SSS マテリアルの透過の厚みを、それを使うメッシュの大きさから決める（使うメッシュが複数なら最も厚いもの =
        /// 透過が弱い側。大きな物の裏が光りすぎないように）。点・スポットライトでは HDRP が影から測った厚みとの大きい方を使う
        /// （HDRP 同梱ドキュメント diffusion-profile-reference.md「taking the largest value between the baked thickness and the shadow thickness」）</summary>
        static void HdrpThickness(GameObject root)
        {
            if (HdrpSss.Count == 0) return;
            var size = new Dictionary<Material, float>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var mesh = r is SkinnedMeshRenderer smr ? smr.sharedMesh : r.GetComponent<MeshFilter>()?.sharedMesh;
                if (mesh == null) continue;
                var s = Vector3.Scale(mesh.bounds.size, r.transform.lossyScale);
                float thin = Mathf.Min(Mathf.Abs(s.x), Mathf.Min(Mathf.Abs(s.y), Mathf.Abs(s.z))) * 1000f;   // m → mm
                foreach (var m in r.sharedMaterials)
                    if (m != null && HdrpSss.Contains(m)) size[m] = size.TryGetValue(m, out var v) ? Mathf.Max(v, thin) : thin;
            }
            foreach (var kv in size)
            {
                kv.Key.SetFloat("_Thickness", Mathf.Clamp01(kv.Value * HdrpThickPerSize / HdrpThickMaxMm));
                EditorUtility.SetDirty(kv.Key);
            }
            HdrpSss.Clear();
        }

        /// <summary>HDRP の SSS: Diffusion Profile（マテリアルごと）を作って Subsurface Scattering にする。
        /// HDRP の Scattering Distance（色 × Multiplier）は Burley の d（World Scale 1 = 1 単位 1 m のとき mm）
        /// 出典: HDRP 17 DiffusionProfileSettings（shapeParam = 1 / scatteringDistance、R = s(e^{-rs} + e^{-rs/3}) / 8πr）と
        /// 同梱ドキュメント diffusion-profile-reference.md「when the world scale is 1, this value is in millimeters」。
        /// 共通言語: MFP（cm）= subsurface_radius × subsurface_radius_scale → d（mm）= MFP × 10 / s(subsurface_color)。
        /// HDRP が使うには、プロファイルを Volume の Diffusion Profile List に入れる必要がある（同ドキュメント）→ 既定の Volume Profile に足す</summary>
        static bool HdrpSubsurface(Material m, Dictionary<string, object> cm, string outDir)
        {
            var ex = D(cm, "_v2_only") ?? cm;
            var sw = D(ex, "subsurface_weight");
            float w = sw != null && sw.TryGetValue("value", out var wo) ? Mathf.Clamp01(Num(wo, 0)) : 0;
            if (w <= 0.001f || !m.HasProperty("_MaterialID")) return false;
            try
            {
                var sc = D(ex, "subsurface_color");
                Color A = sc != null && sc.TryGetValue("value", out var av) ? Col(av, Color.white) : Color.white;
                var rr = D(ex, "subsurface_radius");
                float r = rr != null && rr.TryGetValue("value", out var rv) ? Num(rv, 1) : 1;     // cm（matlang.units.LENGTH_PARAMS）
                var rs = D(ex, "subsurface_radius_scale");
                Color s3 = Color.white;
                if (rs != null && rs.TryGetValue("value", out var sv))
                    s3 = sv is IList<object> ? Col(sv, Color.white) : new Color(Num(sv, 1), Num(sv, 1), Num(sv, 1));
                var d = new Color(r * s3.r * 10f / BurleyS(A.r), r * s3.g * 10f / BurleyS(A.g), r * s3.b * 10f / BurleyS(A.b), 1);

                var tProf = FindTypeAny("UnityEngine.Rendering.HighDefinition.DiffusionProfileSettings");
                var tHdm = FindTypeAny("UnityEngine.Rendering.HighDefinition.HDMaterial");
                if (tProf == null || tHdm == null) return false;
                var ior = D(cm, "specular_ior");
                float iv = Mathf.Clamp(ior != null && ior.TryGetValue("value", out var io) ? Num(io, 1.4f) : 1.4f, 1f, 2f);
                // 同じ値のプロファイルがリストにあれば使い回す（リストは最大 15 個。ストックごとに作ると、同じマテリアルを
                // 何度か貼るだけで埋まる）
                var prof = SameDiffusionProfile(tProf, d, iv);
                if (prof == null)
                {
                    var path = outDir + "/" + m.name + "_Diffusion.asset";
                    prof = AssetDatabase.LoadAssetAtPath(path, tProf) as ScriptableObject;
                    if (prof == null) { prof = ScriptableObject.CreateInstance(tProf); AssetDatabase.CreateAsset(prof, path); }
                    tProf.GetProperty("scatteringDistance").SetValue(prof, d);
                    tProf.GetProperty("worldScale").SetValue(prof, 1f);                    // Unity の 1 単位 = 1 m
                    tProf.GetProperty("indexOfRefraction").SetValue(prof, iv);
                    // 透過（影側へ抜ける光）: Thick Object・厚みの範囲 0〜HdrpThickMaxMm（厚みはマテリアルの _Thickness、HdrpThickness で決める）
                    var so = new SerializedObject(prof);
                    so.FindProperty("profile.transmissionMode").intValue = 0;           // TransmissionMode.Regular（Thick Object）
                    so.FindProperty("profile.thicknessRemap").vector2Value = new Vector2(0f, HdrpThickMaxMm);
                    so.ApplyModifiedPropertiesWithoutUndo();
                    // SerializedObject で変えた値は、UpdateCache を呼ぶまで描画（GPU 側の表）に入らない（実測: 呼ばないと厚みが既定のまま描かれた）
                    tProf.GetMethod("UpdateCache", System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic)?.Invoke(prof, null);
                    FindTypeAny("UnityEditor.Rendering.HighDefinition.DiffusionProfileHashTable")?
                        .GetMethod("UpdateDiffusionProfileHashNow", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic)?
                        .Invoke(null, new object[] { prof });
                    EditorUtility.SetDirty(prof);
                    AssetDatabase.SaveAssets();
                }
                bool listed = RegisterDiffusionProfile(prof, tProf);

                m.SetFloat("_MaterialID", 0);                    // MaterialId.LitSSS
                SetF(m, "_SubsurfaceMask", w);                   // SSS の割合
                SetF(m, "_TransmissionEnable", 1);
                SetF(m, "_TransmissionMask", w);
                SetF(m, "_Thickness", 1f);                       // 仮（範囲の最大 = 透過が最も弱い）。貼ったあと HdrpThickness がメッシュの大きさで決める
                HdrpSss.Add(m);
                tHdm.GetMethod("SetDiffusionProfile", new[] { typeof(Material), tProf })?.Invoke(null, new object[] { m, prof });
                if (!listed)
                    Debug.LogWarning("[StockPasteUSD] HDRP の Diffusion Profile List に入れられません（最大 15 個）。SSS は効きません: " + m.name);
                return true;
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] HDRP の SSS（Diffusion Profile）を作れません: " + (e.InnerException ?? e).Message); return false; }
        }

        /// <summary>HDRP の既定の Volume Profile の Diffusion Profile List の値（VolumeParameter）。create なら無いとき作る</summary>
        static object DiffusionProfileParam(bool create, out ScriptableObject vp)
        {
            vp = null;
            var tSet = FindTypeAny("UnityEngine.Rendering.HighDefinition.HDRPDefaultVolumeProfileSettings");
            var tList = FindTypeAny("UnityEngine.Rendering.HighDefinition.DiffusionProfileList");
            if (tSet == null || tList == null) return null;
            var get = typeof(GraphicsSettings).GetMethods(System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public)
                .FirstOrDefault(mi => mi.Name == "GetRenderPipelineSettings" && mi.IsGenericMethodDefinition && mi.GetParameters().Length == 0);
            var settings = get?.MakeGenericMethod(tSet).Invoke(null, null);
            vp = settings == null ? null : tSet.GetProperty("volumeProfile")?.GetValue(settings) as ScriptableObject;
            if (vp == null) return null;
            var comps = vp.GetType().GetField("components")?.GetValue(vp) as System.Collections.IList;
            object list = null;
            if (comps != null) foreach (var c in comps) if (c != null && tList.IsInstanceOfType(c)) list = c;
            if (list == null && create)
                list = vp.GetType().GetMethod("Add", new[] { typeof(Type), typeof(bool) })?.Invoke(vp, new object[] { tList, true });
            return list == null ? null : tList.GetField("diffusionProfiles").GetValue(list);
        }

        /// <summary>リストに入っている、同じ値（散乱距離・IOR・1 単位 = 1 m）のプロファイル。無ければ null</summary>
        static ScriptableObject SameDiffusionProfile(Type tProf, Color d, float ior)
        {
            try
            {
                var prm = DiffusionProfileParam(false, out _);
                var cur = prm?.GetType().GetProperty("value")?.GetValue(prm) as Array;
                if (cur == null) return null;
                foreach (var x in cur)
                {
                    var p = x as ScriptableObject;
                    if (p == null || !tProf.IsInstanceOfType(p)) continue;
                    var c = (Color)tProf.GetProperty("scatteringDistance").GetValue(p);
                    float ws = (float)tProf.GetProperty("worldScale").GetValue(p), pi = (float)tProf.GetProperty("indexOfRefraction").GetValue(p);
                    bool near(float a, float b) => Mathf.Abs(a - b) <= 1e-4f * Mathf.Max(1f, Mathf.Abs(b));
                    if (!(near(c.r, d.r) && near(c.g, d.g) && near(c.b, d.b) && near(ws, 1f) && near(pi, ior))) continue;
                    // 透過の設定も同じもの（v4.0.0 の透過なしのプロファイルや、ユーザーのプロファイルは使わない・変えない）
                    var so = new SerializedObject(p);
                    var tm = so.FindProperty("profile.transmissionMode"); var tr = so.FindProperty("profile.thicknessRemap");
                    if (tm != null && tr != null && tm.intValue == 0 && near(tr.vector2Value.x, 0f) && near(tr.vector2Value.y, HdrpThickMaxMm)) return p;
                }
            }
            catch (Exception) { }
            return null;
        }

        /// <summary>HDRP の既定の Volume Profile（Project Settings > Graphics > HDRP）の Diffusion Profile List に足す。入っていれば何もしない</summary>
        static bool RegisterDiffusionProfile(ScriptableObject prof, Type tProf)
        {
            var prm = DiffusionProfileParam(true, out var vp);
            if (prm == null) return false;
            var valP = prm.GetType().GetProperty("value");
            var cur = (valP.GetValue(prm) as Array) ?? Array.CreateInstance(tProf, 0);
            foreach (var x in cur) if (ReferenceEquals(x, prof)) return true;
            if (cur.Length >= 15) return false;
            var nw = Array.CreateInstance(tProf, cur.Length + 1);
            Array.Copy(cur, nw, cur.Length);
            nw.SetValue(prof, cur.Length);
            valP.SetValue(prm, nw);
            prm.GetType().GetProperty("overrideState")?.SetValue(prm, true);
            EditorUtility.SetDirty(vp);
            AssetDatabase.SaveAssets();
            Debug.Log("[StockPasteUSD] HDRP の Diffusion Profile List（既定の Volume Profile）に足しました: " + prof.name);
            return true;
        }

        /// <summary>プロパティとシェーダーキーワードを合わせる（シェーダーの種類ごとに、そのパイプライン自身の関数か同じ規則で）</summary>
        internal static void SyncKeywords(Material m)
        {
            if (!m || !m.shader) return;
            switch (FamOf(m.shader))
            {
                case Fam.Std: SyncStandard(m); break;
                case Fam.Urp: ValidateUrp(m); break;
                case Fam.Hdrp: ValidateHdrp(m); break;
                case Fam.Lil: LilSyncKeywords(m); break;
            }
        }

        static bool HasTex(Material m, string p) => m.HasProperty(p) && m.GetTexture(p) != null;
        static void Kw(Material m, string k, bool on) { if (on) m.EnableKeyword(k); else m.DisableKeyword(k); }

        /// <summary>ビルトインの Standard / Standard (Specular setup): StandardShaderGUI と同じ規則でキーワード・ブレンドを合わせる</summary>
        static void SyncStandard(Material m)
        {
            int mode = m.HasProperty("_Mode") ? Mathf.RoundToInt(m.GetFloat("_Mode")) : 0;
            Kw(m, "_ALPHATEST_ON", mode == 1); Kw(m, "_ALPHABLEND_ON", mode == 2); Kw(m, "_ALPHAPREMULTIPLY_ON", mode == 3);
            switch (mode)
            {
                case 0:
                    m.SetOverrideTag("RenderType", ""); SetF(m, "_SrcBlend", (float)BlendMode.One); SetF(m, "_DstBlend", (float)BlendMode.Zero); SetF(m, "_ZWrite", 1);
                    m.renderQueue = -1; break;
                case 1:
                    m.SetOverrideTag("RenderType", "TransparentCutout"); SetF(m, "_SrcBlend", (float)BlendMode.One); SetF(m, "_DstBlend", (float)BlendMode.Zero); SetF(m, "_ZWrite", 1);
                    m.renderQueue = (int)RenderQueue.AlphaTest; break;
                case 2:
                    m.SetOverrideTag("RenderType", "Transparent"); SetF(m, "_SrcBlend", (float)BlendMode.SrcAlpha); SetF(m, "_DstBlend", (float)BlendMode.OneMinusSrcAlpha); SetF(m, "_ZWrite", 0);
                    m.renderQueue = (int)RenderQueue.Transparent; break;
                default:
                    m.SetOverrideTag("RenderType", "Transparent"); SetF(m, "_SrcBlend", (float)BlendMode.One); SetF(m, "_DstBlend", (float)BlendMode.OneMinusSrcAlpha); SetF(m, "_ZWrite", 0);
                    m.renderQueue = (int)RenderQueue.Transparent; break;
            }
            Kw(m, "_NORMALMAP", HasTex(m, "_BumpMap") || HasTex(m, "_DetailNormalMap"));
            if (m.HasProperty("_SpecGlossMap")) Kw(m, "_SPECGLOSSMAP", HasTex(m, "_SpecGlossMap"));
            else Kw(m, "_METALLICGLOSSMAP", HasTex(m, "_MetallicGlossMap"));
            Kw(m, "_PARALLAXMAP", HasTex(m, "_ParallaxMap"));
            Kw(m, "_DETAIL_MULX2", HasTex(m, "_DetailAlbedoMap") || HasTex(m, "_DetailNormalMap"));
            Kw(m, "_SMOOTHNESS_TEXTURE_ALBEDO_CHANNEL_A", m.HasProperty("_SmoothnessTextureChannel") && m.GetFloat("_SmoothnessTextureChannel") > 0.5f);
            if (m.HasProperty("_EmissionColor")) MaterialEditor.FixupEmissiveFlag(m);
            Kw(m, "_EMISSION", (m.globalIlluminationFlags & MaterialGlobalIlluminationFlags.EmissiveIsBlack) == 0);
        }

        static Dictionary<string, object> DefaultMaterial(string name)
        {
            return new Dictionary<string, object> {
                { "name", string.IsNullOrEmpty(name) ? "default" : Regex.Replace(name, "SG$", "") },
                { "_default", true },   // 元のマテリアルが読めなかった面（部位のテンプレートは使わない）
                { "base_color", new Dictionary<string, object> { { "value", new List<object> { 0.5, 0.5, 0.5 } } } },
                { "specular_roughness", new Dictionary<string, object> { { "value", 0.5 } } },
            };
        }

        // 日本語の名前は残す（半角だけにすると「金属」「樹脂」が同じ「__.mat」になり、上書きし合う）
        static string Safe(string s) => Regex.Replace(s ?? "m", @"[^\p{L}\p{Nd}_\-]", "_");

        /// <summary>ストックの .usda から「メッシュ名 → サブメッシュ順のマテリアル名」を読む（Python 版の collect_bindings と同じ形）。
        /// GeomSubset（familyName = materialBind）があればその順、無ければメッシュ自身の割り当て。.usda が無ければ null</summary>
        internal static Dictionary<string, object> BindingsFromUsda(string stockAssetDir)
        {
            try
            {
                // プロジェクトに読み込んだものは .usdc にまとめてあるので、ストック置き場の元のファイル（.usda）を読む
                string f = null;
                foreach (var d in new[] { stockAssetDir, Path.Combine(Core.StockRoot(), "stocks", Path.GetFileName(stockAssetDir.TrimEnd('/', '\\'))) })
                {
                    if (f != null || !Directory.Exists(d)) continue;
                    f = Directory.GetFiles(d, "*.usda").Where(x => Path.GetFileName(x) != "visible.usda")
                                 .OrderBy(x => Path.GetFileName(x) == "stock.usda" ? 0 : 1).FirstOrDefault();
                }
                if (f == null) return null;
                var outB = new Dictionary<string, object>();
                var stack = new List<(string kind, string name, int depth)>();   // 開いている def（Mesh / GeomSubset）
                string pendKind = null, pendName = null;
                int depth = 0;
                var subsets = new Dictionary<string, List<object>>();
                var own = new Dictionary<string, string>();
                var subFam = new Dictionary<string, (bool bind, string mat)>();
                string curMesh = null;
                foreach (var raw in File.ReadLines(f))
                {
                    var line = raw.Trim();
                    var dm = Regex.Match(line, "^def\\s+(\\w+)\\s+\"([^\"]+)\"");
                    if (dm.Success) { pendKind = dm.Groups[1].Value; pendName = dm.Groups[2].Value; }
                    foreach (var ch in line)
                    {
                        if (ch == '{')
                        {
                            depth++;
                            if (pendKind != null)
                            {
                                stack.Add((pendKind, pendName, depth));
                                if (pendKind == "Mesh") { curMesh = pendName; if (!subsets.ContainsKey(curMesh)) subsets[curMesh] = new List<object>(); }
                                if (pendKind == "GeomSubset") subFam[curMesh + "/" + pendName] = (false, null);
                                pendKind = null;
                            }
                        }
                        else if (ch == '}')
                        {
                            if (stack.Count > 0 && stack[stack.Count - 1].depth == depth)
                            {
                                var top = stack[stack.Count - 1]; stack.RemoveAt(stack.Count - 1);
                                if (top.kind == "GeomSubset" && curMesh != null && subFam.TryGetValue(curMesh + "/" + top.name, out var sf) && sf.bind)
                                    subsets[curMesh].Add(sf.mat ?? "");
                                if (top.kind == "Mesh") curMesh = stack.LastOrDefault(x => x.kind == "Mesh").name;
                            }
                            depth--;
                        }
                    }
                    if (curMesh == null || stack.Count == 0) continue;
                    var top2 = stack[stack.Count - 1];
                    var bm = Regex.Match(line, "rel\\s+material:binding\\s*=\\s*<[^>]*/([^/>]+)>");
                    if (top2.kind == "GeomSubset")
                    {
                        var k = curMesh + "/" + top2.name; var sf = subFam[k];
                        if (line.Contains("familyName") && line.Contains("\"materialBind\"")) sf.bind = true;
                        if (bm.Success) sf.mat = bm.Groups[1].Value;
                        subFam[k] = sf;
                    }
                    else if (top2.kind == "Mesh" && bm.Success) own[curMesh] = bm.Groups[1].Value;
                }
                foreach (var kv in subsets)
                {
                    own.TryGetValue(kv.Key, out var m);
                    // 割り当ての無い GeomSubset はメッシュの割り当てを継ぐ（USD の規則）
                    var l = kv.Value.Count > 0 ? kv.Value.Select(x => (object)(x is string xs && xs.Length > 0 ? xs : m ?? "")).ToList()
                          : m != null ? new List<object> { m } : null;
                    if (l != null) outB[UsdNames.Decode(kv.Key)] = l;
                }
                return outB.Count > 0 ? outB : null;
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] USD の割り当てを読めません: " + e.Message); return null; }
        }

        static bool HasUdim(Dictionary<string, object> cm) =>
            cm.Values.OfType<Dictionary<string, object>>().Any(p => { var t = TexOf(p); return t != null && t.file.Contains("<UDIM>"); });

        // ---------------- メッシュを UDIM タイルごとのサブメッシュに分ける ----------------
        static Mesh SplitByTile(Mesh src, int sub, out List<string> tiles, out List<int[]> tris)
        {
            var uv = src.uv;
            var t = src.GetTriangles(sub);
            var groups = new SortedDictionary<int, List<int>>();
            for (int i = 0; i + 2 < t.Length; i += 3)
            {
                var c = (uv[t[i]] + uv[t[i + 1]] + uv[t[i + 2]]) / 3f;
                int tile = 1001 + Mathf.Clamp(Mathf.FloorToInt(c.x), 0, 9) + 10 * Mathf.Max(0, Mathf.FloorToInt(c.y));
                if (!groups.TryGetValue(tile, out var l)) groups[tile] = l = new List<int>();
                l.Add(t[i]); l.Add(t[i + 1]); l.Add(t[i + 2]);
            }
            tiles = groups.Keys.Select(k => k.ToString()).ToList();
            tris = groups.Values.Select(l => l.ToArray()).ToList();
            return null;
        }

        /// <summary>SSS（共通言語 v2 の subsurface_*。v1 の写しでは "_v2_only" に入っている）の近似。
        /// URP / ビルトインの Lit には SSS が無いので、OpenPBR の定義どおり（HDRP はこれに加えて HdrpSubsurface）
        /// 「拡散の色 = base_color と subsurface_color を subsurface_weight で混ぜたもの」にする（透ける広がりは出ない）。
        /// 出典: OpenPBR Surface 1.1「Subsurface」— subsurface_weight で拡散を SSS に置き換え、その色（アルベド）は subsurface_color
        /// https://academysoftwarefoundation.github.io/OpenPBR/</summary>
        static void ApproximateSubsurface(Dictionary<string, object> mats)
        {
            var names = new List<string>();
            foreach (var kv in mats)
            {
                if (!(kv.Value is Dictionary<string, object> cm)) continue;
                var ex = D(cm, "_v2_only") ?? cm;
                var sw = D(ex, "subsurface_weight");
                float w = sw != null && sw.TryGetValue("value", out var wo) ? Mathf.Clamp01(Num(wo, 0)) : 0;
                if (w <= 0.001f) continue;
                names.Add(cm.TryGetValue("name", out var nm) ? nm as string ?? kv.Key : kv.Key);
                var sc = D(ex, "subsurface_color");
                var bc = D(cm, "base_color");
                if (sc == null || bc == null || TexOf(bc) != null) continue;   // ベースが画像なら、その画像のまま
                Color s = sc.TryGetValue("value", out var sv) ? Col(sv, Color.white) : Color.white;
                Color b = bc.TryGetValue("value", out var bv) ? Col(bv, Color.white) : Color.white;
                var mix = Color.Lerp(b, s, w);   // 共通言語の色はリニア。リニアのまま混ぜる
                bc["value"] = new List<object> { (double)mix.r, (double)mix.g, (double)mix.b };
            }
            // HDRP は Diffusion Profile で本当の SSS にする（HdrpSubsurface）。色を寄せるのはどちらも同じ（OpenPBR: SSS のアルベド = subsurface_color）
            if (names.Count > 0 && Pipeline() != Pipe.Hdrp)
                Debug.LogWarning("[StockPasteUSD] SSS（サブサーフェス）は Unity の Lit では近似です（拡散の色を SSS の色に寄せるだけ。透けて広がる見た目は出ません）: "
                                 + string.Join(", ", names.Distinct().ToArray()));
        }

        internal const string OriginTag = "spu_origin:";

        /// <summary>貼ったときの共通マテリアル（origin）と、貼った直後の Unity の値（built）を .mat の meta（userData）に覚える。
        /// 書き出し（Exporter.WriteMaterial）が MatLang.Carry で、Unity が表現できない値と元のソフトの母語層を戻すのに使う。
        /// ストックから作った .mat（outDir の中）だけに書く（元のプロジェクトのマテリアルそのものを使ったときは触らない）</summary>
        internal static void RememberOrigin(Material m, Dictionary<string, object> origin, string outDir) => RememberOriginTile(m, origin, outDir, null);

        /// <summary>RememberOrigin の UDIM のタイルごとの .mat 用（tile = タイル番号。記録の画像の名前を書き出しと同じ &lt;UDIM&gt; の形にする）</summary>
        internal static void RememberOriginTile(Material m, Dictionary<string, object> origin, string outDir, string tile)
        {
            try
            {
                var p = AssetDatabase.GetAssetPath(m).Replace('\\', '/');
                if (string.IsNullOrEmpty(p) || !p.StartsWith(outDir.Replace('\\', '/') + "/", StringComparison.OrdinalIgnoreCase)) return;
                var imp = AssetImporter.GetAtPath(p);
                if (imp == null) return;
                // dir = 貼ったストック（プロジェクト内のコピー）。origin の画像の相対パスはここから探す（書き出しで新しいストックに入れ直す）
                // プロジェクトの中ならプロジェクトからの相対（Assets/...）で覚える（プロジェクトを移しても見つかる。自動点検 1248 No.2）
                var full = System.IO.Path.GetFullPath(outDir + "/..").Replace('\\', '/');
                var projRoot = System.IO.Path.GetFullPath(Application.dataPath + "/..").Replace('\\', '/').TrimEnd('/') + "/";
                var dir = full.StartsWith(projRoot, StringComparison.OrdinalIgnoreCase) ? full.Substring(projRoot.Length) : full;
                var rec = new Dictionary<string, object> { { MatLang.OriginKey, origin }, { "built", Exporter.DescribeForRecord(m, tile) },
                                                            { "dir", dir } };
                var u = OriginTag + MatLang.Json(rec);
                if (imp.userData == u) return;
                imp.userData = u;
                AssetDatabase.WriteImportSettingsIfDirty(p);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 貼ったマテリアルの記録を残せません（書き出しで元の値を戻せません）: " + m.name + ": " + e.Message); }
        }

        /// <summary>ペーストしたオブジェクトのマテリアルを作り直す。stockDir はストック（プロジェクト内コピー）のフォルダ</summary>
        public static void Apply(GameObject root, string stockAssetDir)
        {
            var jsonPath = Path.Combine(stockAssetDir, "materials.json");
            if (!File.Exists(jsonPath)) return;
            // 段階ごとの時間（ログの「時間（マテリアル）」。速さを測る tests/dcc/run_speed.py が読む）
            var swT = System.Diagnostics.Stopwatch.StartNew(); var lapT = new List<string>();
            Action<string> LapT = n => { lapT.Add(n + " " + swT.Elapsed.TotalSeconds.ToString("0.00") + "s"); swT.Restart(); };
            Dictionary<string, object> mats, binds;
            Dictionary<string, object> v2 = null;
            try { var root0 = ParseJson(File.ReadAllText(jsonPath)); mats = D(root0, "materials"); binds = D(root0, "bindings"); v2 = D(root0, "materials_v2"); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] materials.json を読めません: " + e.Message); return; }
            // 共通言語 v2 があればそれを使う（組み立ては v1 の名前で読むので、MatLang.ToV1 の写しにする。v2 だけの値は "_v2_only"）。
            // Unity の母語層が natives に残っていれば native に戻す（Unity → 他のソフト → Unity で元のマテリアルに戻る）。
            // 貼ったときの共通マテリアル（origin）は、書き出しで Unity が表現できない値を戻すために .mat に覚えておく（RememberOrigin）
            var origins = new Dictionary<string, Dictionary<string, object>>();
            var src0 = v2 != null && v2.Count > 0 ? v2 : mats;
            if (src0 == null || src0.Count == 0) return;
            mats = new Dictionary<string, object>();
            foreach (var kv in src0)
            {
                if (!(kv.Value is Dictionary<string, object> d)) continue;
                origins[kv.Key] = MatLang.Upgrade(d);
                mats[kv.Key] = MatLang.ToV1(MatLang.NativeFor(MatLang.Upgrade(d), "unity"));
            }
            // 割り当て表が無いストック（古い Unity 版の書き出しなど）は、USD テキストの割り当てから作る
            // （USD の読み込みがマテリアルを付けない環境 = HDRP などでも、どのスロットに何が入るか分かるように）
            if (binds == null || binds.Count == 0) binds = BindingsFromUsda(stockAssetDir);
            // キャッシュに無いテクスチャは元の場所を使い、それも無ければ「つながっていない」ものとして組む
            FallbackToSource(mats, stockAssetDir);
            int miss = DropMissingTextures(mats, stockAssetDir);
            if (miss > 0) Debug.LogWarning("[StockPasteUSD] 見つからないテクスチャ " + miss + " 個は、無いものとして組みます");
            ApproximateSubsurface(mats);
            // マテリアルの照合: ストックのキーそのもの → 全角も残したキー → 半角英数字のキー → 名前（どれも、候補が 1 つに決まるときだけ）
            // （半角英数字だけで引くと、日本語だけの名前「髪」「顔」がどれも空の同じキーになって取り違える）
            var byKey = new Dictionary<string, Dictionary<string, object>>();
            foreach (var kv in mats) if (kv.Value is Dictionary<string, object> d) byKey[kv.Key] = d;
            UniqueFileNames(byKey);
            ILookup<string, string> byU = byKey.Keys.ToLookup(UKey), byN = byKey.Keys.ToLookup(NKey),
                byName = byKey.Where(kv => kv.Value.TryGetValue("name", out var nn) && nn is string).ToLookup(kv => UKey((string)kv.Value["name"]), kv => kv.Key);
            string FindKey(string n)
            {
                if (string.IsNullOrEmpty(n)) return null;
                if (byKey.ContainsKey(n)) return n;
                foreach (var (look, f) in new (ILookup<string, string>, Func<string, string>)[] { (byU, UKey), (byN, NKey), (byName, UKey) })
                {
                    var k = f(n);
                    if (k.Length == 0) continue;
                    var c = look[k].ToList();
                    if (c.Count == 1) return c[0];
                    if (c.Count > 1) return null;   // 決められない（取り違えるより、元の割り当て・既定の灰色に任せる）
                }
                var n2 = Regex.Replace(n, @"\.\d{3}$", "");   // Blender の「.001」
                if (n2 != n) return FindKey(n2);
                // USD の書き出しが名前の重なりを避けて付けた後ろの文字（「キー_st_st」「キー_1」など）: 「キー_」で始まる最も長いキー（1 つに決まるときだけ）
                var pre = byKey.Keys.Where(k => n.Length > k.Length + 1 && n.StartsWith(k + "_", StringComparison.OrdinalIgnoreCase)).ToList();
                if (pre.Count == 0) return null;
                int len = pre.Max(k => k.Length);
                var best = pre.Where(k => k.Length == len).ToList();
                return best.Count == 1 ? best[0] : null;
            }
            var usedFiles = new HashSet<string>(byKey.Values.Select(d => d["_file"] as string), StringComparer.OrdinalIgnoreCase);
            LapT("準備");
            try { PrefetchTextures(mats, stockAssetDir); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] テクスチャの事前読み込みをスキップ: " + e.Message); }
            LapT("テクスチャ");
            var outDir0 = stockAssetDir.Replace('\\', '/') + "/Materials";
            Directory.CreateDirectory(outDir0);
            try { PrepackBaseAlpha(mats, stockAssetDir, outDir0); }
            catch (Exception e) { Prepacked.Clear(); PrepackedNew.Clear(); Debug.LogWarning("[StockPasteUSD] オパシティの画像を先にまとめて作れません（1 枚ずつ作ります）: " + e.Message); }
            LapT("オパシティの画像");

            var outDir = stockAssetDir.Replace('\\', '/') + "/Materials";
            Directory.CreateDirectory(outDir);
            var built = new Dictionary<string, Material>();
            var slowBuilds = new List<string>();      // 組むのに 0.1 秒を超えたマテリアル（時間のログ用）
            HdrpSss.Clear();
            bool character = root.GetComponentsInChildren<SkinnedMeshRenderer>(true).Any(x => x.bones != null && x.bones.Length > 0);
            var kind = Decide(character);
            Material Get(Dictionary<string, object> cm, string key, string tile)
            {
                var k = key + "|" + tile;
                if (!built.TryGetValue(k, out var m))
                {
                    // Unity から来たマテリアルは、元の設定そのもの（同じプロジェクトなら元のマテリアル）を使う
                    if (tile == null && NativeEnabled)
                    {
                        try { m = Native(cm, stockAssetDir, outDir); }
                        catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 元のマテリアル設定を使えません（標準で組みます）: " + e.Message); m = null; }
                    }
                    if (m == null)
                    {
                        // 1 個の失敗（ディスクの書き込みエラーなど）で全部を止めない。そのマテリアルだけ読み込んだままにする
                        var swB = System.Diagnostics.Stopwatch.StartNew();
                        try { m = Build(cm, stockAssetDir, outDir, tile, kind); }
                        catch (Exception e) { Debug.LogWarning("[StockPasteUSD] マテリアル「" + key + (tile != null ? " " + tile : "") + "」を組めませんでした（読み込んだままにします）: " + e.Message); m = null; }
                        if (swB.Elapsed.TotalSeconds > 0.1) slowBuilds.Add(key + " " + swB.Elapsed.TotalSeconds.ToString("0.00") + "s");
                    }
                    // UDIM のタイルごとの .mat にも同じ origin を覚える（書き出すと元の <UDIM> の画像に戻る。Codex 通し点検 1219 No.4）
                    if (m != null && origins.TryGetValue(key, out var org)) RememberOriginTile(m, org, outDir, tile);
                    built[k] = m;
                }
                return m;
            }
            // 割り当て表は名前を正規化して引く（Unity 側の名前は "ns:obj" や "obj (1)" になることがある）
            // 照合キーは全角の文字も残す（NKey は半角英数字だけにするので「立方体_005」と「円柱_005」が同じ「005」になる）
            string BKey(string n)
            {
                n = Regex.Replace(n ?? "", @"\.\d{3}$", "");
                n = Regex.Replace(n, @"\s*\(Instance\)$", "");
                return Regex.Replace(n.ToLowerInvariant(), @"[^\p{L}\p{Nd}]", "");
            }
            var bindN = new Dictionary<string, List<object>>();
            if (binds != null) foreach (var kv in binds) if (kv.Value is List<object> l) bindN[BKey(kv.Key)] = l;
            // 名前空間違いなどで同じ中身のマテリアルが複数あっても、実質 1 種類ならそれを使う
            var distinct = mats.Values.OfType<Dictionary<string, object>>().Select(d => d.TryGetValue("name", out var nn) ? nn as string : "").Distinct().Count();
            var renderers = root.GetComponentsInChildren<Renderer>(true);
            List<object> FindBinding(Renderer r, Mesh mesh)
            {
                if (bindN.Count == 0) return null;
                var names = new List<string> { r.name, r.transform.parent ? r.transform.parent.name : null };
                if (mesh) names.Add(Regex.Replace(UsdNames.Decode(mesh.name), @"_UDIM$", ""));
                foreach (var n in names)
                {
                    if (string.IsNullOrEmpty(n)) continue;
                    if (bindN.TryGetValue(BKey(n), out var l)) return l;
                    if (bindN.TryGetValue(BKey(Regex.Replace(n, @"\s*\(\d+\)$", "")), out l)) return l;
                    var tail = n.Contains(":") ? n.Substring(n.LastIndexOf(':') + 1) : null;   // 名前空間を外した名前
                    if (tail != null)
                        foreach (var kv in bindN) if (kv.Key.EndsWith(BKey(tail))) return kv.Value;
                }
                if (bindN.Count == 1 && renderers.Length == 1) return bindN.Values.First();
                return null;
            }

            if (PrefabUtility.IsPartOfPrefabInstance(root))
                PrefabUtility.UnpackPrefabInstance(root, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
            int replaced = 0;
            var unmatched = new List<string>();
            foreach (var r in root.GetComponentsInChildren<Renderer>(true))
            {
                var mf = r.GetComponent<MeshFilter>();
                var smr = r as SkinnedMeshRenderer;
                var src = r.sharedMaterials;
                var newMats = new List<Material>();
                Mesh mesh = mf ? mf.sharedMesh : smr ? smr.sharedMesh : null;
                Mesh split = null;
                var subTris = new List<int[]>();
                // ストックに書かれた割り当て（メッシュ名 → サブメッシュ順のマテリアル名）があれば、それを優先する
                // インポーターがマテリアルを付けなかった（空・null）サブメッシュもここで埋める。空のままだと Unity ではピンクのエラー表示になる
                int nSub = mesh ? Math.Max(1, mesh.subMeshCount) : src.Length;
                if (src.Length < nSub) { var tmp = new Material[nSub]; Array.Copy(src, tmp, src.Length); src = tmp; }
                var bl = FindBinding(r, mesh);
                if (bl != null && bl.Count != src.Length)
                    bl = bl.OfType<string>().Distinct().Count() == 1 ? Enumerable.Repeat(bl[0], src.Length).ToList()
                       // マテリアルの付いていない面（DCC の空のスロット）は、USD の読み込みが割り当て順のサブメッシュの後ろに 1 つにまとめる
                       : bl.Count < src.Length ? bl.Concat(Enumerable.Repeat((object)"", src.Length - bl.Count)).ToList()
                       : null;
                for (int s = 0; s < src.Length; s++)
                {
                    var key = bl != null && bl[s] is string bn && bn.Length > 0 ? FindKey(bn) : src[s] ? FindKey(UsdNames.Decode(src[s].name)) ?? FindKey(src[s].name) : null;
                    Dictionary<string, object> cm = key != null ? byKey[key] : null;
                    // マテリアルが 1 種類だけなら、それを使う（古い割り当て表の「」= GeomSubset 自身に割り当てが無い面は、USD の規則では
                    // メッシュ・親の割り当てを継ぐ。それが分からないので、読み込みのマテリアル → 1 種類ならそれ → 既定の灰色）
                    if (cm == null && distinct == 1) { cm = byKey.Values.First(); key = byKey.Keys.First(); }
                    // インポーターが仮に付けたマテリアル（USD/StandardVertexColor など）や、壊れたシェーダーも「無い」と同じに扱う
                    bool srcMissing = !src[s] || src[s].shader == null || !src[s].shader.isSupported
                                      || src[s].shader.name.StartsWith("USD/") || src[s].shader.name.StartsWith("Hidden/InternalErrorShader");
                    if (cm == null && unmatched.Count < 5 && !(bl != null && s < bl.Count && bl[s] is string e0 && e0.Length == 0))   // 割り当ての無い面は知らせない
                        unmatched.Add(r.name + "[" + s + "]=" + (bl != null && s < bl.Count ? "割り当て表 " + bl[s] : src[s] ? "読み込み " + src[s].name + "（" + (src[s].shader ? src[s].shader.name : "") + "）" : "空"));
                    if (cm == null && srcMissing)
                    {
                        // 元のマテリアルが読めなかった面（Maya のシェーダーが無い・未対応など）は、ピンクや透明にならないよう既定の灰色にする
                        cm = DefaultMaterial(bl != null && s < bl.Count ? bl[s] as string : null); key = "__default__" + UKey(cm["name"] as string);
                        // 既定の灰色の .mat が、ストックのマテリアルの .mat と同じ名前にならないように
                        var df = Safe(cm["name"] as string);
                        cm["_file"] = usedFiles.Contains(df) ? "default_" + df : df;
                    }
                    if (cm == null) { newMats.Add(src[s]); if (mesh && s < mesh.subMeshCount) subTris.Add(mesh.GetTriangles(s)); continue; }
                    if (HasUdim(cm) && mesh != null && mesh.uv != null && mesh.uv.Length == mesh.vertexCount)
                    {
                        SplitByTile(mesh, s, out var tiles, out var tris);
                        for (int i = 0; i < tiles.Count; i++) { newMats.Add(Get(cm, key, tiles[i]) ?? src[s]); subTris.Add(tris[i]); }
                        split = split ?? mesh;
                    }
                    else { newMats.Add(Get(cm, key, null) ?? src[s]); if (mesh && s < mesh.subMeshCount) subTris.Add(mesh.GetTriangles(s)); }
                    replaced++;
                }
                if (split != null)
                {
                    var m2 = UnityEngine.Object.Instantiate(mesh);
                    m2.name = mesh.name + "_UDIM";
                    m2.subMeshCount = subTris.Count;
                    for (int i = 0; i < subTris.Count; i++) m2.SetTriangles(subTris[i], i);
                    var mp = AssetDatabase.GenerateUniqueAssetPath(outDir + "/" + Safe(m2.name) + ".asset");
                    AssetDatabase.CreateAsset(m2, mp);
                    if (mf) mf.sharedMesh = m2; else if (smr) smr.sharedMesh = m2;
                }
                r.sharedMaterials = newMats.ToArray();
            }
            DropUnusedPrepacked();
            LapT("組み立て・割り当て");
            HdrpThickness(root);
            AssetDatabase.SaveAssets();
            LapT("保存");
            Debug.Log("[StockPasteUSD] 時間（マテリアル）: " + string.Join(" / ", lapT) + (slowBuilds.Count > 0 ? "（時間の掛かったもの: " + string.Join(", ", slowBuilds) + "）" : ""));
            if (unmatched.Count > 0)
                Debug.LogWarning("[StockPasteUSD] ストックのマテリアルが分からないスロットがあります（既定の灰色 / 読み込んだままにしました）: " + string.Join(", ", unmatched));
            var how = kind == Kind.Tmpl ? "テンプレート: " + Template.name : kind == Kind.Lil ? "lilToon" : kind == Kind.Toon ? "内蔵トゥーン（lilToon を入れると lilToon で組みます）" : Pipeline() + " Lit" + (MaterialMode == Mode.Auto && !character ? "（背景・小物）" : "");
            Debug.Log("[StockPasteUSD] マテリアルを組み直しました: " + built.Count + " 個（" + how + "）");
        }
    }
}
#endif
