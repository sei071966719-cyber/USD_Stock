// Stock Paste USD - Unity Editor 用（ペースト後のライト）
// ストックの lights.json（Stock Paste USD 共通のライト情報。ストックの軸・単位のまま、強さは共通の量）から Light を作る。
//   座標: メッシュの読み込みと同じ（Y-up: (-x, y, z)、Z-up: (-x, z, -y)、メートル）。UsdLux は -Z を、Unity の Light は +Z を照らす
//   強さ（Python の lights.unity_values と同じ）:
//     HDRP          : 点・スポット = cd、面光源 = nit、平行光源 = lux、Dome = HDRI Sky の倍率（nit）
//     Built-in / URP: 単位なし。拡散は albedo·intensity·cosθ/d²（π を含まない）ので、照度 E のとき intensity = E/π
//                     （点 = J/π、平行光源 = E/π、面光源（ベイク専用）= L、Dome = Skybox/Panoramic の露出 = 倍率）
//   作るものはペーストのルートの子にする（ペーストの Undo でまとめて消える）。Skybox の変更は Undo に記録する
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace StockPasteUsd
{
    public static class LightBuilder
    {
        const float KLm = 683f;

        static double N(Dictionary<string, object> d, string k, double def = 0) =>
            d != null && d.TryGetValue(k, out var v) && v is double x ? x : def;
        static bool B(Dictionary<string, object> d, string k, bool def) =>
            d != null && d.TryGetValue(k, out var v) && v is bool x ? x : def;
        static string S(Dictionary<string, object> d, string k) =>
            d != null && d.TryGetValue(k, out var v) ? v as string : null;
        static Dictionary<string, object> Dct(Dictionary<string, object> d, string k) =>
            d != null && d.TryGetValue(k, out var v) ? v as Dictionary<string, object> : null;

        internal static string Pipeline()
        {
            var rp = GraphicsSettings.currentRenderPipeline;
            if (rp == null) return "builtin";
            var n = rp.GetType().Name;
            if (n.Contains("HDRenderPipeline")) return "hdrp";
            return "urp";
        }

        /// <summary>lights.json があればライトを作る。戻り値: 作った数</summary>
        public static int Apply(GameObject root, string dstDir)
        {
            var path = Path.Combine(dstDir, "lights.json");
            if (!File.Exists(path)) return 0;
            var j = MaterialBuilder.ParseJson(File.ReadAllText(path)) as Dictionary<string, object>;
            var list = j != null && j.TryGetValue("lights", out var lo) ? lo as List<object> : null;
            if (list == null || list.Count == 0) return 0;
            string up = S(j, "up_axis") ?? "Y";
            float mpu = (float)N(j, "meters_per_unit", 0.01);
            string pipe = Pipeline();
            RemoveImportedLights(root);
            int made = 0; var skipped = new List<string>();
            foreach (var o in list)
            {
                var l = o as Dictionary<string, object>;
                if (l == null) continue;
                var name = S(l, "name") ?? "light";
                try
                {
                    if (Make(root, l, up, mpu, pipe, dstDir)) made++; else skipped.Add(name);
                }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] ライトを作れません " + name + ": " + e.Message); skipped.Add(name); }
            }
            Debug.Log("[StockPasteUSD] ライトを作りました（" + pipe + "）: " + made + " 個" + (skipped.Count > 0 ? "  作れなかったもの: " + string.Join(", ", skipped) : ""));
            return made;
        }

        /// <summary>USD の読み込み（com.unity.importer.usd）が UsdLux から作ったライトを消す。lights.json から作り直すので、
        /// 残すと同じライトが 2 つになり明るさが足し算になる（2026-12-17 Unity 6000.6 で確認: 「名前/light」が強さ 1 で残っていた）。
        /// ライトだけの空になったオブジェクトも消す</summary>
        static void RemoveImportedLights(GameObject root)
        {
            foreach (var lt in root.GetComponentsInChildren<Light>(true))
            {
                var g = lt.gameObject;
                foreach (var extra in g.GetComponents<Component>())
                    if (extra != null && extra != lt && !(extra is Transform) && extra.GetType().Name.Contains("AdditionalLightData"))
                        UnityEngine.Object.DestroyImmediate(extra);
                UnityEngine.Object.DestroyImmediate(lt);
                // 空になったオブジェクトを、親に向かって消す（読み込みは「ライト名/light」の 2 段で作る）
                while (g != null && g != root && g.transform.childCount == 0 && g.GetComponents<Component>().Length == 1)
                {
                    var parent = g.transform.parent ? g.transform.parent.gameObject : null;
                    UnityEngine.Object.DestroyImmediate(g);
                    g = parent;
                }
            }
        }

        static Vector3 Conv(double x, double y, double z, string up) =>
            up == "Z" ? new Vector3((float)-x, (float)z, (float)-y) : new Vector3((float)-x, (float)y, (float)z);

        static double[][] FirstWorld(Dictionary<string, object> l)
        {
            var w = l.TryGetValue("world", out var wo) ? wo as List<object> : null;
            if (w == null || w.Count == 0) return null;
            var m = (w[0] as List<object>)?[1] as List<object>;
            if (m == null) return null;
            return m.Select(r => ((List<object>)r).Select(v => v is double d ? d : 0.0).ToArray()).ToArray();
        }

        static bool Make(GameObject root, Dictionary<string, object> l, string up, float mpu, string pipe, string dstDir)
        {
            var t = S(l, "type");
            var name = S(l, "name") ?? "light";
            var W = FirstWorld(l);
            if (W == null) return false;
            if (t == "mesh") { Debug.Log("[StockPasteUSD] Unity: メッシュライト " + name + " は作りません（発光のマテリアルで代わりにしてください）"); return false; }
            double q = N(l, "q", 1);
            var ph = Dct(l, "photometric");
            var fc = l.TryGetValue("final_color", out var fco) ? fco as List<object> : null;
            var col = fc != null && fc.Count >= 3 ? new Color((float)(double)fc[0], (float)(double)fc[1], (float)(double)fc[2]) : Color.white;
            float cm = Mathf.Max(col.r, Mathf.Max(col.g, col.b, 1e-6f));
            var colN = new Color(col.r / cm, col.g / cm, col.b / cm);
            var pos = Conv(W[3][0], W[3][1], W[3][2], up) * mpu;
            var fwd = Conv(-W[2][0], -W[2][1], -W[2][2], up);
            var upv = Conv(W[1][0], W[1][1], W[1][2], up);
            var rot = fwd.sqrMagnitude > 0 ? Quaternion.LookRotation(fwd, upv) : Quaternion.identity;
            if (l.TryGetValue("world", out var wl) && wl is List<object> wls && wls.Count > 1)
                Debug.Log("[StockPasteUSD] Unity: ライト " + name + " の動きは最初のフレームだけです");

            if (t == "dome") return MakeDome(root, l, name, q, W, up, pipe, dstDir);

            var go = new GameObject(name);
            go.transform.SetParent(root.transform, false);
            go.transform.SetPositionAndRotation(pos, rot);
            var lt = go.AddComponent<Light>();
            bool spot = Dct(l, "spot") != null;
            bool ies = Dct(l, "ies") != null;
            float intensity; string unit = null;
            if (t == "distant")
            {
                lt.type = LightType.Directional;
                double lux = N(ph, "lux", q * KLm);
                if (pipe == "hdrp") { intensity = (float)lux; unit = "Lux"; } else intensity = (float)(lux / KLm / Math.PI);
            }
            else if (t == "rect" || t == "disk" || t == "cylinder")
            {
                bool disk = t == "disk";
                lt.type = ParseType(disk ? new[] { "Disc" } : new[] { "Rectangle", "Area" });
                double w, h;
                if (t == "rect") { w = N(l, "width", 1); h = N(l, "height", 1); }
                else if (disk) { w = h = 2 * N(l, "radius", 0.5); }
                else { w = N(l, "length", 1); h = 2 * Math.PI * N(l, "radius", 0.5); Debug.Log("[StockPasteUSD] Unity: 筒形のライト " + name + " は同じ面積の四角形にします"); }
                SetAreaSize(go, lt, (float)w, (float)h);
                if (pipe == "hdrp") { intensity = (float)N(ph, "nit", q * KLm); unit = "Nits"; } else intensity = (float)q;
                if (pipe != "hdrp") Debug.Log("[StockPasteUSD] Unity: 面光源 " + name + " は Built-in / URP ではベイク専用です");
                // 既定の range 10 m だと HDRP の減衰の窓で 9 m 先が 0.6 倍に落ちる（実測 _test\matrix\lights_unity_hdrp.md）。点光源と同じく 100 m
                lt.range = Mathf.Max(lt.range, 100f);
            }
            else
            {
                lt.type = spot ? LightType.Spot : LightType.Point;
                double cd = N(ph, "cd", q * KLm);
                if (pipe == "hdrp") { intensity = (float)cd; unit = "Candela"; } else intensity = (float)(cd / KLm / Math.PI);
                if (spot)
                {
                    var sp = Dct(l, "spot");
                    float outer = (float)N(sp, "angle", 45), inner = outer * (1f - (float)N(sp, "softness", 0));
                    lt.spotAngle = 2 * outer;
                    try { lt.innerSpotAngle = 2 * inner; } catch { }
                }
                if (ies) Debug.Log("[StockPasteUSD] Unity: IES " + name + " は配光なしの点光源（真下の強さ）にします");
                lt.range = Mathf.Max(lt.range, 100f);
            }
            intensity *= cm;
            lt.color = colN;
            lt.shadows = B(l, "shadow", true) ? LightShadows.Soft : LightShadows.None;
            if (pipe == "builtin" && QualitySettings.activeColorSpace == ColorSpace.Linear && !GraphicsSettings.lightsUseLinearIntensity)
            {
                // Built-in の既定: 色と強さはガンマの空間で掛けてからリニアにされる
                intensity = Mathf.LinearToGammaSpace(intensity);
                lt.color = colN.gamma;
            }
            else if (QualitySettings.activeColorSpace == ColorSpace.Linear)
                lt.color = colN.gamma;      // Light.color はガンマの値（リニアの色にするため）
            SetIntensity(go, lt, intensity, unit);
            return true;
        }

        static LightType ParseType(string[] names)
        {
            foreach (var n in names)
                if (Enum.IsDefined(typeof(LightType), n)) return (LightType)Enum.Parse(typeof(LightType), n);
            return LightType.Point;
        }

        static Type FindType(string full)
        {
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = null; try { t = a.GetType(full); } catch { }
                if (t != null) return t;
            }
            return null;
        }

        static Component HDData(GameObject go)
        {
            var t = FindType("UnityEngine.Rendering.HighDefinition.HDAdditionalLightData");
            if (t == null) return null;
            return go.GetComponent(t) ?? go.AddComponent(t);
        }

        static void SetAreaSize(GameObject go, Light lt, float w, float h)
        {
            try { lt.areaSize = new Vector2(w, h); } catch { }
            var hd = HDData(go);
            if (hd != null)
            {
                hd.GetType().GetProperty("shapeWidth")?.SetValue(hd, w);
                hd.GetType().GetProperty("shapeHeight")?.SetValue(hd, h);
            }
        }

        static void SetIntensity(GameObject go, Light lt, float v, string unit)
        {
            if (unit != null)
            {
                // Unity 6: Light.lightUnit。それより前の HDRP: HDAdditionalLightData.SetIntensity(値, 単位)
                var lu = typeof(Light).GetProperty("lightUnit");
                if (lu != null)
                {
                    try { lu.SetValue(lt, Enum.Parse(lu.PropertyType, unit)); lt.intensity = v; HDData(go); return; } catch { }
                }
                var hd = HDData(go);
                var ut = FindType("UnityEngine.Rendering.HighDefinition.LightUnit") ?? FindType("UnityEngine.Rendering.LightUnit");
                var m = hd?.GetType().GetMethods().FirstOrDefault(x => x.Name == "SetIntensity" && x.GetParameters().Length == 2);
                if (m != null && ut != null)
                {
                    try { m.Invoke(hd, new object[] { v, Enum.Parse(m.GetParameters()[1].ParameterType, unit) }); return; } catch { }
                }
            }
            lt.intensity = v;
        }

        // ---------------- Dome ----------------
        static Texture ImportHdr(string src, string dstDir, bool cube)
        {
            if (string.IsNullOrEmpty(src) || !File.Exists(src)) return null;
            var dir = dstDir + "/Lights";
            Directory.CreateDirectory(dir);
            var dst = dir + "/" + Path.GetFileName(src);
            if (!File.Exists(dst)) File.Copy(src, dst, true);
            AssetDatabase.ImportAsset(dst, ImportAssetOptions.ForceSynchronousImport);
            var ti = AssetImporter.GetAtPath(dst) as TextureImporter;
            if (ti != null)
            {
                ti.sRGBTexture = false;
                ti.mipmapEnabled = true;
                ti.textureCompression = TextureImporterCompression.CompressedHQ;
                ti.textureShape = cube ? TextureImporterShape.TextureCube : TextureImporterShape.Texture2D;
                if (cube) ti.generateCubemap = TextureImporterGenerateCubemap.AutoCubemap;
                ti.wrapModeU = TextureWrapMode.Repeat; ti.wrapModeV = TextureWrapMode.Clamp;
                ti.SaveAndReimport();
            }
            return cube ? (Texture)AssetDatabase.LoadAssetAtPath<Cubemap>(dst) : AssetDatabase.LoadAssetAtPath<Texture2D>(dst);
        }

        static bool MakeDome(GameObject root, Dictionary<string, object> l, string name, double q, double[][] W, string up, string pipe, string dstDir)
        {
            var tex = S(l, "texture");
            // 上の軸まわりの回転。UsdLux の latlong は Dome のローカルで u=0.5 が +Z、u=0.25 が +X（上 +Y）。
            // Skybox/Panoramic は u = 0.5 - atan2(z, x)/2π を、_Rotation で Y まわりに回した向きで引く。
            // X の反転を含めて解くと _Rotation = -90° - φ（φ = Dome の上の軸まわりの回転。右手系で +Z から +X へ）
            var ax = Conv(W[0][0], W[0][1], W[0][2], up);
            float yaw = Mathf.Atan2(ax.z, -ax.x) * Mathf.Rad2Deg - 90f;
            if (pipe == "hdrp") return MakeHdriSky(root, name, q, yaw, tex, dstDir);
            var t2 = ImportHdr(tex, dstDir, false);
            if (t2 == null) { Debug.LogWarning("[StockPasteUSD] Unity: Dome の HDRI がありません: " + tex); return false; }
            var sh = Shader.Find("Skybox/Panoramic");
            if (sh == null) return false;
            var mat = new Material(sh) { name = name + "_Skybox" };
            mat.SetTexture("_MainTex", t2);
            mat.SetFloat("_Exposure", (float)q);
            mat.SetFloat("_Rotation", (yaw % 360f + 360f) % 360f);
            if (mat.HasProperty("_Mapping")) mat.SetFloat("_Mapping", 1);        // Latitude Longitude
            var mp = dstDir + "/Lights/" + name + "_Skybox.mat";
            AssetDatabase.CreateAsset(mat, AssetDatabase.GenerateUniqueAssetPath(mp));
            var rs = typeof(RenderSettings).GetMethod("GetRenderSettings", BindingFlags.NonPublic | BindingFlags.Static)?.Invoke(null, null) as UnityEngine.Object;
            if (rs != null) Undo.RecordObject(rs, "Stock Paste USD (Skybox)");
            RenderSettings.skybox = mat;
            RenderSettings.ambientMode = AmbientMode.Skybox;
            DynamicGI.UpdateEnvironment();
            Debug.Log("[StockPasteUSD] Unity: Dome " + name + " をシーンの Skybox（Skybox/Panoramic）にしました（前の設定は Undo で戻せます）");
            return true;
        }

        static void SetParam(object comp, string field, object value)
        {
            var f = comp.GetType().GetField(field);
            var p = f?.GetValue(comp);
            if (p == null) return;
            var vp = p.GetType().GetProperty("value");
            try
            {
                var vt = vp.PropertyType;
                object v = value;
                if (vt.IsEnum) v = value is string s ? Enum.Parse(vt, s) : Enum.ToObject(vt, value);
                else if (!(value is Texture) && vt != value.GetType()) v = Convert.ChangeType(value, vt);
                vp.SetValue(p, v);
                p.GetType().GetProperty("overrideState")?.SetValue(p, true);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] HDRI Sky の " + field + " を設定できません: " + e.Message); }
        }

        static bool MakeHdriSky(GameObject root, string name, double q, float yaw, string tex, string dstDir)
        {
            var cube = ImportHdr(tex, dstDir, true) as Cubemap;
            var volT = FindType("UnityEngine.Rendering.Volume");
            var profT = FindType("UnityEngine.Rendering.VolumeProfile");
            var skyT = FindType("UnityEngine.Rendering.HighDefinition.HDRISky");
            var envT = FindType("UnityEngine.Rendering.HighDefinition.VisualEnvironment");
            if (cube == null || volT == null || profT == null || skyT == null || envT == null)
            {
                Debug.LogWarning("[StockPasteUSD] Unity: HDRI Sky を作れません（HDRP の型か HDRI が見つかりません）");
                return false;
            }
            var go = new GameObject(name + " (HDRI Sky)");
            go.transform.SetParent(root.transform, false);
            var vol = go.AddComponent(volT);
            volT.GetProperty("isGlobal")?.SetValue(vol, true);
            volT.GetField("isGlobal")?.SetValue(vol, true);
            var prof = ScriptableObject.CreateInstance(profT);
            prof.name = name + "_Sky";
            AssetDatabase.CreateAsset(prof, AssetDatabase.GenerateUniqueAssetPath(dstDir + "/Lights/" + name + "_Sky.asset"));
            var add = profT.GetMethods().First(m => m.Name == "Add" && !m.IsGenericMethod && m.GetParameters().Length == 2);
            var sky = add.Invoke(prof, new object[] { skyT, true });
            var env = add.Invoke(prof, new object[] { envT, true });
            foreach (var c in new[] { sky, env }) AssetDatabase.AddObjectToAsset((UnityEngine.Object)c, prof);
            SetParam(sky, "hdriSky", cube);
            SetParam(sky, "skyIntensityMode", "Multiplier");
            SetParam(sky, "multiplier", (float)(q * KLm));       // HDRP は物理単位（nit）: 画素の値 × 倍率 = 輝度
            SetParam(sky, "rotation", (yaw % 360f + 360f) % 360f);
            SetParam(env, "skyType", 1);                         // SkyType.HDRI
            volT.GetField("sharedProfile")?.SetValue(vol, prof);
            volT.GetProperty("sharedProfile")?.SetValue(vol, prof);
            EditorUtility.SetDirty(prof);
            AssetDatabase.SaveAssets();
            Debug.Log("[StockPasteUSD] Unity: Dome " + name + " を HDRI Sky（Volume）にしました");
            return true;
        }
    }
}
#endif
