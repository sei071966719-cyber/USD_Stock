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

        static void PrefetchTextures(Dictionary<string, object> mats, string stockAssetDir)
        {
            Want.Clear();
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
                    bool srgb = color ? t.cs != "raw" : DataSrgb(t);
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
            var op = ReadPixelsRaw(opaPath, false, out int ow, out int oh);
            if (op == null) return null;
            var bp = ReadPixelsRaw(basePath, true, out int bw, out int bh);
            int w = bp != null ? bw : ow, h = bp != null ? bh : oh;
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
            var t = new Texture2D(w, h, TextureFormat.RGBA32, false, true);
            t.SetPixels32(outPx); t.Apply();
            File.WriteAllBytes(outPath, t.EncodeToPNG());
            UnityEngine.Object.DestroyImmediate(t);
            Want[outPath] = (true, false);
            AssetDatabase.ImportAsset(outPath, ImportAssetOptions.ForceSynchronousImport);
            if (AssetImporter.GetAtPath(outPath) is TextureImporter ti &&
                (ti.alphaSource != TextureImporterAlphaSource.FromInput || !ti.sRGBTexture || ti.textureType != TextureImporterType.Default))
            {
                ti.textureType = TextureImporterType.Default; ti.sRGBTexture = true;
                ti.alphaSource = TextureImporterAlphaSource.FromInput; ti.wrapMode = TextureWrapMode.Repeat;
                ti.SaveAndReimport();
            }
            return AssetDatabase.LoadAssetAtPath<Texture2D>(outPath);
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
            if (ecT != null) tex = LoadTex(Resolve(dir, ecT.file, tile), ecT.cs != "raw", false);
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
            if (main == null) main = bcT != null ? LoadTex(Resolve(dir, bcT.file, tile), bcT.cs != "raw", false) : null;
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
                SetC(m, "_EmissionColor", eg);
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
            Texture main = cutout ? baseAlpha : bcT != null ? LoadTex(Resolve(stockAssetDir, bcT.file, tile), bcT.cs != "raw", false) : null;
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
            if (Emission(cm, stockAssetDir, tile, out var e, out var etex))   // 色プロパティは sRGB で持つ
            {
                SetC(m, ep, e);
                if (fam == Fam.Hdrp) { SetC(m, "_EmissiveColorLDR", e); SetF(m, "_UseEmissiveIntensity", 0); SetF(m, "_EmissiveIntensity", 1); }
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
            return SaveMat(m, outDir + "/" + m.name + ".mat");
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

        /// <summary>ペーストしたオブジェクトのマテリアルを作り直す。stockDir はストック（プロジェクト内コピー）のフォルダ</summary>
        public static void Apply(GameObject root, string stockAssetDir)
        {
            var jsonPath = Path.Combine(stockAssetDir, "materials.json");
            if (!File.Exists(jsonPath)) return;
            Dictionary<string, object> mats, binds;
            try { var root0 = ParseJson(File.ReadAllText(jsonPath)); mats = D(root0, "materials"); binds = D(root0, "bindings"); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] materials.json を読めません: " + e.Message); return; }
            if (mats == null || mats.Count == 0) return;
            // 割り当て表が無いストック（古い Unity 版の書き出しなど）は、USD テキストの割り当てから作る
            // （USD の読み込みがマテリアルを付けない環境 = HDRP などでも、どのスロットに何が入るか分かるように）
            if (binds == null || binds.Count == 0) binds = BindingsFromUsda(stockAssetDir);
            // キャッシュに無いテクスチャは元の場所を使い、それも無ければ「つながっていない」ものとして組む
            FallbackToSource(mats, stockAssetDir);
            int miss = DropMissingTextures(mats, stockAssetDir);
            if (miss > 0) Debug.LogWarning("[StockPasteUSD] 見つからないテクスチャ " + miss + " 個は、無いものとして組みます");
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
            try { PrefetchTextures(mats, stockAssetDir); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] テクスチャの事前読み込みをスキップ: " + e.Message); }

            var outDir = stockAssetDir.Replace('\\', '/') + "/Materials";
            Directory.CreateDirectory(outDir);
            var built = new Dictionary<string, Material>();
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
                        try { m = Build(cm, stockAssetDir, outDir, tile, kind); }
                        catch (Exception e) { Debug.LogWarning("[StockPasteUSD] マテリアル「" + key + (tile != null ? " " + tile : "") + "」を組めませんでした（読み込んだままにします）: " + e.Message); m = null; }
                    }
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
            AssetDatabase.SaveAssets();
            if (unmatched.Count > 0)
                Debug.LogWarning("[StockPasteUSD] ストックのマテリアルが分からないスロットがあります（既定の灰色 / 読み込んだままにしました）: " + string.Join(", ", unmatched));
            var how = kind == Kind.Tmpl ? "テンプレート: " + Template.name : kind == Kind.Lil ? "lilToon" : kind == Kind.Toon ? "内蔵トゥーン（lilToon を入れると lilToon で組みます）" : Pipeline() + " Lit" + (MaterialMode == Mode.Auto && !character ? "（背景・小物）" : "");
            Debug.Log("[StockPasteUSD] マテリアルを組み直しました: " + built.Count + " 個（" + how + "）");
        }
    }
}
#endif
