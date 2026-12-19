// Stock Paste USD - 共通言語 v2（C# 版）
// 定義の元は stock_paste_usd/matlang/schema_v2.json。ここの表は同じ値を持つ（tests/test_matlang_json.py が照合し、
// tests/dcc/unity_regression が Unity の中でも JSON と比べる）。Python の matlang/schema.py の upgrade / to_v1 / carry / native_for と同じ動き
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;

namespace StockPasteUsd
{
    public static class MatLang
    {
        public const int Schema = 2;
        public const double NitsPerUnit = 1000.0;     // schema_v2.json display_nits_per_unit
        public static readonly string[] UnitKeys = { "length", "thin_film", "luminance" };
        public static readonly string[] UnitValues = { "cm", "um", "nit" };

        // (名前, 種類 f/c/b, 既定値, v1 の名前) schema_v2.json の params と同じ並び
        public static readonly (string name, char kind, double[] def, string v1)[] Params =
        {
            ("base_weight", 'f', new[] { 1.0 }, null), ("base_color", 'c', new[] { 0.8, 0.8, 0.8 }, null),
            ("base_metalness", 'f', new[] { 0.0 }, "metalness"), ("base_diffuse_roughness", 'f', new[] { 0.0 }, "diffuse_roughness"),
            ("specular_weight", 'f', new[] { 1.0 }, null), ("specular_color", 'c', new[] { 1.0, 1.0, 1.0 }, null),
            ("specular_roughness", 'f', new[] { 0.3 }, null), ("specular_roughness_anisotropy", 'f', new[] { 0.0 }, null),
            ("specular_ior", 'f', new[] { 1.5 }, null),
            ("transmission_weight", 'f', new[] { 0.0 }, null), ("transmission_color", 'c', new[] { 1.0, 1.0, 1.0 }, null),
            ("transmission_depth", 'f', new[] { 0.0 }, null), ("transmission_scatter", 'c', new[] { 0.0, 0.0, 0.0 }, null),
            ("transmission_scatter_anisotropy", 'f', new[] { 0.0 }, null), ("transmission_dispersion_scale", 'f', new[] { 0.0 }, null),
            ("transmission_dispersion_abbe_number", 'f', new[] { 20.0 }, null),
            ("subsurface_weight", 'f', new[] { 0.0 }, null), ("subsurface_color", 'c', new[] { 0.8, 0.8, 0.8 }, null),
            ("subsurface_radius", 'f', new[] { 1.0 }, null), ("subsurface_radius_scale", 'c', new[] { 1.0, 0.5, 0.25 }, null),
            ("subsurface_scatter_anisotropy", 'f', new[] { 0.0 }, null),
            ("coat_weight", 'f', new[] { 0.0 }, null), ("coat_color", 'c', new[] { 1.0, 1.0, 1.0 }, null),
            ("coat_roughness", 'f', new[] { 0.0 }, null), ("coat_roughness_anisotropy", 'f', new[] { 0.0 }, null),
            ("coat_ior", 'f', new[] { 1.6 }, null), ("coat_darkening", 'f', new[] { 1.0 }, null),
            ("fuzz_weight", 'f', new[] { 0.0 }, "sheen_weight"), ("fuzz_color", 'c', new[] { 1.0, 1.0, 1.0 }, "sheen_color"),
            ("fuzz_roughness", 'f', new[] { 0.5 }, "sheen_roughness"),
            ("thin_film_weight", 'f', new[] { 0.0 }, null), ("thin_film_thickness", 'f', new[] { 0.5 }, null),
            ("thin_film_ior", 'f', new[] { 1.4 }, null),
            ("emission_luminance", 'f', new[] { 0.0 }, "emission_weight"), ("emission_color", 'c', new[] { 1.0, 1.0, 1.0 }, null),
            ("geometry_opacity", 'f', new[] { 1.0 }, "opacity"), ("geometry_thin_walled", 'b', new[] { 0.0 }, null),
        };
        public static readonly string[] GeometrySlots = { "geometry_normal", "geometry_coat_normal", "geometry_tangent", "bump", "displacement" };
        public static readonly Dictionary<string, string> SlotV1 = new Dictionary<string, string> { { "geometry_normal", "normal" } };
        public static readonly string[] V1Names = { "base_weight", "base_color", "metalness", "diffuse_roughness", "specular_weight", "specular_color",
            "specular_roughness", "specular_ior", "transmission_weight", "transmission_color", "coat_weight", "coat_color", "coat_roughness",
            "sheen_weight", "sheen_color", "sheen_roughness", "emission_weight", "emission_color", "opacity" };
        // v1 で暗黙だった値（ローブが効いているときだけ書く）
        public static readonly (string name, string lobe, double value)[] V1Implied = { ("coat_ior", "coat_weight", 1.5), ("fuzz_roughness", "fuzz_weight", 0.3) };
        // Unity（URP / HDRP の Lit・lilToon）が値を持てるパラメータ = 書き出しで今の値を使うもの（schema_v2.json の expressible.unity）
        public static readonly string[] UnityExpressible = { "base_color", "base_metalness", "specular_roughness", "geometry_normal",
            "emission_luminance", "emission_color", "geometry_opacity" };
        public const string OriginKey = "origin", NativesKey = "natives";
        // 書き出し先で 1 つの値・画像にまとめて表すもの（Python の schema._CARRY_GROUPS と同じ）
        public static readonly string[][] CarryGroups = { new[] { "emission_color", "emission_luminance" }, new[] { "base_color", "geometry_opacity" } };

        static Dictionary<string, string> _v1to2, _v2to1;
        static Dictionary<string, string> V1To2
        {
            get
            {
                if (_v1to2 == null)
                {
                    _v1to2 = Params.Where(p => p.v1 != null && p.name != "emission_luminance").ToDictionary(p => p.v1, p => p.name);
                    foreach (var kv in SlotV1) _v1to2[kv.Value] = kv.Key;
                    _v2to1 = _v1to2.ToDictionary(kv => kv.Value, kv => kv.Key);
                }
                return _v1to2;
            }
        }
        static Dictionary<string, string> V2To1 { get { var _ = V1To2; return _v2to1; } }
        static HashSet<string> _names;
        static HashSet<string> Names => _names ?? (_names = new HashSet<string>(Params.Select(p => p.name)));

        // 整数で表せる有限の数だけを版とする（2.5 は v1。Python の schema.version と同じ。Codex 通し点検 1219 No.10）
        public static int Version(Dictionary<string, object> cm)
        {
            if (cm == null) return 0;
            if (!cm.TryGetValue("schema", out var v)) return 1;
            if (v is int i) return i;
            if (v is long l) return (int)l;
            if (v is double d && !double.IsNaN(d) && !double.IsInfinity(d) && d == Math.Floor(d)) return (int)d;
            return 1;
        }

        public static object Copy(object o)
        {
            if (o is Dictionary<string, object> d) return d.ToDictionary(kv => kv.Key, kv => Copy(kv.Value));
            if (o is List<object> l) return l.Select(Copy).ToList();
            return o;
        }

        static Dictionary<string, object> Units() => UnitKeys.Zip(UnitValues, (k, v) => (k, v)).ToDictionary(x => x.k, x => (object)x.v);

        static bool WeightOn(Dictionary<string, object> cm, string name)
        {
            if (!(cm.TryGetValue(name, out var p) && p is Dictionary<string, object> P)) return false;
            if (P.TryGetValue("tex", out var t) && t != null) return true;
            return P.TryGetValue("value", out var v) && v is double d && d > 0;
        }

        /// <summary>どの版でも v2 にした新しい dict（元は変えない）</summary>
        public static Dictionary<string, object> Upgrade(Dictionary<string, object> cm)
        {
            if (cm == null) return null;
            if (Version(cm) >= Schema)
            {
                var o2 = (Dictionary<string, object>)Copy(cm);
                if (!o2.ContainsKey("units")) o2["units"] = Units();
                return o2;
            }
            var o = new Dictionary<string, object>();
            foreach (var kv in cm)
            {
                if (kv.Key == "emission_weight" || kv.Key == "_v2_only") continue;
                o[V1To2.TryGetValue(kv.Key, out var n) ? n : kv.Key] = Copy(kv.Value);
            }
            if (cm.TryGetValue("_v2_only", out var ex) && ex is Dictionary<string, object> exd)
                foreach (var kv in exd) if (!o.ContainsKey(kv.Key)) o[kv.Key] = Copy(kv.Value);
            if (cm.TryGetValue("emission_weight", out var ew) && ew is Dictionary<string, object> ewd)
            {
                var P = (Dictionary<string, object>)Copy(ewd);
                if (P.TryGetValue("value", out var v) && v is double dv) P["value"] = dv * NitsPerUnit;
                else if (P.ContainsKey("tex") && P["tex"] != null) P["value"] = NitsPerUnit;
                o["emission_luminance"] = P;
            }
            foreach (var im in V1Implied)
                if (!o.ContainsKey(im.name) && WeightOn(o, im.lobe)) o[im.name] = new Dictionary<string, object> { { "value", im.value } };
            o["schema"] = (double)Schema;
            o["units"] = Units();
            return o;
        }

        /// <summary>v2 → v1 の写し（Unity の組み立ては v1 の名前で読む）。v1 に無い値は "_v2_only" に</summary>
        public static Dictionary<string, object> ToV1(Dictionary<string, object> cm)
        {
            if (cm == null || Version(cm) < 2) return (Dictionary<string, object>)Copy(cm);
            var o = new Dictionary<string, object>(); var extra = new Dictionary<string, object>();
            var v1 = new HashSet<string>(V1Names);
            foreach (var kv in cm)
            {
                if (kv.Key == "schema" || kv.Key == "units") continue;
                if (kv.Key == "emission_luminance")
                {
                    var P = Copy(kv.Value) as Dictionary<string, object>;
                    if (P != null && P.TryGetValue("value", out var v) && v is double dv) P["value"] = dv / NitsPerUnit;
                    o["emission_weight"] = P; continue;
                }
                if (Names.Contains(kv.Key) && !V2To1.ContainsKey(kv.Key) && !v1.Contains(kv.Key)) { extra[kv.Key] = Copy(kv.Value); continue; }
                o[V2To1.TryGetValue(kv.Key, out var n) ? n : kv.Key] = Copy(kv.Value);
            }
            // v2 で省略 = v2 の既定値。v1 では同じ省略が別の値（V1Implied）なので、ローブが効いていれば明示する（Codex 通し点検 1219 No.5）
            foreach (var im in V1Implied)
            {
                var def = Def(im.name);
                if (cm.ContainsKey(im.name) || !WeightOn(cm, im.lobe) || !(def is double dd) || Same(dd, im.value)) continue;
                var P = new Dictionary<string, object> { { "value", dd } };
                if (V2To1.TryGetValue(im.name, out var n1)) o[n1] = P;
                else if (v1.Contains(im.name)) o[im.name] = P;
                else extra[im.name] = P;
            }
            if (extra.Count > 0) o["_v2_only"] = extra;
            return o;
        }

        static bool Same(object a, object b)
        {
            if (a is List<object> la && b is List<object> lb) return la.Count == lb.Count && la.Zip(lb, Same).All(x => x);
            if (a is bool || b is bool) return Equals(a, b);
            if (a is double x && b is double y) return Math.Abs(x - y) <= 1e-4 * Math.Max(1.0, Math.Max(Math.Abs(x), Math.Abs(y)));
            return Equals(a, b);
        }

        /// <summary>画像の同一性: パス全体（フォルダも。同じ名前の別の画像を見分ける。自動点検 1209 No.3）と読み方（チャンネル・反転・色空間）</summary>
        static string TexName(object p)
        {
            var T = (p as Dictionary<string, object>)?.TryGetValue("tex", out var t) == true ? t as Dictionary<string, object> : null;
            var f = T != null && T.TryGetValue("file", out var ff) ? ff as string : null;
            if (f == null) return null;
            string G(string k) => T.TryGetValue(k, out var v) && v != null ? Convert.ToString(v, CultureInfo.InvariantCulture) : "";
            return f.Replace('\\', '/').ToLowerInvariant() + "|" + G("ch") + "|" + (T.TryGetValue("invert", out var iv) && iv is bool ib && ib) + "|" + G("cs");
        }

        // 値（value）のほかに比べる枠の設定（法線の強さ・緑の反転・バンプの深さ・ディスプレイスメントの倍率）
        static readonly string[] SlotFields = { "strength", "flip_y", "depth", "scale" };

        static object Def(string k) { var p = Params.FirstOrDefault(x => x.name == k); return p.name == null ? null : p.kind == 'c' ? (object)p.def.Select(x => (object)x).ToList() : p.kind == 'b' ? (object)(p.def[0] != 0) : p.def[0]; }

        /// <summary>a と b で、expressible の値・画像が違うものの名前</summary>
        public static List<string> Edited(Dictionary<string, object> a, Dictionary<string, object> b, IEnumerable<string> expressible)
        {
            var A = Upgrade(a); var B = Upgrade(b); var out_ = new List<string>();
            foreach (var k in expressible)
            {
                A.TryGetValue(k, out var p); B.TryGetValue(k, out var q);
                if (!(p is Dictionary<string, object>) && !(q is Dictionary<string, object>)) continue;
                var P = p as Dictionary<string, object> ?? new Dictionary<string, object>();
                var Q = q as Dictionary<string, object> ?? new Dictionary<string, object>();
                var va = P.TryGetValue("value", out var x) ? x : Def(k);
                var vb = Q.TryGetValue("value", out var y) ? y : Def(k);
                if (va != null && vb != null && !Same(va, vb)) out_.Add(k);
                else if (TexName(P) != TexName(Q)) out_.Add(k);
                else if (SlotFields.Any(f => (P.ContainsKey(f) || Q.ContainsKey(f)) &&
                                             !Same(P.TryGetValue(f, out var x1) ? x1 : null, Q.TryGetValue(f, out var y1) ? y1 : null))) out_.Add(k);
            }
            return out_;
        }

        static string AppOf(Dictionary<string, object> cm) =>
            cm != null && cm.TryGetValue("native", out var n) && n is Dictionary<string, object> nd && nd.TryGetValue("app", out var a) ? a as string : null;

        /// <summary>書き出したマテリアル cm に、書き出し先で表現できない値を origin から戻した v2（Python の schema.carry と同じ）。
        /// built = 貼った直後の材質を書き出したもの。それから変わっていなければ origin をそのまま（元のソフトの母語層も natives に残す）</summary>
        public static Dictionary<string, object> Carry(Dictionary<string, object> cm, Dictionary<string, object> origin, IEnumerable<string> expressible,
                                                       string app, Dictionary<string, object> built = null)
        {
            var o = Upgrade(cm);
            if (origin == null) return o;
            var org = Upgrade(origin);
            var exp = new HashSet<string>(expressible);
            var changed = Edited(o, built ?? org, exp);
            var natives = new Dictionary<string, object>();
            if (changed.Count == 0)
            {
                // 変えていない: 表現できるものも元の値（Unity の近似 = SSS の色寄せなどを持ち帰らない）
                foreach (var k in Names.Concat(GeometrySlots)) { o.Remove(k); if (org.TryGetValue(k, out var v)) o[k] = Copy(v); }
                if (org.TryGetValue(NativesKey, out var ns) && ns is Dictionary<string, object> nsd) foreach (var kv in nsd) natives[kv.Key] = Copy(kv.Value);
                var na = AppOf(org);
                if (na != null) natives[na] = Copy(org["native"]);
            }
            else
            {
                // 表現できないものは origin。表現できるものも、変えていないものは origin（近似を持ち帰らない。Codex 通し点検 1219 No.2）。
                // いっしょに表すもの（CarryGroups）は 1 つ変えたら全部今の値
                var now = new HashSet<string>(changed);
                foreach (var g in CarryGroups) if (g.Any(now.Contains)) now.UnionWith(g);
                foreach (var k in Names.Concat(GeometrySlots))
                {
                    if (exp.Contains(k) && now.Contains(k)) continue;
                    o.Remove(k);
                    if (org.TryGetValue(k, out var v)) o[k] = Copy(v);
                }
                o["edited"] = changed.Select(x => (object)x).ToList();
            }
            natives.Remove(app ?? AppOf(o) ?? "");
            if (natives.Count > 0) o[NativesKey] = natives; else o.Remove(NativesKey);
            return o;
        }

        /// <summary>母語層が別のソフトのもので、natives に app の母語層が残っていれば、それを native にした写し</summary>
        public static Dictionary<string, object> NativeFor(Dictionary<string, object> cm, string app)
        {
            if (cm == null || AppOf(cm) == app) return cm;
            if (!(cm.TryGetValue(NativesKey, out var ns) && ns is Dictionary<string, object> nsd && nsd.TryGetValue(app, out var keep) && keep is Dictionary<string, object>)) return cm;
            var o = new Dictionary<string, object>(cm);
            o["native"] = Copy(keep);
            return o;
        }

        // ---------------- JSON に書く ----------------
        public static string Json(object o)
        {
            var sb = new StringBuilder(); Write(sb, o); return sb.ToString();
        }

        static void Write(StringBuilder sb, object o)
        {
            switch (o)
            {
                case null: sb.Append("null"); break;
                case bool b: sb.Append(b ? "true" : "false"); break;
                case string s:
                    sb.Append('"');
                    foreach (var c in s)
                    {
                        if (c == '\\') sb.Append("\\\\"); else if (c == '"') sb.Append("\\\"");
                        else if (c < 0x20) sb.Append("\\u" + ((int)c).ToString("x4")); else sb.Append(c);
                    }
                    sb.Append('"'); break;
                case double d: sb.Append(double.IsNaN(d) || double.IsInfinity(d) ? "0" : d.ToString("R", CultureInfo.InvariantCulture)); break;
                case float f: Write(sb, (double)f); break;
                case int i: sb.Append(i.ToString(CultureInfo.InvariantCulture)); break;
                case Dictionary<string, object> d:
                    sb.Append('{'); bool first = true;
                    foreach (var kv in d) { if (!first) sb.Append(", "); first = false; Write(sb, kv.Key); sb.Append(": "); Write(sb, kv.Value); }
                    sb.Append('}'); break;
                case System.Collections.IEnumerable l:
                    sb.Append('['); bool f1 = true;
                    foreach (var x in l) { if (!f1) sb.Append(", "); f1 = false; Write(sb, x); }
                    sb.Append(']'); break;
                default: Write(sb, Convert.ToString(o, CultureInfo.InvariantCulture)); break;
            }
        }
    }
}
#endif
