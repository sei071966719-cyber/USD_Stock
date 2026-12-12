// Stock Paste USD - Unity Editor 用（ペースト / 受信）
// 置き場所: <プロジェクト>/Assets/Editor/StockPasteUSD/StockPasteUsd.cs
// USD の読み込みには Unity 公式の USD Importer パッケージ (com.unity.importer.usd) を使います。
// 入っていなければ、このスクリプトが初回に自動で追加します。
//   Unity 2023.1 以降: com.unity.importer.usd（新しい公式 Importer）
//   Unity 2019.4〜2022.3: com.unity.formats.usd（旧公式パッケージ。スキンメッシュ・ブレンドシェイプも読める）
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace StockPasteUsd
{
    [Serializable] class Source { public string app; public string label; public string scene; public string host; }
    [Serializable] class Meta
    {
        public string id; public string name; public double created; public string file;
        public string[] tex_dirs; public Source source; public string up_axis; public double meters_per_unit;
        public bool animation; public string kind;
        public int n_materials;                        // マテリアルのストック（kind = "material"）のマテリアル数
    }
    [Serializable] class Config { public string stock_dir; }
    [Serializable] class Session
    {
        public string id; public string app; public string label; public string scene; public string host;
        public string user; public int pid; public bool accept; public double ts; public string version;
    }
    [Serializable] class Message { public string stock_id; public string stock_name; public Source from; }

    [InitializeOnLoad]
    public static class Core
    {
        public const string Version = "3.4.0";
        const string AssetRoot = "Assets/StockPasteUSD";
        static double _lastPoll, _lastBeat;
        static UnityEditor.PackageManager.Requests.ListRequest _list;
        static bool _checked;

        // メッシュの入れ物（Meshes.asset）をバイナリで保存させるための ScriptableObject。
        // ゲームのビルドにも入るように、エディター用ではない場所（Assets/StockPasteUSD/Runtime）に置く
        const string MeshesScriptPath = "Assets/StockPasteUSD/Runtime/StockPasteMeshes.cs";
        const string MeshesScript =
@"// Stock Paste USD が自動で作るファイルです（消すと次の起動で作り直されます）。
// ペーストしたメッシュの入れ物。[PreferBinarySerialization] でプロジェクトがテキスト保存でもバイナリで保存される。
using UnityEngine;

namespace StockPasteUsd
{
    [PreferBinarySerialization]
    public class StockPasteMeshes : ScriptableObject
    {
        public string stockId;
    }
}
";
        static void EnsureRuntimeScript()
        {
            try
            {
                var full = Path.GetFullPath(MeshesScriptPath);
                if (File.Exists(full) && File.ReadAllText(full) == MeshesScript) return;
                Directory.CreateDirectory(Path.GetDirectoryName(full));
                File.WriteAllText(full, MeshesScript);
                AssetDatabase.ImportAsset(MeshesScriptPath);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] " + MeshesScriptPath + " を作れません: " + e.Message); }
        }

        internal static Type MeshesType()
        {
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = a.GetType("StockPasteUsd.StockPasteMeshes", false);
                if (t != null && typeof(ScriptableObject).IsAssignableFrom(t)) return t;
            }
            return null;
        }

        static Core()
        {
            EditorApplication.delayCall += EnsureRuntimeScript;
            EditorApplication.update += Tick;
            EditorApplication.quitting += () => { try { File.Delete(SessionFile()); } catch { } };
            _list = UnityEditor.PackageManager.Client.List(true);
        }

        const string FormatsVersion = "3.0.0-exp.5";

        /// Unity 2023.1 以降は新しい USD Importer、それより前は旧パッケージ (com.unity.formats.usd) を使う
        static bool UsePackageImporter
        {
            get
            {
                var v = Application.unityVersion.Split('.');
                int.TryParse(v[0], out var major); int minor = 0; if (v.Length > 1) int.TryParse(v[1], out minor);
                return major > 2023 || (major == 2023 && minor >= 1);
            }
        }

        public static string Home => Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

        public static string StockRoot()
        {
            string d = null;
            try
            {
                var cfg = Path.Combine(Home, ".stock_paste_usd", "config.json");
                if (File.Exists(cfg))
                {
                    var c = JsonUtility.FromJson<Config>(File.ReadAllText(cfg));
                    if (c != null && !string.IsNullOrEmpty(c.stock_dir)) d = c.stock_dir;
                }
            }
            catch { }
            if (string.IsNullOrEmpty(d)) d = Environment.GetEnvironmentVariable("STOCK_PASTE_USD_DIR");
            if (string.IsNullOrEmpty(d)) d = Path.Combine(Home, "stock_paste_usd");
            d = Environment.ExpandEnvironmentVariables(d);
            // Python 側（core.stock_root）と同じ規則: Maya / 3ds Max の USD は半角以外の文字を含むパスを扱えないので、
            // 短い名前（8.3 形式）か、半角の保存先（C:\Users\Public\stock_paste_usd）を使う
            if (Application.platform == RuntimePlatform.WindowsEditor && !IsAscii(d))
            {
                if (Directory.Exists(d)) { var sp = ShortPath(d); if (IsAscii(sp)) return sp.TrimEnd('\\'); }
                var pub = Environment.GetEnvironmentVariable("PUBLIC");
                var sys = (Environment.GetEnvironmentVariable("SystemDrive") ?? "C:") + "\\";
                return Path.Combine(!string.IsNullOrEmpty(pub) && IsAscii(pub) ? pub : sys, "stock_paste_usd");
            }
            return d;
        }

        static bool IsAscii(string s) => s.All(ch => ch < 128);

        [System.Runtime.InteropServices.DllImport("kernel32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
        static extern uint GetShortPathName(string longPath, System.Text.StringBuilder shortPath, uint size);

        static string ShortPath(string p)
        {
            try { var sb = new System.Text.StringBuilder(1024); var n = GetShortPathName(p, sb, 1024); return n > 0 && n < 1024 ? sb.ToString() : p; }
            catch { return p; }
        }

        static string SessionId() =>
            "unity_" + new string(Environment.MachineName.Where(c => char.IsLetterOrDigit(c) || c == '-').ToArray())
            + "_" + System.Diagnostics.Process.GetCurrentProcess().Id;

        static string SessionFile() => Path.Combine(StockRoot(), "sessions", SessionId() + ".json");

        static double Now() => (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;

        static double _lastPatchCheck;
        static bool _patchDone;

        /// <summary>com.unity.importer.usd 1.0.0-pre.2 は、Unity 6000.6 で削除された API（int 版の
        /// AssetDatabase.TryGetGUIDAndLocalFileIdentifier）を使っていてコンパイルできず、プロジェクトのスクリプトが
        /// すべて止まる。その場合はパッケージをプロジェクトに取り込み（Packages/ に置く）、その 1 行だけを直す</summary>
        static string _why;
        static void Why(string w) { if (w != _why) { _why = w; if (Environment.GetEnvironmentVariable("SPU_DEBUG") != null) Debug.Log("[StockPasteUSD] importer patch: " + w); } }

        static void PatchImporterIfNeeded()
        {
            if (_patchDone) return;
            try
            {
                const string rel = "Unity.Importer.Editor/Inspector/IGraphValueUtility.cs";
                var proj = Path.GetDirectoryName(Application.dataPath);
                // Unity は「Packages/<パッケージ名>」へのファイル操作を本当の置き場所（PackageCache）に振り替えるので、
                // 取り込み先のフォルダ名はパッケージ名と変える（Unity は中の package.json の名前で認識する）
                var embedded = Path.Combine(proj, "Packages", "com.unity.importer.usd.stockpaste");
                var lockFile = Path.Combine(proj, "Packages", "packages-lock.json");
                bool lockEmbedded = File.Exists(lockFile) && System.Text.RegularExpressions.Regex.IsMatch(File.ReadAllText(lockFile),
                    "\"com\\.unity\\.importer\\.usd\"\\s*:\\s*\\{[^}]*\"source\"\\s*:\\s*\"embedded\"");
                if (Directory.Exists(embedded) || lockEmbedded) { Why("embedded"); _patchDone = true; return; }
                var manifest = Path.Combine(proj, "Packages", "manifest.json");
                if (!File.Exists(manifest) || !File.ReadAllText(manifest).Contains("\"com.unity.importer.usd\"")) { Why("no package in manifest"); return; }
                // int 版が使えなくなったのは Unity 6000.6 から
                var v = Application.unityVersion.Split('.');
                int major = 0, minor = 0;
                if (v.Length < 2 || !int.TryParse(v[0], out major) || !int.TryParse(v[1], out minor)) return;
                if (major < 6000 || (major == 6000 && minor < 6)) { Why("old unity"); _patchDone = true; return; }
                var cache = Path.Combine(proj, "Library", "PackageCache");
                if (!Directory.Exists(cache)) { Why("no cache " + cache); return; }
                var src = Directory.GetDirectories(cache, "com.unity.importer.usd@*").FirstOrDefault();
                if (src == null || !File.Exists(Path.Combine(src, rel))) { Why("no package in cache"); return; }
                var code = File.ReadAllText(Path.Combine(src, rel));
                const string bad = "if (AssetDatabase.TryGetGUIDAndLocalFileIdentifier(instanceID, out var guid, out long _))";
                if (!code.Contains(bad)) { Why("already fixed upstream"); _patchDone = true; return; }
                _patchDone = true;
                Debug.Log("[StockPasteUSD] USD Importer パッケージがこの Unity でコンパイルできないため、プロジェクトに取り込んで直します...");
                foreach (var f in Directory.GetFiles(src, "*", SearchOption.AllDirectories))
                {
                    var to = Path.Combine(embedded, f.Substring(src.Length).TrimStart('\\', '/'));
                    Directory.CreateDirectory(Path.GetDirectoryName(to));
                    File.Copy(f, to, true);
                    File.SetAttributes(to, FileAttributes.Normal);
                }
                var target = Path.Combine(embedded, rel);
                File.WriteAllText(target, File.ReadAllText(target).Replace(bad,
                    "string guid = null; /* StockPasteUSD patch: the int overload was removed in Unity 6000.6 */ if (guid != null)"));
                UnityEditor.PackageManager.Client.Resolve();
                AssetDatabase.Refresh();
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] USD Importer パッケージを直せませんでした: " + e.Message); }
        }

        static void Tick()
        {
            if (!_checked && _list != null && _list.IsCompleted)
            {
                _checked = true;
                if (_list.Status == UnityEditor.PackageManager.StatusCode.Success &&
                    !_list.Result.Any(p => p.name == "com.unity.importer.usd" || p.name == "com.unity.formats.usd") &&
                    !SessionState.GetBool("StockPasteUSD.pkgAdded", false))   // 追加中のドメインリロードで二重に追加しない
                {
                    SessionState.SetBool("StockPasteUSD.pkgAdded", true);
                    var pkg = UsePackageImporter ? "com.unity.importer.usd" : "com.unity.formats.usd@" + FormatsVersion;
                    Debug.Log("[StockPasteUSD] USD パッケージ (" + pkg + ") を追加します...");
                    UnityEditor.PackageManager.Client.Add(pkg);
                }
            }
            var t = EditorApplication.timeSinceStartup;
            if (t - _lastPoll < 1.0) return;
            _lastPoll = t;
            if (t - _lastPatchCheck >= 5.0) { _lastPatchCheck = t; PatchImporterIfNeeded(); }
            try
            {
                if (t - _lastBeat >= 2.0)
                {
                    _lastBeat = t;
                    Directory.CreateDirectory(Path.GetDirectoryName(SessionFile()));
                    var s = new Session
                    {
                        id = SessionId(), app = "unity", label = "Unity " + Application.unityVersion,
                        scene = UnityEngine.SceneManagement.SceneManager.GetActiveScene().name,
                        host = Environment.MachineName, user = Environment.UserName,
                        pid = System.Diagnostics.Process.GetCurrentProcess().Id, accept = true, ts = Now(), version = Version
                    };
                    File.WriteAllText(SessionFile(), JsonUtility.ToJson(s));
                }
                var inbox = Path.Combine(StockRoot(), "inbox", SessionId());
                if (Directory.Exists(inbox))
                {
                    foreach (var f in Directory.GetFiles(inbox, "*.json").OrderBy(x => x))
                    {
                        var msg = JsonUtility.FromJson<Message>(File.ReadAllText(f));
                        File.Delete(f);
                        var m = Find(msg.stock_id);
                        if (m != null) { Paste(m);
                            Debug.Log("[StockPasteUSD] " + (msg.from != null ? msg.from.label : "?") + " から「" + m.name + "」が届きました"); }
                    }
                }
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] " + e.Message); }
        }

        internal static List<Meta> List()
        {
            var res = new List<Meta>();
            var dir = Path.Combine(StockRoot(), "stocks");
            if (!Directory.Exists(dir)) return res;
            foreach (var d in Directory.GetDirectories(dir))
            {
                var mf = Path.Combine(d, "meta.json");
                if (Path.GetFileName(d).StartsWith(".") || !File.Exists(mf)) continue;
                try { var m = JsonUtility.FromJson<Meta>(File.ReadAllText(mf)); if (m != null && !string.IsNullOrEmpty(m.id)) res.Add(m); }
                catch { }
            }
            return res.OrderByDescending(m => m.created).ToList();
        }

        static Meta Find(string id) => List().FirstOrDefault(m => m.id == id);

        internal static void CopyDir(string src, string dst)
        {
            Directory.CreateDirectory(dst);
            foreach (var f in Directory.GetFiles(src))
            {
                var n = Path.GetFileName(f);
                if (n == "meta.json" || n == "thumb.png" || n.EndsWith(".tx")) continue;
                var to = Path.Combine(dst, n);
                if (!File.Exists(to) || new FileInfo(to).Length != new FileInfo(f).Length) File.Copy(f, to, true);
            }
            foreach (var d in Directory.GetDirectories(src)) CopyDir(d, Path.Combine(dst, Path.GetFileName(d)));
        }

        /// materials.json が使うテクスチャ（UDIM はタイルすべて）だけを、ストックとの相対位置を保ってコピーする。
        /// materials.json が読めなければ false（呼び出し側がフォルダごとコピーする）
        internal static bool CopyUsedTextures(string srcStock, string dstStock)
        {
            var jp = Path.Combine(srcStock, "materials.json");
            if (!File.Exists(jp)) return false;
            Dictionary<string, object> root;
            try { root = MaterialBuilder.ParseJson(File.ReadAllText(jp)) as Dictionary<string, object>; }
            catch { return false; }
            if (root == null) return false;
            var files = new HashSet<string>();
            void Walk(object o)
            {
                if (o is Dictionary<string, object> d)
                {
                    if (d.TryGetValue("file", out var f) && f is string fs && fs.Length > 0) files.Add(fs);
                    if (d.TryGetValue("bundled", out var bf) && bf is string bs && bs.Length > 0) files.Add(bs);   // Unity 専用データの画像
                    foreach (var v in d.Values) Walk(v);
                }
                else if (o is List<object> l) foreach (var v in l) Walk(v);
            }
            Walk(root.TryGetValue("materials", out var mats) ? mats : root);
            foreach (var rel0 in files)
            {
                // <UDIM> の「<>」は .NET のパス関数では使えない文字なので、いったん別の文字に置き換えて扱う
                var rel = rel0.Replace("<UDIM>", "@UDIM@");
                if (Path.IsPathRooted(rel)) continue;                    // 絶対パス（キャッシュ外）は MaterialBuilder がその場でコピーする
                var abs = Path.GetFullPath(Path.Combine(srcStock, rel));
                var to = Path.GetFullPath(Path.Combine(dstStock, rel));
                var dir = Path.GetDirectoryName(abs); var name = Path.GetFileName(abs);
                IEnumerable<string> list = name.Contains("@UDIM@")
                    ? (Directory.Exists(dir) ? Directory.GetFiles(dir, name.Replace("@UDIM@", "????")) : new string[0])
                    : (File.Exists(abs) ? new[] { abs } : new string[0]);
                foreach (var f in list)
                {
                    var dst = Path.Combine(Path.GetDirectoryName(to), Path.GetFileName(f));
                    Directory.CreateDirectory(Path.GetDirectoryName(dst));
                    if (!File.Exists(dst) || new FileInfo(dst).Length != new FileInfo(f).Length) File.Copy(f, dst, true);
                }
            }
            return true;
        }

        /// ストックをプロジェクトへコピーして USD Importer に読ませ、シーンに置く。
        /// ストックとテクスチャキャッシュの相対位置を保ってコピーするので、USD 内の相対パスがそのまま通る。
        /// <summary>動きだけのストック: 選んでいるキャラに、ボーン・ブレンドシェイプの名前で動きを付ける</summary>
        static GameObject PasteAnimation(Meta m)
        {
            var target = Selection.activeGameObject;
            if (target == null) { Debug.LogError("[StockPasteUSD] 動きを付けるキャラを選んでからペーストしてください"); return null; }
            while (target.transform.parent != null && Selection.gameObjects.Contains(target.transform.parent.gameObject)) target = target.transform.parent.gameObject;
            var usd = Path.Combine(StockRoot(), "stocks", m.id, string.IsNullOrEmpty(m.file) ? "stock.usdc" : m.file);
            var dir = AssetRoot + "/stocks/" + m.id;
            Directory.CreateDirectory(dir);
            var clip = AnimBuilder.Apply(target, Path.GetFullPath(usd), dir, m.name);
            if (clip == null) { Debug.LogError("[StockPasteUSD] 動きを付けられませんでした（ボーンの名前が合うキャラを選んでください）: " + m.name); return null; }
            Debug.Log("[StockPasteUSD] 動きを付けました: " + m.name + " → " + target.name);
            return target;
        }

        /// <summary>Unity 6 の USD パッケージ（com.unity.usd.core）は、プロジェクトのパスに全角文字があると
        /// 自分のプラグインを見つけられず、USD を開いた時点でエディターごと落ちる。落ちる前に止めて理由を出す</summary>
        internal static bool ProjectPathOk()
        {
            var proj = Path.GetDirectoryName(Application.dataPath) ?? "";
            if (IsAscii(proj) || FindType("Unity.USD.Core.InitUsd") == null) return true;
            var msg = "このプロジェクトのフォルダ名に全角文字（日本語など）が含まれているため、Unity 6 の USD パッケージが動きません" +
                      "（USD を開くとエディターが落ちます）。\nプロジェクトを半角英数字だけのフォルダ（例: C:\\UnityProjects\\MyGame）に移してから使ってください。\n\n" + proj;
            Debug.LogError("[StockPasteUSD] " + msg);
            if (!Application.isBatchMode) EditorUtility.DisplayDialog("Stock Paste USD", msg, "OK");
            return false;
        }

        internal static GameObject Paste(Meta m)
        {
            // マテリアルのストック（メッシュ無し）: 選んだオブジェクトに割り当てる（USD は読まない）
            if (MaterialStock.IsMaterialStock(m)) return MaterialStock.Paste(m);
            if (!ProjectPathOk()) return null;
            if (m.kind == "animation") return PasteAnimation(m);
            var root = StockRoot();
            var src = Path.Combine(root, "stocks", m.id);
            var file = string.IsNullOrEmpty(m.file) ? "stock.usdc" : m.file;
            if (!File.Exists(Path.Combine(src, file))) { Debug.LogError("[StockPasteUSD] ファイルが見つかりません: " + src); return null; }
            var dstDir = AssetRoot + "/stocks/" + m.id;
            // 一部だけ貼るときは別のフォルダに（全体を貼ったもののメッシュを上書きしないように）
            if (_include != null && _include.Count > 0)
                dstDir += "_part" + (string.Join("|", _include.OrderBy(x => x)).GetHashCode() & 0x7fffffff).ToString("x");
            // 全角の名前（Blender の「立方体」など）を含む .usdc は、Unity の USD が読めるよう名前を半角にした一時コピーを読む
            var ascii = UsdNames.AsciiSource(Path.Combine(src, file));
            bool renamed = UsdNames.IsTemp(ascii);
            _animSrc = m.animation ? Path.GetFullPath(renamed ? ascii : Path.Combine(src, file)) : null;
            _animName = m.name;
            Directory.CreateDirectory(dstDir);
            foreach (var f in new[] { "materials.json", "meta.json", "thumb.png", "mesh_extras.json", "mesh_extras.bin", "lights.json" })
                if (File.Exists(Path.Combine(src, f))) File.Copy(Path.Combine(src, f), Path.Combine(dstDir, f), true);
            // テクスチャはマテリアルが使うものだけコピーする（フォルダごとだと、使わない画像まで Unity が読み込んで重い）
            if (!CopyUsedTextures(src, dstDir))
                foreach (var h in m.tex_dirs ?? new string[0])
                {
                    var t = Path.Combine(root, "texcache", h);
                    if (Directory.Exists(t)) CopyDir(t, Path.Combine(AssetRoot, "texcache", h));
                }
            var tx = Path.Combine(src, "textures");
            if (Directory.Exists(tx)) CopyDir(tx, Path.Combine(dstDir, "textures"));
#if !SPU_HAS_IMPORTER
            if (FindType("Unity.Formats.USD.ImportHelpers") != null)
            {
                // 非表示のオブジェクトを外したレイヤー（ストック時に作られる visible.usda）があれば、それを読む（速い）
                // （名前を置き換えたときは使わない: visible.usda は元の名前で書かれていて読めない。非表示のものは読み込み後に捨てる）
                var vis = Path.Combine(src, "visible.usda");
                var path = renamed ? ascii : !MaterialBuilder.IncludeHidden && File.Exists(vis) ? vis : Path.Combine(src, file);
                try { return PasteWithFormats(path, dstDir, m); }
                finally { UsdNames.Cleanup(ascii); }
            }
#endif
            // Unity の USD Importer はプロジェクト外への参照（別ファイルのメッシュ、UDIM テクスチャなど）を読めないので、
            // 1 つのファイルにまとめ、テクスチャ参照を取り除いたものを読み込ませる（マテリアルは materials.json から作り直す）
            var assetPath = dstDir + "/stock.usdc";
            var sw = System.Diagnostics.Stopwatch.StartNew(); var lap = new List<string>();
            Action<string> Lap = n => { lap.Add(n + " " + sw.Elapsed.TotalSeconds.ToString("0.0") + "s"); sw.Restart(); };
            // 非表示のオブジェクトを外したレイヤー（visible.usda）があれば、それをまとめる（読み込む量が減る）
            var visU = Path.Combine(src, "visible.usda");
            var srcU = renamed ? ascii : !MaterialBuilder.IncludeHidden && File.Exists(visU) ? visU : Path.Combine(src, file);
            try { Flatten(srcU, Path.GetFullPath(assetPath)); }
            catch (Exception e) { Debug.LogError("[StockPasteUSD] USD をまとめられません: " + e.Message); UsdNames.Cleanup(ascii); return null; }
            // 動きはまとめたファイル（名前は半角のまま）から読む。一時コピーはもう使わない
            if (renamed) { if (_animSrc != null) _animSrc = Path.GetFullPath(assetPath); UsdNames.Cleanup(ascii); }
            Lap("まとめ");
            // 「USD のルート」の設定を .meta に先に書いておく（あとから切り替えると、大きなファイルを 2 回読み込むことになる）
            PrepareUsdRootMeta(assetPath);
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            AssetDatabase.ImportAsset(assetPath, ImportAssetOptions.ForceSynchronousImport);
            var imp = AssetImporter.GetAtPath(assetPath);
            if (imp != null)
            {
                // 「USD のルート」に指定しないと、Importer はシーンを作らない
                var so = new SerializedObject(imp);
                var prop = so.FindProperty("isUsdRoot");
                if (prop != null && !prop.boolValue) { prop.boolValue = true; so.ApplyModifiedPropertiesWithoutUndo(); imp.SaveAndReimport(); }
            }
            Lap("読み込み");
            var go = Place(assetPath, m.name);
            Lap("配置・マテリアル");
            Debug.Log("[StockPasteUSD] 時間: " + string.Join(" / ", lap));
            if (go == null)
            {
                // インポートが遅れて終わることがあるので、少し待ってからもう一度試す
                int tries = 0;
                EditorApplication.CallbackFunction retry = null;
                double next = EditorApplication.timeSinceStartup + 1.0;
                retry = () =>
                {
                    if (EditorApplication.timeSinceStartup < next) return;
                    next = EditorApplication.timeSinceStartup + 1.0;
                    if (Place(assetPath, m.name) != null || ++tries >= 10)
                    {
                        EditorApplication.update -= retry;
                        if (tries >= 10)
                            Debug.LogError("[StockPasteUSD] USD を読み込めません: " + assetPath +
                                           "  （Package Manager で com.unity.importer.usd が入っているか確認してください）");
                    }
                };
                EditorApplication.update += retry;
            }
            return go;
        }

        // ---------------- Unity 2022.3 以前: com.unity.formats.usd で読み込む ----------------
        // （パッケージのアセンブリ名がバージョンで変わるため、リフレクションで呼ぶ）
        static Type FindType(string fullName)
        {
            foreach (var a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = null;
                try { t = a.GetType(fullName); } catch { }
                if (t != null) return t;
            }
            return null;
        }

        static void SetField(object o, string name, Func<Type, object> value)
        {
            var f = o.GetType().GetField(name);
            if (f != null) { try { f.SetValue(o, value(f.FieldType)); } catch { } }
        }

        /// USD の読み込みは Z を反転して左手系にするため、モデルが後ろを向く。
        /// FBX の読み込み（X を反転）と同じ向きになるよう、中身を Y 軸で 180° 回す（ルートは 0 のまま）
        /// Z-up のステージでは USD パッケージがルートに X 90° の回転を付ける。180° をその下で回すと上下が逆になるので、
        /// ルートの回転も中身に焼き込み（ワールドの Y 軸で 180°）、ルートは回転なしにする
        static void FaceLikeFbx(GameObject go)
        {
            var r = Quaternion.Euler(0, 180, 0) * go.transform.localRotation;
            foreach (Transform c in go.transform)
            {
                c.localPosition = r * c.localPosition;
                c.localRotation = r * c.localRotation;
            }
            go.transform.localRotation = Quaternion.identity;
        }

        // ---------------- ブレンドシェイプと頂点カラー（旧パッケージは読まないので mesh_extras.json から付ける） ----------------
        static float[] Floats(object o)
        {
            var l = o as List<object>;
            if (l == null) return new float[0];
            var a = new float[l.Count];
            for (int i = 0; i < a.Length; i++) a[i] = l[i] is double d ? (float)d : 0f;
            return a;
        }

        static void ApplyMeshExtras(GameObject go, string jsonPath)
        {
            if (!File.Exists(jsonPath)) return;
            var rootJ = MaterialBuilder.ParseJson(File.ReadAllText(jsonPath)) as Dictionary<string, object>;
            var meshes = rootJ?["meshes"] as Dictionary<string, object>;
            if (meshes == null) return;
            // 版 2: 数値は .bin（float32 / int32）に入っていて、JSON には [バイト位置, 個数] だけがある（大きなメッシュでも速い）
            byte[] bin = null;
            if (rootJ.TryGetValue("bin", out var bn0) && bn0 is string bname)
            {
                var bp = Path.Combine(Path.GetDirectoryName(jsonPath), bname);
                if (File.Exists(bp)) bin = File.ReadAllBytes(bp);
            }
            float[] FA(object o)
            {
                if (bin != null && o is List<object> l && l.Count == 2 && l[0] is double d0 && l[1] is double d1)
                {
                    int off = (int)d0, n = (int)d1; var a = new float[n];
                    Buffer.BlockCopy(bin, off, a, 0, n * 4); return a;
                }
                return Floats(o);
            }
            int[] IA(object o)
            {
                if (bin != null && o is List<object> l && l.Count == 2 && l[0] is double d0 && l[1] is double d1)
                {
                    int off = (int)d0, n = (int)d1; var a = new int[n];
                    Buffer.BlockCopy(bin, off, a, 0, n * 4); return a;
                }
                return Floats(o).Select(f => (int)f).ToArray();
            }
            int total = 0;
            foreach (var smr in go.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                if (smr.sharedMesh == null || !meshes.TryGetValue(smr.name, out var mo) || !(mo is Dictionary<string, object> md)) continue;
                var pts = FA(md["points"]); int np = pts.Length / 3;
                var mesh = smr.sharedMesh; var verts = mesh.vertices;
                if (np == 0 || verts.Length == 0) continue;
                // USD の頂点 → Unity の頂点: 向き（X / Z の反転）・スケール・位置ずれを外接箱から求め、頂点位置で対応付ける
                Bounds pb = new Bounds(new Vector3(pts[0], pts[1], pts[2]), Vector3.zero);
                for (int i = 1; i < np; i++) pb.Encapsulate(new Vector3(pts[3 * i], pts[3 * i + 1], pts[3 * i + 2]));
                var vb = mesh.bounds;
                float s = pb.size.y > 1e-9f ? vb.size.y / pb.size.y : Mathf.Max(vb.size.x, vb.size.z) / Mathf.Max(1e-9f, Mathf.Max(pb.size.x, pb.size.z));
                float cell = Mathf.Max(vb.size.magnitude, 1e-6f) * 2e-5f;
                int[] best = null; int bestHits = -1; Vector3 bestSign = Vector3.one;
                foreach (var sign in new[] { new Vector3(1, 1, -1), new Vector3(-1, 1, 1), Vector3.one, new Vector3(-1, 1, -1) })
                {
                    var sc = Vector3.Scale(sign, Vector3.one * s);
                    var off = vb.center - Vector3.Scale(pb.center, sc);
                    var grid = new Dictionary<(long, long, long), int>(np);
                    for (int i = 0; i < np; i++)
                    {
                        var q = Vector3.Scale(new Vector3(pts[3 * i], pts[3 * i + 1], pts[3 * i + 2]), sc) + off;
                        var k = ((long)Math.Round(q.x / cell), (long)Math.Round(q.y / cell), (long)Math.Round(q.z / cell));
                        if (!grid.ContainsKey(k)) grid[k] = i;
                    }
                    var map = new int[verts.Length]; int hits = 0;
                    for (int v = 0; v < verts.Length; v++)
                    {
                        var p = verts[v]; long x = (long)Math.Round(p.x / cell), y = (long)Math.Round(p.y / cell), z = (long)Math.Round(p.z / cell);
                        int found = -1;
                        if (!grid.TryGetValue((x, y, z), out found))
                        {
                            found = -1;
                            for (int dx = -1; dx <= 1 && found < 0; dx++) for (int dy = -1; dy <= 1 && found < 0; dy++) for (int dz = -1; dz <= 1 && found < 0; dz++)
                                if (grid.TryGetValue((x + dx, y + dy, z + dz), out var f2)) found = f2;
                        }
                        map[v] = found; if (found >= 0) hits++;
                    }
                    if (hits > bestHits) { bestHits = hits; best = map; bestSign = sc; }
                    if (hits == verts.Length) break;
                }
                if (best == null || bestHits < verts.Length * 0.95f)
                {
                    Debug.LogWarning("[StockPasteUSD] " + smr.name + ": 頂点を対応付けられないのでブレンドシェイプ・頂点カラーを付けません（" + bestHits + "/" + verts.Length + "）");
                    continue;
                }
                if (md.TryGetValue("colors", out var co))
                {
                    var cf = FA(co);
                    if (cf.Length >= np * 4)
                    {
                        var cols = new Color[verts.Length];
                        for (int v = 0; v < verts.Length; v++)
                        {
                            int pi = best[v];
                            cols[v] = pi >= 0 ? new Color(cf[4 * pi], cf[4 * pi + 1], cf[4 * pi + 2], cf[4 * pi + 3]) : Color.white;
                        }
                        mesh.colors = cols;
                        EditorUtility.SetDirty(mesh);
                    }
                }
                mesh.ClearBlendShapes();
                var shapes = (md.TryGetValue("shapes", out var so0) ? so0 : null) as List<object> ?? new List<object>();
                var delta = new Vector3[np]; var dv = new Vector3[verts.Length];
                foreach (var so in shapes)
                {
                    var sd = so as Dictionary<string, object>;
                    var idx = IA(sd["indices"]); var offs = FA(sd["offsets"]);
                    Array.Clear(delta, 0, np);
                    for (int i = 0; i < idx.Length && 3 * i + 2 < offs.Length; i++)
                    {
                        int pi = idx[i];
                        if (pi >= 0 && pi < np) delta[pi] = Vector3.Scale(new Vector3(offs[3 * i], offs[3 * i + 1], offs[3 * i + 2]), bestSign);
                    }
                    for (int v = 0; v < verts.Length; v++) dv[v] = best[v] >= 0 ? delta[best[v]] : Vector3.zero;
                    var name = sd["name"] as string;
                    if (mesh.GetBlendShapeIndex(name) >= 0) name += "_" + total;
                    mesh.AddBlendShapeFrame(name, 100f, dv, null, null);
                    total++;
                }
                EditorUtility.SetDirty(mesh);
            }
            if (total > 0) { AssetDatabase.SaveAssets(); Debug.Log("[StockPasteUSD] ブレンドシェイプ: " + total + " 個"); }
        }

        /// <summary>読み込みでルートに付いた単位変換のスケール（cm → m の 0.01 など）を、ボーンの位置とメッシュに焼き込む。
        /// FBX の読み込みと同じく、ルートのスケールが 1 のキャラクターになる（Humanoid やアニメーションが正しく動くように）</summary>
        // ---------- 頂点の結合（旧パッケージは面ごとに頂点をばらすので、同じ頂点をまとめる） ----------
        struct VKey : IEquatable<VKey>
        {
            public Vector3 p, n; public Vector4 t; public Vector2 u0, u1; public Color c;
            public ulong w, b;      // スキンのウェイト・ブレンドシェイプの差分のハッシュ（無ければ 0）
            public bool Equals(VKey o) => p == o.p && n == o.n && t == o.t && u0 == o.u0 && u1 == o.u1 && c == o.c && w == o.w && b == o.b;
            public override bool Equals(object o) => o is VKey k && Equals(k);
            public override int GetHashCode()
            {
                unchecked
                {
                    int h = p.GetHashCode();
                    h = h * 31 + n.GetHashCode(); h = h * 31 + u0.GetHashCode();
                    return h;
                }
            }
        }

        /// <summary>位置・法線・接線・UV・頂点カラーがすべて同じ頂点を 1 つにする（形は変わらない）。
        /// 背景 1 つでメッシュのデータが 1/3〜1/5 になり、保存も描画も速くなる。
        /// スキンメッシュはウェイト（ボーンと重み）、ブレンドシェイプ付きは全フレームの差分（位置・法線・接線）も同じ頂点だけをまとめる</summary>
        class WeldJob
        {
            public Mesh m; public int n;
            public List<Vector3> pos, nrm; public List<Vector4> tan; public List<Vector2> uv0, uv1; public List<Color> col;
            public bool hn, ht, h0, h1, hc;
            public byte[] bpv; public BoneWeight1[] bw; public int[] bwStart;      // スキン（無ければ null）
            public ulong[] wh, bh;                                                  // 頂点ごとのウェイト・ブレンドシェイプのハッシュ
            public List<(string name, List<(float w, Vector3[] dv, Vector3[] dn, Vector3[] dt)> frames)> shapes;
            public int[] remap; public List<int> keep;
        }

        static ulong Fnv(ulong h, int v) { unchecked { return (h ^ (uint)v) * 1099511628211UL; } }
        static ulong FnvF(ulong h, float v) => Fnv(h, BitConverter.ToInt32(BitConverter.GetBytes(v), 0));

        /// <summary>中身がまったく同じメッシュ（ストックでまとめた同じ形など）を 1 つにして共有する。
        /// シーンとアセットが軽くなり、同じマテリアルなら GPU インスタンシングでまとめて描ける。戻り値: 置き換えた元のメッシュ</summary>
        static List<Mesh> ShareIdenticalMeshes(GameObject go)
        {
            var byKey = new Dictionary<string, Mesh>();
            var replaced = new List<Mesh>();
            foreach (var mf in go.GetComponentsInChildren<MeshFilter>(true))
            {
                var m = mf.sharedMesh;
                if (m == null || !m.isReadable) continue;
                var key = MeshKey(m);
                if (byKey.TryGetValue(key, out var first))
                {
                    if (first != m) { mf.sharedMesh = first; if (!replaced.Contains(m)) replaced.Add(m); }
                }
                else byKey[key] = m;
            }
            return replaced;
        }

        static string MeshKey(Mesh m)
        {
            unchecked
            {
                ulong h = 1469598103934665603UL;
                void I(int v) { h = (h ^ (uint)v) * 1099511628211UL; }
                void V3(Vector3[] a) { I(a.Length); foreach (var v in a) { I(v.x.GetHashCode()); I(v.y.GetHashCode()); I(v.z.GetHashCode()); } }
                V3(m.vertices); V3(m.normals);
                var uv = new List<Vector2>(); m.GetUVs(0, uv); I(uv.Count); foreach (var v in uv) { I(v.x.GetHashCode()); I(v.y.GetHashCode()); }
                var cols = m.colors; I(cols.Length); foreach (var c in cols) { I(c.r.GetHashCode()); I(c.g.GetHashCode()); I(c.b.GetHashCode()); I(c.a.GetHashCode()); }
                I(m.subMeshCount);
                for (int i = 0; i < m.subMeshCount; i++) { var t = m.GetIndices(i); I(t.Length); foreach (var x in t) I(x); }
                I(m.blendShapeCount);
                return m.vertexCount + ":" + m.subMeshCount + ":" + h.ToString("x16");
            }
        }

        static int WeldMeshes(GameObject go)
        {
            // 1) メッシュのデータを取り出す（Unity の API はメインスレッドだけ）
            var jobs = new List<WeldJob>();
            var done = new HashSet<Mesh>();
            var meshes = go.GetComponentsInChildren<MeshFilter>(true).Select(x => x.sharedMesh)
                .Concat(go.GetComponentsInChildren<SkinnedMeshRenderer>(true).Select(x => x.sharedMesh));
            foreach (var m in meshes)
            {
                if (m == null || !done.Add(m) || AssetDatabase.Contains(m) || !m.isReadable) continue;
                int n = m.vertexCount; if (n < 3) continue;
                // UV が 3 成分以上のメッシュはまとめない（2 成分として書き戻すと情報が落ちる）
                if (m.GetVertexAttributeDimension(UnityEngine.Rendering.VertexAttribute.TexCoord0) > 2 ||
                    m.GetVertexAttributeDimension(UnityEngine.Rendering.VertexAttribute.TexCoord1) > 2 ||
                    m.HasVertexAttribute(UnityEngine.Rendering.VertexAttribute.TexCoord2)) continue;
                var j = new WeldJob { m = m, n = n, pos = new List<Vector3>(n), nrm = new List<Vector3>(n), tan = new List<Vector4>(n),
                                      uv0 = new List<Vector2>(n), uv1 = new List<Vector2>(n), col = new List<Color>(n) };
                m.GetVertices(j.pos); m.GetNormals(j.nrm); m.GetTangents(j.tan); m.GetUVs(0, j.uv0); m.GetUVs(1, j.uv1); m.GetColors(j.col);
                j.hn = j.nrm.Count == n; j.ht = j.tan.Count == n; j.h0 = j.uv0.Count == n; j.h1 = j.uv1.Count == n; j.hc = j.col.Count == n;
                // スキンのウェイト（1 頂点に何本でも）
                var per = m.GetBonesPerVertex();
                if (per.Length == n)
                {
                    j.bpv = per.ToArray(); j.bw = m.GetAllBoneWeights().ToArray();
                    j.bwStart = new int[n + 1];
                    for (int i = 0; i < n; i++) j.bwStart[i + 1] = j.bwStart[i] + j.bpv[i];
                    if (j.bwStart[n] != j.bw.Length) continue;      // 形が合わないものは触らない
                }
                // ブレンドシェイプ（全フレームの差分）
                if (m.blendShapeCount > 0)
                {
                    j.shapes = new List<(string, List<(float, Vector3[], Vector3[], Vector3[])>)>();
                    for (int s = 0; s < m.blendShapeCount; s++)
                    {
                        var fr = new List<(float, Vector3[], Vector3[], Vector3[])>();
                        for (int f = 0; f < m.GetBlendShapeFrameCount(s); f++)
                        {
                            var dv = new Vector3[n]; var dn = new Vector3[n]; var dt = new Vector3[n];
                            m.GetBlendShapeFrameVertices(s, f, dv, dn, dt);
                            fr.Add((m.GetBlendShapeFrameWeight(s, f), dv, dn, dt));
                        }
                        j.shapes.Add((m.GetBlendShapeName(s), fr));
                    }
                }
                jobs.Add(j);
            }
            // 2) 同じ頂点を探す（メッシュごとに並列）
            System.Threading.Tasks.Parallel.ForEach(jobs, j =>
            {
                var map = new Dictionary<VKey, int>(j.n);
                j.remap = new int[j.n]; j.keep = new List<int>(j.n);
                for (int i = 0; i < j.n; i++)
                {
                    ulong wh = 0, bh = 0;
                    if (j.bpv != null)
                    {
                        wh = 1469598103934665603UL;
                        for (int q = j.bwStart[i]; q < j.bwStart[i + 1]; q++) { wh = Fnv(wh, j.bw[q].boneIndex); wh = FnvF(wh, j.bw[q].weight); }
                        wh = Fnv(wh, j.bpv[i]);
                    }
                    if (j.shapes != null)
                    {
                        bh = 1469598103934665603UL;
                        foreach (var s in j.shapes)
                            foreach (var f in s.frames)
                            {
                                var a = f.dv[i]; var b = f.dn[i]; var c = f.dt[i];
                                bh = FnvF(FnvF(FnvF(bh, a.x), a.y), a.z); bh = FnvF(FnvF(FnvF(bh, b.x), b.y), b.z); bh = FnvF(FnvF(FnvF(bh, c.x), c.y), c.z);
                            }
                    }
                    var k = new VKey { p = j.pos[i], n = j.hn ? j.nrm[i] : default, t = j.ht ? j.tan[i] : default,
                                       u0 = j.h0 ? j.uv0[i] : default, u1 = j.h1 ? j.uv1[i] : default, c = j.hc ? j.col[i] : default,
                                       w = wh, b = bh };
                    if (!map.TryGetValue(k, out var x)) { x = j.keep.Count; map[k] = x; j.keep.Add(i); }
                    j.remap[i] = x;
                }
            });
            // 3) 書き戻す（メインスレッド）
            int before = 0, after = 0;
            foreach (var j in jobs)
            {
                before += j.n;
                if (j.keep.Count > j.n * 0.9) { after += j.n; continue; }      // ほとんど減らないものはそのまま
                var m = j.m; var keep = j.keep;
                var subs = new List<int[]>(); var topo = new List<MeshTopology>();
                for (int s = 0; s < m.subMeshCount; s++) { subs.Add(m.GetIndices(s)); topo.Add(m.GetTopology(s)); }
                List<T> Pick<T>(List<T> src) { var r = new List<T>(keep.Count); foreach (var i in keep) r.Add(src[i]); return r; }
                var bounds = m.bounds;
                var bindposes = m.bindposes;
                m.ClearBlendShapes();
                m.Clear();
                m.indexFormat = keep.Count > 65535 ? UnityEngine.Rendering.IndexFormat.UInt32 : UnityEngine.Rendering.IndexFormat.UInt16;
                m.SetVertices(Pick(j.pos));
                if (j.hn) m.SetNormals(Pick(j.nrm));
                if (j.ht) m.SetTangents(Pick(j.tan));
                if (j.h0) m.SetUVs(0, Pick(j.uv0));
                if (j.h1) m.SetUVs(1, Pick(j.uv1));
                if (j.hc) m.SetColors(Pick(j.col));
                m.subMeshCount = subs.Count;
                for (int s = 0; s < subs.Count; s++)
                {
                    var idx = subs[s]; for (int i = 0; i < idx.Length; i++) idx[i] = j.remap[idx[i]];
                    m.SetIndices(idx, topo[s], s, false);
                }
                if (j.bpv != null)
                {
                    var per = new List<byte>(keep.Count); var all = new List<BoneWeight1>(j.bw.Length);
                    foreach (var i in keep) { per.Add(j.bpv[i]); for (int q = j.bwStart[i]; q < j.bwStart[i + 1]; q++) all.Add(j.bw[q]); }
                    using (var np = new Unity.Collections.NativeArray<byte>(per.ToArray(), Unity.Collections.Allocator.Temp))
                    using (var nw = new Unity.Collections.NativeArray<BoneWeight1>(all.ToArray(), Unity.Collections.Allocator.Temp))
                        m.SetBoneWeights(np, nw);
                }
                if (bindposes != null && bindposes.Length > 0) m.bindposes = bindposes;
                if (j.shapes != null)
                {
                    Vector3[] P(Vector3[] src) { var r = new Vector3[keep.Count]; for (int i = 0; i < r.Length; i++) r[i] = src[keep[i]]; return r; }
                    foreach (var s in j.shapes)
                        foreach (var f in s.frames)
                            m.AddBlendShapeFrame(s.name, f.w, P(f.dv), P(f.dn), P(f.dt));
                }
                m.bounds = bounds;
                after += keep.Count;
            }
            return before - after;
        }

        static void BakeRootScale(GameObject go)
        {
            var sc = go.transform.localScale;
            float s = sc.x;
            if (Mathf.Abs(sc.x - sc.y) > 1e-6f * Mathf.Abs(s) || Mathf.Abs(sc.x - sc.z) > 1e-6f * Mathf.Abs(s) || Mathf.Abs(s - 1f) < 1e-6f || s <= 0f) return;
            foreach (var t in go.GetComponentsInChildren<Transform>(true))
                if (t != go.transform) t.localPosition *= s;
            var done = new HashSet<Mesh>();
            foreach (var r in go.GetComponentsInChildren<Renderer>(true))
            {
                var mf = r.GetComponent<MeshFilter>(); var smr = r as SkinnedMeshRenderer;
                var mesh = mf ? mf.sharedMesh : smr ? smr.sharedMesh : null;
                if (mesh == null) continue;
                if (done.Add(mesh))
                {
                    var v = mesh.vertices; for (int i = 0; i < v.Length; i++) v[i] *= s; mesh.vertices = v;
                    var bp = mesh.bindposes;
                    if (bp != null && bp.Length > 0)
                    {
                        for (int i = 0; i < bp.Length; i++) { bp[i].m03 *= s; bp[i].m13 *= s; bp[i].m23 *= s; }
                        mesh.bindposes = bp;
                    }
                    if (mesh.blendShapeCount > 0)
                    {
                        var shapes = new List<(string, List<(float, Vector3[], Vector3[], Vector3[])>)>();
                        for (int i = 0; i < mesh.blendShapeCount; i++)
                        {
                            var frames = new List<(float, Vector3[], Vector3[], Vector3[])>();
                            for (int f = 0; f < mesh.GetBlendShapeFrameCount(i); f++)
                            {
                                var dv = new Vector3[mesh.vertexCount]; var dn = new Vector3[mesh.vertexCount]; var dt = new Vector3[mesh.vertexCount];
                                mesh.GetBlendShapeFrameVertices(i, f, dv, dn, dt);
                                for (int k = 0; k < dv.Length; k++) dv[k] *= s;
                                frames.Add((mesh.GetBlendShapeFrameWeight(i, f), dv, dn, dt));
                            }
                            shapes.Add((mesh.GetBlendShapeName(i), frames));
                        }
                        mesh.ClearBlendShapes();
                        foreach (var (name, frames) in shapes)
                            foreach (var (w, dv, dn, dt) in frames) mesh.AddBlendShapeFrame(name, w, dv, dn, dt);
                    }
                    mesh.RecalculateBounds();
                    if (AssetDatabase.Contains(mesh)) EditorUtility.SetDirty(mesh);
                }
                if (smr)
                {
                    var b = smr.localBounds;
                    smr.localBounds = new Bounds(b.center * s, b.size * s);
                }
            }
            go.transform.localScale = Vector3.one;
            AssetDatabase.SaveAssets();
        }

        static GameObject PasteWithFormats(string usdPath, string dstDir, Meta m)
        {
            object scene = null;
            try
            {
                var sw = System.Diagnostics.Stopwatch.StartNew(); var lap = new List<string>();
                void Lap(string what) { lap.Add(what + " " + (sw.ElapsedMilliseconds / 1000.0).ToString("0.0") + "s"); sw.Restart(); }
                InitAnyUsd();
                var sceneT = FindType("USD.NET.Scene");
                scene = sceneT.GetMethod("Open", new[] { typeof(string) }).Invoke(null, new object[] { Path.GetFullPath(usdPath) });
                if (scene == null) throw new Exception("開けません: " + usdPath);
#if SPU_HAS_USD || SPU_HAS_FORMATS
                try
                {
                    // ボーン 5 本以上の頂点を 4 本に（元のファイルは変えず、メモリ上のセッションレイヤーに書く）
                    if (sceneT.GetProperty("Stage")?.GetValue(scene) is pxr.UsdStage st)
                    {
                        st.SetEditTarget(new pxr.UsdEditTarget(st.GetSessionLayer()));
                        KeepOnly(st, _include);
                        int nfix = LimitSkinInfluences(st);
                        if (nfix > 0) Debug.Log("[StockPasteUSD] ボーン 5 本以上のウェイトを 4 本に絞りました: " + nfix + " メッシュ");
                        // テクスチャの画像は読ませない（マテリアルは materials.json から作り直すので不要。
                        // 読ませると USD パッケージが Assets 直下に *.metalicRough.png などを書き出して遅く、散らかる）。
                        // ノードのつながりは残す: USD パッケージは「テクスチャ → UV の読み取りノード」のつながりを見て
                        // メッシュの UV（primvars:st など）を読むので、つながりを切ると UV の無いメッシュになる
                        var blk = new List<pxr.UsdAttribute>();
                        foreach (pxr.UsdPrim p in st.Traverse())
                        {
                            if ((string)p.GetTypeName() != "Shader") continue;
                            var fa = p.GetAttribute(new pxr.TfToken("inputs:file"));
                            if (fa != null && fa.IsValid() && fa.HasAuthoredValue()) blk.Add(fa);
                        }
                        foreach (var a in blk) a.Block();
                    }
                }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 読み込み前の調整（ウェイト・テクスチャ）ができません: " + e.Message); }
#endif
                var optT = FindType("Unity.Formats.USD.SceneImportOptions");
                var opt = Activator.CreateInstance(optT);
                // マテリアルは materials.json から作り直す。名前で対応付けるので、USD のマテリアルは仮に読み込む
                SetField(opt, "materialImportMode", t => Enum.Parse(t, "ImportPreviewSurface"));
                SetField(opt, "importSkinning", t => true);
                SetField(opt, "importSkinWeights", t => true);
                SetField(opt, "payloadPolicy", t => Enum.Parse(t, "LoadAll"));
                SetField(opt, "importMeshes", t => true);
                SetField(opt, "importHierarchy", t => true);
                // センチメートルのシーン（Maya / Max など）を Unity のメートルにそろえる
                double mpu = m.meters_per_unit > 0 ? m.meters_per_unit : 1.0;
                SetField(opt, "scale", t => Convert.ChangeType(mpu, t));
                var mi = FindType("Unity.Formats.USD.ImportHelpers").GetMethods()
                    .First(x => x.Name == "ImportSceneAsGameObject" && x.GetParameters().Length == 3);
                var go = (GameObject)mi.Invoke(null, new object[] { scene, null, opt });
                Lap("読み込み（" + Path.GetFileName(usdPath) + "・" + (go ? go.GetComponentsInChildren<Renderer>(true).Length : 0) + " メッシュ）");
                if (go == null) throw new Exception("読み込み結果が空です");
                UsdNames.DecodeNames(go);          // 半角にして読んだ全角の名前を元に戻す
                go.name = m.name;
                FaceLikeFbx(go);
                // USD パッケージの部品（UsdAsset / UsdPrimSource など）は外す。元の USD とつながったままだと、
                // 選択したときにインスペクターが「No stage root found」を出し続ける（形状とマテリアルはアセットとして保存する）
                foreach (var c in go.GetComponentsInChildren<Component>(true))
                    if (c != null && c.GetType().Namespace == "Unity.Formats.USD" && !(c is Transform)) UnityEngine.Object.DestroyImmediate(c);
                // 非表示のオブジェクト（USD の visibility = invisible は非アクティブで読み込まれる）は捨てる。
                // 大きな背景では、映り込み用の複製や差し替え用の小物などが多く、アセットの保存とシーンが重くなるため
                if (!MaterialBuilder.IncludeHidden)
                {
                    // 見えているスキンメッシュが使うボーン（とその親）は、非表示でも消さない
                    var keep = new HashSet<Transform>();
                    foreach (var smr in go.GetComponentsInChildren<SkinnedMeshRenderer>(false))
                        foreach (var b in smr.bones)
                            for (var t = b; t != null && t != go.transform; t = t.parent) keep.Add(t);
                    var hidden = go.GetComponentsInChildren<Transform>(true)
                        .Where(t => t != go.transform && !t.gameObject.activeSelf && !keep.Contains(t)).Select(t => t.gameObject).ToList();
                    if (hidden.Count > 0 && go.GetComponentsInChildren<Renderer>(false).Length > 0)
                        foreach (var h in hidden) if (h != null) UnityEngine.Object.DestroyImmediate(h);
                }
                Lap("整理");
                // ブレンドシェイプ・頂点カラー・単位の焼き込みは、アセットにする前（メモリ上）で行う（保存し直しを避ける）
                try { ApplyMeshExtras(go, Path.Combine(dstDir, "mesh_extras.json")); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] ブレンドシェイプ・頂点カラーを付けられませんでした: " + e.Message); }
                try { int w = WeldMeshes(go); if (w > 0) Debug.Log("[StockPasteUSD] 重なった頂点をまとめました: -" + w + " 頂点"); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 頂点をまとめられませんでした: " + e.Message); }
                try { BakeRootScale(go); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 単位の変換を形に焼き込めませんでした: " + e.Message); }
                Lap("ブレンドシェイプ・頂点カラー・単位");
                try
                {
                    var dup = ShareIdenticalMeshes(go);
                    foreach (var d in dup) if (!AssetDatabase.Contains(d)) UnityEngine.Object.DestroyImmediate(d);
                    if (dup.Count > 0) Debug.Log("[StockPasteUSD] 同じ形のメッシュを共有にしました: " + dup.Count + " 個");
                }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 同じ形のメッシュを共有にできませんでした: " + e.Message); }
                // メッシュをアセットとして保存（シーンに埋め込まないので、シーンが軽く、プレハブにもできる）。
                // メッシュが数百〜数千ある背景でも速いように、1 つのファイル（Meshes.asset）にまとめて入れる。
                // 同じストックを何度ペーストしても増やさず、同じ名前のメッシュは中身だけ更新する
                var containerPath = dstDir + "/Meshes.asset";
                var existing = new Dictionary<string, Mesh>();
                var mainType = MeshesType();
                var oldMain = AssetDatabase.LoadMainAssetAtPath(containerPath);
                if (oldMain != null && mainType != null && oldMain.GetType() != mainType)
                {
                    // 以前の形式（テキスト保存のメッシュ）は作り直す
                    AssetDatabase.DeleteAsset(containerPath); oldMain = null;
                }
                foreach (var x in AssetDatabase.LoadAllAssetsAtPath(containerPath).OfType<Mesh>())
                    if (!existing.ContainsKey(x.name)) existing[x.name] = x;
                bool hasContainer = oldMain != null;
                if (!hasContainer && mainType != null)
                {
                    var holder = ScriptableObject.CreateInstance(mainType);
                    holder.name = "Meshes";
                    AssetDatabase.CreateAsset(holder, containerPath);
                    hasContainer = true;
                }
                var saved = new Dictionary<Mesh, Mesh>();
                var usedNames = new HashSet<string>();
                var dispose = new List<Mesh>();
                // まとめて書く（1 つずつ書くと、背景で数百メッシュのとき保存だけで 20 秒近くかかる）
                AssetDatabase.StartAssetEditing();
                try
                {
                foreach (var r in go.GetComponentsInChildren<Renderer>(true))
                {
                    var mf = r.GetComponent<MeshFilter>(); var smr = r as SkinnedMeshRenderer;
                    var mesh = mf ? mf.sharedMesh : smr ? smr.sharedMesh : null;
                    if (mesh == null || AssetDatabase.Contains(mesh)) continue;
                    if (!saved.TryGetValue(mesh, out var asset))
                    {
                        var bn = System.Text.RegularExpressions.Regex.Replace(r.name, @"[^\p{L}\p{Nd}_\-]", "_");    // 日本語の名前は残す
                        var nm = bn; for (int k = 1; !usedNames.Add(nm); k++) nm = bn + "_" + k;
                        if (existing.TryGetValue(nm, out asset)) { EditorUtility.CopySerialized(mesh, asset); asset.name = nm; dispose.Add(mesh); }
                        else
                        {
                            mesh.name = nm; asset = mesh;
                            // 1 つ目のメッシュをメインアセットにするとファイル名（Meshes）に改名されるので、空の入れ物をメインにする
                            if (!hasContainer) { AssetDatabase.CreateAsset(new Mesh { name = "Meshes" }, containerPath); hasContainer = true; }
                            AssetDatabase.AddObjectToAsset(mesh, containerPath);
                        }
                        saved[mesh] = asset;
                    }
                    if (mf) mf.sharedMesh = asset; else if (smr) smr.sharedMesh = asset;
                }
                }
                finally { AssetDatabase.StopAssetEditing(); }
                foreach (var d in dispose) UnityEngine.Object.DestroyImmediate(d);
                AssetDatabase.SaveAssets();
                Lap("メッシュ保存");
                try { MaterialBuilder.Apply(go, dstDir); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] マテリアルを組み直せませんでした: " + e); }
                if (MaterialBuilder.Humanoid)
                {
                    Lap("マテリアル・テクスチャ");
                    try { HumanoidBuilder.Apply(go, dstDir); }
                    catch (Exception e) { Debug.LogWarning("[StockPasteUSD] Humanoid を作れませんでした: " + e.Message); }
                }
                ApplyAnimation(go, dstDir);
                try { LightBuilder.Apply(go, dstDir); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] ライトを作れませんでした: " + e); }
                Undo.RegisterCreatedObjectUndo(go, "Stock Paste USD");
                Selection.activeGameObject = go;
                Lap("仕上げ");
                Debug.Log("[StockPasteUSD] ペーストしました（com.unity.formats.usd）: " + m.name + "  " + string.Join(" / ", lap));
                return go;
            }
            catch (Exception e)
            {
                var ie = e is System.Reflection.TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                Debug.LogError("[StockPasteUSD] USD を読み込めません: " + ie);
                return null;
            }
            finally
            {
                try { scene?.GetType().GetMethod("Close")?.Invoke(scene, null); } catch { }
            }
        }

#if SPU_HAS_USD || SPU_HAS_FORMATS
        /// <summary>
        /// 1 頂点に 5 本以上のボーンが効いているメッシュは、強い 4 本に絞る（合計 1 に正規化）。
        /// Unity の USD 読み込みは 5 本以上だとウェイトを丸ごと捨ててしまい（"Vertex 0 has zero weights"）、
        /// メッシュがボーンに付いてこなくなるため。Unity のスキンは既定で 4 本なので見た目は変わらない
        /// </summary>
        internal static int LimitSkinInfluences(pxr.UsdStage stage)
        {
            int fixedCount = 0;
            foreach (pxr.UsdPrim p in stage.Traverse())
            {
                if ((string)p.GetTypeName() != "Mesh") continue;
                var wA = p.GetAttribute(new pxr.TfToken("primvars:skel:jointWeights"));
                var iA = p.GetAttribute(new pxr.TfToken("primvars:skel:jointIndices"));
                if (wA == null || iA == null || !wA.IsValid() || !iA.IsValid()) continue;
                var wP = new pxr.UsdGeomPrimvar(wA); var iP = new pxr.UsdGeomPrimvar(iA);
                int es = wP.GetElementSize();
                if (es <= 4 || iP.GetElementSize() != es) continue;
                pxr.VtFloatArray w = wA.Get(); pxr.VtIntArray ix = iA.Get();
                if (w == null || ix == null || w.size() != ix.size() || w.size() % (uint)es != 0) continue;
                var wf = new float[w.size()]; w.CopyToArray(wf);
                var ii = new int[ix.size()]; ix.CopyToArray(ii);
                int nv = wf.Length / es;
                var ow = new float[nv * 4]; var oi = new int[nv * 4];
                var used = new bool[es];
                for (int v = 0; v < nv; v++)
                {
                    int b = v * es; float sum = 0;
                    for (int k = 0; k < es; k++) used[k] = false;
                    for (int s = 0; s < 4; s++)
                    {
                        int best = -1;
                        for (int k = 0; k < es; k++) if (!used[k] && (best < 0 || wf[b + k] > wf[b + best])) best = k;
                        used[best] = true;
                        ow[v * 4 + s] = Math.Max(0, wf[b + best]); oi[v * 4 + s] = ii[b + best]; sum += ow[v * 4 + s];
                    }
                    if (sum > 1e-8f) for (int s = 0; s < 4; s++) ow[v * 4 + s] /= sum;
                    else { ow[v * 4] = 1; }
                }
                var nw = new pxr.VtFloatArray((uint)ow.Length); nw.CopyFromArray(ow);
                var ni = new pxr.VtIntArray((uint)oi.Length); ni.CopyFromArray(oi);
                wA.Set(nw); iA.Set(ni);
                wP.SetElementSize(4); iP.SetElementSize(4);
                fixedCount++;
            }
            return fixedCount;
        }
#endif

        /// 一部だけ貼るときに残すプリム（null なら全部）
        internal static List<string> _include;

        /// <summary>一部だけ貼る: 選んだプリム（とその親・子）以外のジオメトリを読み込み対象から外す。
        /// マテリアル・スケルトン・アニメーションは、残したものが使うので外さない</summary>
#if SPU_HAS_USD || SPU_HAS_FORMATS
        static void KeepOnly(pxr.UsdStage st, List<string> inc)
        {
            if (st == null || inc == null || inc.Count == 0) return;
            var off = new List<pxr.SdfPath>();
            bool Needed(pxr.UsdPrim p)
            {
                foreach (pxr.UsdPrim q in new pxr.UsdPrimRange(p))
                {
                    var tn = (string)q.GetTypeName();
                    if (tn == "Skeleton" || tn == "SkelAnimation" || tn == "Material") return true;
                }
                return false;
            }
            void Walk(pxr.UsdPrim p)
            {
                foreach (pxr.UsdPrim c in p.GetChildren())
                {
                    var path = c.GetPath().ToString();
                    if (inc.Any(i => path == i || path.StartsWith(i + "/"))) continue;
                    if (inc.Any(i => i.StartsWith(path + "/"))) { Walk(c); continue; }
                    var tn = (string)c.GetTypeName();
                    if (tn == "Material" || tn == "Scope" || tn == "Skeleton" || tn == "SkelAnimation" || tn == "Shader" || tn == "NodeGraph") continue;
                    if (Needed(c)) { Walk(c); continue; }
                    off.Add(c.GetPath());
                }
            }
            Walk(st.GetPseudoRoot());
            foreach (var p in off) st.OverridePrim(p).SetActive(false);
        }

        /// 一部だけ貼る画面用: (パス, 深さ, メッシュ数, 非表示か)
        internal static List<(string path, int depth, int meshes, bool hidden)> ListPrims(string usd, int maxDepth = 6)
        {
            if (!ProjectPathOk()) return new List<(string, int, int, bool)>();
            InitAnyUsd();
            // 全角の名前は半角にした一時コピーで（パスもその名前で返す。ペーストのときも同じコピーを読む）
            var st = pxr.UsdStage.Open(UsdNames.AsciiSource(usd), pxr.UsdStage.InitialLoadSet.LoadAll);
            var res = new List<(string, int, int, bool)>();
            if (st == null) return res;
            var count = new Dictionary<string, int>();
            foreach (pxr.UsdPrim p in st.Traverse())
            {
                if ((string)p.GetTypeName() != "Mesh") continue;
                for (var q = p; q.IsValid() && !q.IsPseudoRoot(); q = q.GetParent())
                { var k = q.GetPath().ToString(); count[k] = count.TryGetValue(k, out var c) ? c + 1 : 1; }
            }
            void Walk(pxr.UsdPrim p, int d)
            {
                foreach (pxr.UsdPrim c in p.GetChildren())
                {
                    var k = c.GetPath().ToString();
                    if (!count.TryGetValue(k, out var n)) continue;
                    var vis = c.GetAttribute(new pxr.TfToken("visibility"));
                    bool hidden = false;
                    try { var v = vis != null && vis.IsValid() ? vis.Get() : null; hidden = v != null && (string)(pxr.TfToken)v == "invisible"; } catch { }
                    res.Add((k, d, n, hidden));
                    if (d < maxDepth) Walk(c, d + 1);
                }
            }
            Walk(st.GetPseudoRoot(), 0);
            return res;
        }
#else
        static void KeepOnly(object st, List<string> inc) { }
        internal static List<(string path, int depth, int meshes, bool hidden)> ListPrims(string usd, int maxDepth = 6) => new List<(string, int, int, bool)>();
#endif

        internal static void InitAnyUsd()
        {
            (FindType("Unity.USD.Core.InitUsd") ?? FindType("Unity.Formats.USD.InitUsd"))?.GetMethod("Initialize", Type.EmptyTypes)?.Invoke(null, null);
            EnsureUsdPluginsAscii();
        }

        static bool _usdPlugChecked;

        /// <summary>プロジェクトのパスに日本語などの全角文字があると、USD パッケージが自分のプラグイン（usdc などの読み書き）を
        /// 登録できず「Cannot determine file format」で何も読めない。プラグインの定義ファイルを半角のフォルダ
        /// （保存先の .usd_plugins）にコピーして登録し直す</summary>
        static void EnsureUsdPluginsAscii()
        {
            if (_usdPlugChecked) return;
            _usdPlugChecked = true;
#if SPU_HAS_USD || SPU_HAS_FORMATS
            try
            {
                // com.unity.formats.usd（2022 以前）だけ。Unity 6 の com.unity.usd.core は自分でプラグインを見つける
                var t = FindType("Unity.Formats.USD.InitUsd");
                var pi = t != null ? UnityEditor.PackageManager.PackageInfo.FindForAssembly(t.Assembly) : null;
                if (pi == null || string.IsNullOrEmpty(pi.resolvedPath)) return;
                string src = null;
                foreach (var d in Directory.GetDirectories(pi.resolvedPath, "usd", SearchOption.AllDirectories))
                    if (File.Exists(Path.Combine(d, "plugInfo.json")) && d.Replace('\\', '/').Contains("/x86_64/")) { src = d; break; }
                if (src == null) return;
                src = Path.GetFullPath(src);
                if (IsAscii(src)) return;
                var dst = Path.Combine(StockRoot(), ".usd_plugins", pi.name + "@" + pi.version);
                if (!IsAscii(dst)) return;
                if (!File.Exists(Path.Combine(dst, "plugInfo.json")))
                {
                    foreach (var f in Directory.GetFiles(src, "*", SearchOption.AllDirectories))
                    {
                        if (f.EndsWith(".meta")) continue;
                        var to = Path.Combine(dst, f.Substring(src.Length).TrimStart('\\', '/'));
                        Directory.CreateDirectory(Path.GetDirectoryName(to));
                        File.Copy(f, to, true);
                    }
                }
                pxr.PlugRegistry.GetInstance().RegisterPlugins(dst.Replace('\\', '/') + "/");
                Debug.Log("[StockPasteUSD] プロジェクトのパスに全角文字があるため、USD のプラグインを半角のフォルダから読み込みました: " + dst);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] USD のプラグインを登録し直せませんでした: " + e.Message); }
#endif
        }

        /// 一部だけ貼る
        internal static GameObject PasteSubset(Meta m, List<string> include)
        {
            _include = include;
            try { return Paste(m); }
            finally { _include = null; }
        }

        internal static string UsdPathOf(Meta m) => Path.Combine(StockRoot(), "stocks", m.id, string.IsNullOrEmpty(m.file) ? "stock.usdc" : m.file);

#if SPU_HAS_USD
        /// Z-up のステージ（Blender / Max）: com.unity.importer.usd は点を Y-up に回すが、ブレンドシェイプの差分は
        /// 左右の反転（Z の符号）しかしない。そのままだと差分の向きがずれる（脚が前に伸びるなど）ので、
        /// 読み込み側の変換 (x, y, z) → (x, y, -z) のあとに (x, z, y)（= 点と同じ変換）になるよう、先に (x, z, -y) にしておく
        static void FixZupBlendShapes(pxr.UsdStage stage)
        {
            // ブレンドシェイプの名前（skel:blendShapes の値）は全角のままでよいので元に戻す（Unity に出る名前になる）
            foreach (pxr.UsdPrim p in stage.Traverse())
            {
                var ba = p.GetAttribute(new pxr.TfToken("skel:blendShapes"));
                if (ba == null || !ba.IsValid() || !ba.HasAuthoredValue()) continue;
                pxr.VtTokenArray names = ba.Get(pxr.UsdTimeCode.Default());
                if (names == null) continue;
                bool ch = false;
                for (int i = 0; i < (int)names.size(); i++)
                {
                    var s = (string)names[i]; var d = UsdNames.Decode(s);
                    if (d != s) { names[i] = new pxr.TfToken(d); ch = true; }
                }
                if (ch) ba.Set(names);
            }
            var val = new pxr.VtValue();
            if (!stage.GetMetadata(pxr.UsdGeomTokens.upAxis, val) || pxr.Vt.VtValueToTfToken(val).ToString() != "Z") return;
            int n = 0;
            foreach (pxr.UsdPrim p in stage.Traverse())
            {
                if ((string)p.GetTypeName() != "BlendShape") continue;
                foreach (var an in new[] { "offsets", "normalOffsets" })
                {
                    var a = p.GetAttribute(new pxr.TfToken(an));
                    if (a == null || !a.IsValid() || !a.HasAuthoredValue()) continue;
                    pxr.VtVec3fArray arr = a.Get(pxr.UsdTimeCode.Default());
                    if (arr == null) continue;
                    for (int i = 0; i < (int)arr.size(); i++) { var v = arr[i]; arr[i] = new pxr.GfVec3f(v[0], v[2], -v[1]); }
                    a.Set(arr);
                }
                n++;
            }
            if (n > 0) Debug.Log("[StockPasteUSD] Z-up のブレンドシェイプの向きを直しました: " + n + " 個");
        }
#endif

        static void Flatten(string srcPath, string dstPath)
        {
#if !SPU_HAS_USD
            throw new Exception("USD パッケージの追加が終わるまで待ってください（Unity 2023.1 以降: com.unity.importer.usd / それより前: com.unity.formats.usd）");
#else
            InitAnyUsd();
            var stage = pxr.UsdStage.Open(srcPath, pxr.UsdStage.InitialLoadSet.LoadAll);
            if (stage == null) throw new Exception("開けません: " + srcPath);
            KeepOnly(stage, _include);
            var flat = pxr.UsdStage.Open(stage.Flatten());
            // 非表示で外したもの（active = false）は書き出さない
            var inactive = new List<pxr.SdfPath>();
            foreach (pxr.UsdPrim p in flat.TraverseAll())
                if (!p.IsActive() && (p.GetParent() == null || p.GetParent().IsActive())) inactive.Add(p.GetPath());
            foreach (var r in inactive) flat.RemovePrim(r);
            LimitSkinInfluences(flat);
            FixZupBlendShapes(flat);
            var remove = new List<pxr.SdfPath>();
            foreach (pxr.UsdPrim p in flat.Traverse())
            {
                if ((string)p.GetTypeName() == "Shader") { remove.Add(p.GetPath()); continue; }
                p.ClearAssetInfo();
                foreach (pxr.UsdAttribute a in p.GetAttributes())
                {
                    string t = a.GetTypeName().GetAsToken();
                    if (t == "asset" || t == "asset[]") p.RemoveProperty(a.GetName());
                }
            }
            foreach (var r in remove) flat.RemovePrim(r);
            Directory.CreateDirectory(Path.GetDirectoryName(dstPath));
            if (IsAscii(dstPath)) flat.GetRootLayer().Export(dstPath);
            else
            {
                // USD は全角文字を含むパスに書けないので、半角の作業フォルダに書いてからコピーする
                var tmp = Path.Combine(StockRoot(), ".tmp", "unity_" + Guid.NewGuid().ToString("N").Substring(0, 8) + Path.GetExtension(dstPath));
                Directory.CreateDirectory(Path.GetDirectoryName(tmp));
                flat.GetRootLayer().Export(tmp);
                File.Copy(tmp, dstPath, true);
                File.Delete(tmp);
            }
#endif
        }

        /// USD Importer の .meta（isUsdRoot: 1）を、読み込む前に用意する。
        /// 雛形はこのプロジェクトで小さな USD を 1 回読み込ませて作る（パッケージのスクリプト GUID をそのまま使うため）
        static void PrepareUsdRootMeta(string assetPath)
        {
            try
            {
                var meta = assetPath + ".meta";
                if (File.Exists(meta)) return;
                var tpl = TemplatePath();
                if (!File.Exists(tpl))
                {
                    var probe = AssetRoot + "/_spu_probe.usda";
                    File.WriteAllText(probe, "#usda 1.0\n");
                    AssetDatabase.ImportAsset(probe, ImportAssetOptions.ForceSynchronousImport);
                    var text = File.Exists(probe + ".meta") ? File.ReadAllText(probe + ".meta") : null;
                    AssetDatabase.DeleteAsset(probe);
                    if (text == null || !text.Contains("isUsdRoot:")) return;
                    Directory.CreateDirectory(Path.GetDirectoryName(tpl));
                    File.WriteAllText(tpl, text);
                }
                var t = File.ReadAllText(tpl);
                t = System.Text.RegularExpressions.Regex.Replace(t, @"(?m)^guid: \w+", "guid: " + GUID.Generate().ToString());
                t = System.Text.RegularExpressions.Regex.Replace(t, @"isUsdRoot: \d", "isUsdRoot: 1");
                File.WriteAllText(meta, t);
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] .meta を用意できません: " + e.Message); }
        }

        static string TemplatePath() => Path.Combine(Path.GetDirectoryName(Application.dataPath), "Library", "StockPasteUSD", "usd_importer_meta.txt");

        static string _animSrc, _animName;
        static void ApplyAnimation(GameObject go, string dir)
        {
            if (_animSrc == null || go == null) return;
            try { AnimBuilder.Apply(go, _animSrc, dir, _animName); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] アニメーションを読み込めませんでした: " + e); }
        }

        static GameObject Place(string assetPath, string name)
        {
            var prefab = AssetDatabase.LoadMainAssetAtPath(assetPath) as GameObject;
            if (prefab == null)
                prefab = AssetDatabase.LoadAllAssetsAtPath(assetPath).OfType<GameObject>().FirstOrDefault(g => g.transform.parent == null);
            if (prefab == null) return null;
            var go = PrefabUtility.InstantiatePrefab(prefab) as GameObject;
            if (go == null) go = UnityEngine.Object.Instantiate(prefab);
            UsdNames.DecodeNames(go);              // 半角にして読んだ全角の名前を元に戻す
            go.name = name;
            try { MaterialBuilder.Apply(go, Path.GetDirectoryName(assetPath).Replace('\\', '/')); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] マテリアルを組み直せませんでした: " + e); }
            // FBX と同じ向きにする（Maya の正面 +Z → Unity の正面 +Z。旧パッケージ側と同じ）
            if (PrefabUtility.IsPartOfPrefabInstance(go)) PrefabUtility.UnpackPrefabInstance(go, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
            try { int nm = UsdNames.DecodeMeshNames(go, Path.GetDirectoryName(assetPath).Replace('\\', '/')); if (nm > 0) Debug.Log("[StockPasteUSD] 全角のメッシュ名・ブレンドシェイプ名を戻しました: " + nm + " メッシュ"); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] メッシュ名を戻せませんでした: " + e.Message); }
            try
            {
                var dup = ShareIdenticalMeshes(go);      // 読み込んだアセットの中のメッシュなので消さない（参照だけ 1 つにする）
                if (dup.Count > 0) Debug.Log("[StockPasteUSD] 同じ形のメッシュを共有にしました: " + dup.Count + " 個");
            }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] 同じ形のメッシュを共有にできませんでした: " + e.Message); }
            FaceLikeFbx(go);
            if (MaterialBuilder.Humanoid)
            {
                try { HumanoidBuilder.Apply(go, Path.GetDirectoryName(assetPath).Replace('\\', '/')); }
                catch (Exception e) { Debug.LogWarning("[StockPasteUSD] Humanoid を作れませんでした: " + e.Message); }
            }
            ApplyAnimation(go, Path.GetDirectoryName(assetPath).Replace('\\', '/'));
            try { LightBuilder.Apply(go, Path.GetDirectoryName(assetPath).Replace('\\', '/')); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] ライトを作れませんでした: " + e); }
            Undo.RegisterCreatedObjectUndo(go, "Stock Paste USD");
            Selection.activeGameObject = go;
            Debug.Log("[StockPasteUSD] ペーストしました: " + name);
            return go;
        }

        [MenuItem("Stock USD/最新のストックをペースト")]
        static void PasteLatest()
        {
            var l = List();
            if (l.Count == 0) Debug.LogWarning("[StockPasteUSD] ストックがありません"); else Paste(l[0]);
        }
    }

    /// <summary>lilToon をプロジェクトに追加する（OpenUPM のレジストリ経由。Git が無い PC でも入る）</summary>
    public static class LilToonInstaller
    {
        const string Pkg = "jp.lilxyzw.liltoon";
        const string GitUrl = "https://github.com/lilxyzw/lilToon.git?path=Assets/lilToon#master";
        static UnityEditor.PackageManager.Requests.AddRequest _req;
        static bool _triedGit;

        [MenuItem("Stock USD/lilToon をこのプロジェクトに追加")]
        public static void Install()
        {
            if (MaterialBuilder.LilShader() != null) { EditorUtility.DisplayDialog("Stock Paste USD", "lilToon はすでに入っています。", "OK"); return; }
            if (!EditorUtility.DisplayDialog("Stock Paste USD",
                "lilToon（MIT ライセンスのトゥーンシェーダー）をこのプロジェクトに追加します。\n" +
                "Packages/manifest.json に OpenUPM のレジストリ（jp.lilxyzw.liltoon だけ）を登録し、Package Manager で読み込みます。\n\n" +
                "追加したあとにペーストしたキャラクターは lilToon で組まれます。", "追加する", "やめる")) return;
            try { AddRegistry(); }
            catch (Exception e) { Debug.LogWarning("[StockPasteUSD] manifest.json を書き換えられません（Git の URL で追加します）: " + e.Message); _triedGit = true; }
            _req = UnityEditor.PackageManager.Client.Add(_triedGit ? GitUrl : Pkg);
            EditorApplication.update += Poll;
        }

        static void Poll()
        {
            if (_req == null || !_req.IsCompleted) return;
            EditorApplication.update -= Poll;
            if (_req.Status == UnityEditor.PackageManager.StatusCode.Success)
            {
                Debug.Log("[StockPasteUSD] lilToon を追加しました: " + _req.Result.version + "。次のペーストから lilToon で組みます（貼ったものはもう一度ペーストすると切り替わります）。");
                return;
            }
            var err = _req.Error != null ? _req.Error.message : "?";
            if (!_triedGit)
            {
                _triedGit = true;
                Debug.LogWarning("[StockPasteUSD] OpenUPM から追加できませんでした（" + err + "）。Git の URL で試します。");
                _req = UnityEditor.PackageManager.Client.Add(GitUrl);
                EditorApplication.update += Poll;
                return;
            }
            EditorUtility.DisplayDialog("Stock Paste USD", "lilToon を追加できませんでした。\n" + err +
                "\n\nhttps://lilxyzw.github.io/lilToon/ から unitypackage を入れても使えます。", "OK");
        }

        // Packages/manifest.json に OpenUPM のレジストリを足す（他の設定はそのまま残す）
        static void AddRegistry()
        {
            var path = Path.Combine(Path.GetDirectoryName(Application.dataPath), "Packages", "manifest.json");
            var t = File.ReadAllText(path);
            if (t.Contains("\"" + Pkg + "\"")) return;
            var reg = "{ \"name\": \"package.openupm.com\", \"url\": \"https://package.openupm.com\", \"scopes\": [ \"" + Pkg + "\" ] }";
            int u = t.IndexOf("https://package.openupm.com", StringComparison.Ordinal);
            if (u >= 0)
            {
                int sc = t.IndexOf("\"scopes\"", u, StringComparison.Ordinal);
                int br = sc >= 0 ? t.IndexOf('[', sc) : -1;
                if (br < 0) throw new Exception("OpenUPM の scopes が読めません");
                t = t.Insert(br + 1, " \"" + Pkg + "\",");
            }
            else
            {
                int k = t.IndexOf("\"scopedRegistries\"", StringComparison.Ordinal);
                if (k >= 0)
                {
                    int br = t.IndexOf('[', k);
                    var rest = t.Substring(br + 1).TrimStart();
                    t = t.Insert(br + 1, " " + reg + (rest.StartsWith("]") ? "" : ","));
                }
                else
                {
                    int br = t.IndexOf('{');
                    t = t.Insert(br + 1, "\n  \"scopedRegistries\": [ " + reg + " ],");
                }
            }
            File.Copy(path, path + ".bak_stockpaste", true);
            File.WriteAllText(path, t);
        }
    }

    /// <summary>一部だけ貼る: ストックの階層をチェックボックス付きで出し、選んだものだけペーストする</summary>
    class PartialPasteWindow : EditorWindow
    {
        Meta _m;
        List<(string path, int depth, int meshes, bool hidden)> _rows;
        HashSet<string> _on = new HashSet<string>();
        string _filter = "";
        Vector2 _scroll;

        internal static void Open(Meta m)
        {
            var w = CreateInstance<PartialPasteWindow>();
            w._m = m;
            w.titleContent = new GUIContent("一部だけ貼る - " + m.name);
            try { w._rows = Core.ListPrims(Core.UsdPathOf(m)); }
            catch (Exception e) { w._rows = new List<(string, int, int, bool)>(); Debug.LogWarning("[StockPasteUSD] 階層を読めません: " + e.Message); }
            w.minSize = new Vector2(420, 480);
            w.ShowUtility();
        }

        void OnGUI()
        {
            if (_m == null) { Close(); return; }
            EditorGUILayout.LabelField("貼り付けるものにチェック（親を選ぶと中身もすべて入ります）", EditorStyles.wordWrappedLabel);
            _filter = EditorGUILayout.TextField("絞り込み", _filter);
            _scroll = EditorGUILayout.BeginScrollView(_scroll);
            foreach (var r in _rows)
            {
                var leaf = UsdNames.Decode(r.path.Substring(r.path.LastIndexOf('/') + 1));
                if (_filter.Length > 0 && leaf.IndexOf(_filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                bool parentOn = _on.Any(p => r.path.StartsWith(p + "/"));
                EditorGUILayout.BeginHorizontal();
                GUILayout.Space(16 * r.depth);
                EditorGUI.BeginDisabledGroup(parentOn);
                bool v = EditorGUILayout.ToggleLeft(leaf + (r.hidden ? "（非表示）" : "") + "  (" + r.meshes + ")", parentOn || _on.Contains(r.path));
                EditorGUI.EndDisabledGroup();
                if (!parentOn) { if (v) _on.Add(r.path); else _on.Remove(r.path); }
                EditorGUILayout.EndHorizontal();
            }
            EditorGUILayout.EndScrollView();
            EditorGUILayout.BeginHorizontal();
            if (GUILayout.Button("すべて解除")) _on.Clear();
            GUILayout.FlexibleSpace();
            EditorGUI.BeginDisabledGroup(_on.Count == 0);
            if (GUILayout.Button("ペースト", GUILayout.Width(100)))
            {
                var inc = _on.Where(p => !_on.Any(q => p.StartsWith(q + "/"))).ToList();
                Close();
                Core.PasteSubset(_m, inc);
            }
            EditorGUI.EndDisabledGroup();
            EditorGUILayout.EndHorizontal();
        }
    }

    public class StockWindow : EditorWindow
    {
        List<Meta> _stocks = new List<Meta>();
        readonly Dictionary<string, Texture2D> _thumbs = new Dictionary<string, Texture2D>();
        Vector2 _scroll;
        double _last;

        [MenuItem("Stock USD/Stock Paste USD ウィンドウ...")]
        static void Open() => GetWindow<StockWindow>("Stock Paste USD");

        void OnEnable() { Reload(); }
        void Reload() { _stocks = Core.List(); _last = EditorApplication.timeSinceStartup; }
        void OnInspectorUpdate() { if (EditorApplication.timeSinceStartup - _last > 2.0) { Reload(); Repaint(); } }

        Texture2D Thumb(Meta m)
        {
            if (_thumbs.TryGetValue(m.id, out var t)) return t;
            var p = Path.Combine(Core.StockRoot(), "stocks", m.id, "thumb.png");
            if (File.Exists(p)) { t = new Texture2D(2, 2); t.LoadImage(File.ReadAllBytes(p)); }
            _thumbs[m.id] = t;
            return t;
        }

        void OnGUI()
        {
            EditorGUILayout.LabelField("保存先: " + Core.StockRoot(), EditorStyles.miniLabel);
            EditorGUI.BeginChangeCheck();
            var mode = (MaterialBuilder.Mode)EditorGUILayout.Popup("マテリアル", (int)MaterialBuilder.MaterialMode,
                new[] { "自動（キャラはトゥーン／背景・小物は標準 Lit）", "lilToon", "標準 Lit（URP / HDRP / Standard）", "テンプレートを複製", "内蔵トゥーン" });
            var tmpl = (Material)EditorGUILayout.ObjectField("テンプレート", MaterialBuilder.Template, typeof(Material), false);
            var hum = EditorGUILayout.Toggle(new GUIContent("Humanoid", "人型のキャラクターなら Humanoid の Avatar を作って Animator に付ける"), MaterialBuilder.Humanoid);
            var inh = EditorGUILayout.Toggle(new GUIContent("非表示も読み込む", "オフなら非表示のオブジェクトは読み込まない（大きな背景で速い）"), MaterialBuilder.IncludeHidden);
            var nat = EditorGUILayout.Toggle(new GUIContent("元のマテリアルで戻す", "Unity で作ったストックを貼るときは、元のマテリアル（同じプロジェクトなら元のアセット、別のプロジェクトなら同じシェーダーと全設定）を使う"), MaterialBuilder.NativeEnabled);
            if (EditorGUI.EndChangeCheck()) { MaterialBuilder.MaterialMode = mode; MaterialBuilder.Template = tmpl; MaterialBuilder.Humanoid = hum; MaterialBuilder.IncludeHidden = inh; MaterialBuilder.NativeEnabled = nat; }
            if (MaterialBuilder.LilShader() == null && mode != MaterialBuilder.Mode.Lit)
            {
                EditorGUILayout.HelpBox(MaterialBuilder.ToonShader() != null
                    ? "lilToon が入っていないので、キャラクターは内蔵のトゥーンで組みます。lilToon を入れると、より元のルックに近くなります。"
                    : "lilToon が入っていません（HDRP では内蔵トゥーンが使えないため標準 Lit で組みます）。", MessageType.Info);
                if (GUILayout.Button("lilToon をこのプロジェクトに追加（Package Manager / OpenUPM）")) LilToonInstaller.Install();
            }
            _scroll = EditorGUILayout.BeginScrollView(_scroll);
            foreach (var m in _stocks)
            {
                EditorGUILayout.BeginHorizontal(EditorStyles.helpBox);
                GUILayout.Label(Thumb(m), GUILayout.Width(64), GUILayout.Height(64));
                EditorGUILayout.BeginVertical();
                bool isAnim = m.kind == "animation";
                bool isMat = MaterialStock.IsMaterialStock(m);
                GUILayout.Label(new GUIContent(m.name + (isAnim ? "（動き）" : isMat ? "（マテリアル）" : ""),
                    isMat ? "マテリアルのストック（メッシュ無し）: ヒエラルキーでオブジェクトを選んで「選択に割り当て」を押すと、" +
                            "このプロジェクトの標準マテリアル（URP / HDRP Lit・Standard。lilToon などは上の設定どおり）を作って割り当てます" : null),
                    EditorStyles.boldLabel);
                var when = new DateTime(1970, 1, 1).AddSeconds(m.created).ToLocalTime().ToString("MM/dd HH:mm");
                GUILayout.Label((isMat ? "マテリアル " + (m.n_materials > 0 ? m.n_materials + " 個  ·  " : "") : "") +
                                (m.source != null ? m.source.label : "?") + "   " + when, EditorStyles.miniLabel);
                EditorGUILayout.BeginHorizontal();
                if (isMat)
                {
                    if (GUILayout.Button(new GUIContent("選択に割り当て", "選んだ GameObject（子の Renderer を含む）のマテリアルスロットに、名前・メッシュ名で対応付けて割り当てます。UDIM はタイルごとにサブメッシュを分けます（Undo できます）"), GUILayout.Width(110)))
                        MaterialStock.AssignToSelection(m);
                    if (GUILayout.Button(new GUIContent("作るだけ", "割り当てずに、マテリアルのアセットだけを作ります"), GUILayout.Width(80)))
                        MaterialStock.CreateOnly(m);
                }
                else
                {
                    if (GUILayout.Button(isAnim ? new GUIContent("選択中のキャラに付ける", "ボーン・ブレンドシェイプの名前で対応付けて、動き（AnimationClip）を作ります") : new GUIContent("ペースト"), GUILayout.Width(isAnim ? 150 : 90))) Core.Paste(m);
                    if (!isAnim && GUILayout.Button(new GUIContent("一部だけ…", "ストックの中から選んだものだけを貼ります"), GUILayout.Width(80))) PartialPasteWindow.Open(m);
                }
                EditorGUILayout.EndHorizontal();
                EditorGUILayout.EndVertical();
                EditorGUILayout.EndHorizontal();
            }
            EditorGUILayout.EndScrollView();
        }
    }
}
#endif
