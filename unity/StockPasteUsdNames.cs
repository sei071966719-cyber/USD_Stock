// Stock Paste USD: 全角（日本語など）のプリム名への対応
// Unity の USD（2022 以前: com.unity.formats.usd / Unity 6: com.unity.usd.core）は USD 24.03 より前の規則で、
// プリム名・プロパティ名に半角英数字と _ 以外を使えない。Blender / Maya などの新しい USD はそれを書くので、
// そのままでは「Invalid prim name」で中身が消える（Unity 6 はファイルごと開けない）。
// そこで .usdc（クレート形式）のトークン表だけを書き換えた一時コピーを作り、名前を半角に置き換えて読ませる
// （「立方体_009」→「__U7ACB__U65B9__U4F53_009」）。読み込んだあとの GameObject などの名前は元に戻す。
#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;

namespace StockPasteUsd
{
    internal static class UsdNames
    {
        const string Mark = "__U";
        static readonly Regex Rx = new Regex("__U([0-9A-F]{4})");

        internal static bool NeedsEncode(string s) => s != null && s.Any(c => c > 127);

        /// 半角以外の文字を「__U + 16 進 4 桁」にする（UTF-16 の 1 文字ずつ。元に戻せる）
        internal static string Encode(string s)
        {
            if (!NeedsEncode(s)) return s;
            var sb = new StringBuilder(s.Length * 3);
            foreach (var c in s)
                if (c > 127) sb.Append(Mark).Append(((int)c).ToString("X4")); else sb.Append(c);
            return sb.ToString();
        }

        internal static string Decode(string s) =>
            s == null || s.IndexOf(Mark, StringComparison.Ordinal) < 0 ? s : Rx.Replace(s, m => ((char)Convert.ToInt32(m.Groups[1].Value, 16)).ToString());

        /// 読み込んだ階層の名前（Transform）を元に戻す
        internal static int DecodeNames(GameObject go)
        {
            int n = 0;
            if (go == null) return 0;
            foreach (var t in go.GetComponentsInChildren<Transform>(true))
            {
                var d = Decode(t.name);
                if (d != t.name) { t.name = d; n++; }
            }
            return n;
        }

        /// <summary>Unity 6 の読み込み（stock.usdc のサブアセット）は書き換えられないので、メッシュ名・ブレンドシェイプ名が
        /// 半角に置き換えたままのメッシュは、名前を戻したコピーを dir/NamedMeshes.asset に保存して差し替える。
        /// 同じストックをもう一度ペーストしたときは中身だけ更新する（参照が切れない）。差し替えた数を返す</summary>
        internal static int DecodeMeshNames(GameObject go, string dir)
        {
            if (go == null) return 0;
            bool Enc(Mesh m)
            {
                if (m == null) return false;
                if (m.name.IndexOf(Mark, StringComparison.Ordinal) >= 0) return true;
                for (int i = 0; i < m.blendShapeCount; i++) if (m.GetBlendShapeName(i).IndexOf(Mark, StringComparison.Ordinal) >= 0) return true;
                return false;
            }
            var path = dir + "/NamedMeshes.asset";
            var existing = UnityEditor.AssetDatabase.LoadAllAssetsAtPath(path).OfType<Mesh>()
                .Where(m => !UnityEditor.AssetDatabase.IsMainAsset(m)).GroupBy(m => m.name).ToDictionary(g => g.Key, g => g.First());
            bool hasFile = UnityEditor.AssetDatabase.LoadMainAssetAtPath(path) != null;
            var done = new Dictionary<Mesh, Mesh>(); int n = 0;
            var used = new HashSet<string>();
            void Fix(Mesh src, Action<Mesh> set)
            {
                if (!Enc(src)) return;
                if (!done.TryGetValue(src, out var dst))
                {
                    var copy = UnityEngine.Object.Instantiate(src);
                    var nm = Decode(src.name); var bn = nm; for (int k = 2; !used.Add(nm); k++) nm = bn + "_" + k;
                    copy.name = nm;
                    if (copy.blendShapeCount > 0)
                    {
                        // ブレンドシェイプは名前を変えられないので、全フレームを取り出して付け直す
                        var shapes = new List<(string, List<(float, Vector3[], Vector3[], Vector3[])>)>();
                        int vc = copy.vertexCount;
                        for (int i = 0; i < copy.blendShapeCount; i++)
                        {
                            var fr = new List<(float, Vector3[], Vector3[], Vector3[])>();
                            for (int f = 0; f < copy.GetBlendShapeFrameCount(i); f++)
                            {
                                var dv = new Vector3[vc]; var dn = new Vector3[vc]; var dt = new Vector3[vc];
                                copy.GetBlendShapeFrameVertices(i, f, dv, dn, dt);
                                fr.Add((copy.GetBlendShapeFrameWeight(i, f), dv, dn, dt));
                            }
                            shapes.Add((Decode(copy.GetBlendShapeName(i)), fr));
                        }
                        copy.ClearBlendShapes();
                        var names = new HashSet<string>();
                        foreach (var (sn, fr) in shapes)
                        {
                            var s = sn; for (int k = 2; !names.Add(s); k++) s = sn + "_" + k;
                            foreach (var (w, dv, dn, dt) in fr) copy.AddBlendShapeFrame(s, w, dv, dn, dt);
                        }
                    }
                    if (existing.TryGetValue(nm, out var old)) { UnityEditor.EditorUtility.CopySerialized(copy, old); old.name = nm; UnityEngine.Object.DestroyImmediate(copy); dst = old; }
                    else
                    {
                        // 1 つ目のメッシュをメインアセットにするとファイル名に改名されるので、空の入れ物をメインにする
                        if (!hasFile) { UnityEditor.AssetDatabase.CreateAsset(new Mesh { name = "NamedMeshes" }, path); hasFile = true; }
                        UnityEditor.AssetDatabase.AddObjectToAsset(copy, path);
                        dst = copy;
                    }
                    done[src] = dst; n++;
                }
                set(dst);
            }
            foreach (var r in go.GetComponentsInChildren<SkinnedMeshRenderer>(true)) { var rr = r; Fix(rr.sharedMesh, m => rr.sharedMesh = m); }
            foreach (var f in go.GetComponentsInChildren<MeshFilter>(true)) { var ff = f; Fix(ff.sharedMesh, m => ff.sharedMesh = m); }
            if (n > 0) UnityEditor.AssetDatabase.SaveAssets();
            return n;
        }

        // ---------------- 一時コピー ----------------
        /// <summary>全角の名前を含む .usdc なら、名前を半角にした一時コピー（ストックと同じ深さの隠しフォルダ）を作ってそのパスを返す。
        /// 不要なら元のパス。テクスチャなどの相対パス（../../texcache/...）は同じ深さなのでそのまま通る</summary>
        internal static string AsciiSource(string usdPath)
        {
            try
            {
                if (!File.Exists(usdPath) || !IsCrate(usdPath)) return usdPath;
                var stockDir = Path.GetDirectoryName(Path.GetFullPath(usdPath));
                var bytes = RewriteCrate(File.ReadAllBytes(usdPath), out int changed);
                if (bytes == null || changed == 0) return usdPath;
                // 毎回新しい名前のフォルダを作る（既にあるフォルダは使わない・消さない。
                // 2026-12-19 自動レビュー No.2: 同じ名前の既存フォルダの中身まで消えることを再現）
                var tmpDir = TempDirOf(stockDir);
                if (Directory.Exists(tmpDir)) throw new IOException("一時フォルダの名前が重なりました: " + tmpDir);
                Directory.CreateDirectory(tmpDir);
                var dst = Path.Combine(tmpDir, Path.GetFileName(usdPath));
                File.WriteAllBytes(dst, bytes);
                _temps.Add(Path.GetFullPath(dst));
                Debug.Log("[StockPasteUSD] 全角の名前（" + changed + " 個）を Unity の USD で読める名前にして読み込みます（貼ったあとの名前は元に戻します）");
                return dst;
            }
            catch (Exception e)
            {
                Debug.LogWarning("[StockPasteUSD] 全角の名前を置き換えられませんでした（そのまま読みます）: " + e.Message);
                return usdPath;
            }
        }

        // AsciiSource が作った（返した）一時コピーだけを覚える。パスの文字列だけで一時コピーと決めると、
        // 保存先のどこかに「.spu_ascii_」を含むフォルダがあるとき、元のストックを消してしまう（外部レビュー 2026-12-17 No.2 で再現）
        static readonly HashSet<string> _temps = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        internal static bool IsTemp(string path)
        {
            if (path == null) return false;
            string full;
            try { full = Path.GetFullPath(path); } catch { return false; }
            return _temps.Contains(full) && Path.GetFileName(Path.GetDirectoryName(full) ?? "").StartsWith(".spu_ascii_", StringComparison.Ordinal);
        }

        static string TempDirOf(string stockDir) =>
            Path.Combine(Path.GetDirectoryName(stockDir), ".spu_ascii_" + Path.GetFileName(stockDir) + "_" + Guid.NewGuid().ToString("N").Substring(0, 8));

        /// 一時コピーを消す（AsciiSource が作ったものだけ。そのすぐ上の .spu_ascii_ フォルダだけを消す）
        internal static void Cleanup(string asciiPath)
        {
            if (!IsTemp(asciiPath)) return;
            var full = Path.GetFullPath(asciiPath);
            _temps.Remove(full);
            try { var d = Path.GetDirectoryName(full); if (Directory.Exists(d)) Directory.Delete(d, true); } catch { }
        }

        static bool IsCrate(string path)
        {
            using (var f = File.OpenRead(path))
            {
                var b = new byte[8];
                return f.Read(b, 0, 8) == 8 && Encoding.ASCII.GetString(b) == "PXR-USDC";
            }
        }

        // ---------------- .usdc（クレート形式）のトークン表の書き換え ----------------
        // 形式: 先頭 88 バイト（"PXR-USDC"・版 8 バイト・目次の位置 int64・予備）、目次 = 節の数 uint64 + 節（名前 16 バイト・位置 int64・大きさ int64）。
        // TOKENS 節: 個数 uint64、（版 0.4.0 以降）展開後の大きさ uint64・圧縮後の大きさ uint64・TfFastCompression（LZ4）の中身 → 0 終端の文字列の並び。
        // STRINGS 節: 個数 uint64 + トークン番号 uint32 の並び（文字列の値もトークンとして持つ）。
        // 名前に使われるトークンを置き換え、文字列の値として使われているものは元の文字のトークンを足してそちらを指すようにする。
        // 新しい TOKENS / STRINGS 節と目次はファイルの末尾に足し、先頭の目次の位置だけを書き換える（他の節はそのまま）。
        internal static byte[] RewriteCrate(byte[] data, out int changed)
        {
            changed = 0;
            if (data.Length < 88 || Encoding.ASCII.GetString(data, 0, 8) != "PXR-USDC") return null;
            int vMaj = data[8], vMin = data[9];
            long toc = BitConverter.ToInt64(data, 16);
            if (toc <= 0 || toc + 8 > data.Length) return null;
            long nsec = BitConverter.ToInt64(data, (int)toc);
            if (nsec <= 0 || nsec > 64 || toc + 8 + nsec * 32 > data.Length) return null;
            var secs = new List<(string name, long start, long size)>();
            for (int i = 0; i < nsec; i++)
            {
                int o = (int)(toc + 8 + i * 32);
                secs.Add((Encoding.ASCII.GetString(data, o, 16).TrimEnd('\0'), BitConverter.ToInt64(data, o + 16), BitConverter.ToInt64(data, o + 24)));
            }
            var tokSec = secs.FirstOrDefault(s => s.name == "TOKENS");
            var strSec = secs.FirstOrDefault(s => s.name == "STRINGS");
            if (tokSec.name == null) return null;

            // トークンを読む
            bool compressed = vMaj > 0 || vMin >= 4;
            int p = (int)tokSec.start;
            long ntok = BitConverter.ToInt64(data, p); p += 8;
            byte[] raw;
            if (compressed)
            {
                long usz = BitConverter.ToInt64(data, p), csz = BitConverter.ToInt64(data, p + 8); p += 16;
                raw = FastDecompress(data, p, (int)csz, (int)usz);
            }
            else
            {
                long nb = BitConverter.ToInt64(data, p); p += 8;
                raw = new byte[nb]; Buffer.BlockCopy(data, p, raw, 0, (int)nb);
            }
            var toks = new List<string>((int)ntok);
            int s0 = 0;
            for (int i = 0; i < raw.Length && toks.Count < ntok; i++)
                if (raw[i] == 0) { toks.Add(Encoding.UTF8.GetString(raw, s0, i - s0)); s0 = i + 1; }
            if (toks.Count != ntok) throw new Exception("トークンの数が合いません (" + toks.Count + "/" + ntok + ")");

            // 文字列の値として使われているトークン
            uint[] strIdx = new uint[0];
            if (strSec.name != null)
            {
                long ns = BitConverter.ToInt64(data, (int)strSec.start);
                strIdx = new uint[ns];
                for (int i = 0; i < ns; i++) strIdx[i] = BitConverter.ToUInt32(data, (int)strSec.start + 8 + 4 * i);
            }
            var asString = new HashSet<uint>(strIdx);

            int orig = toks.Count;
            var keepCopy = new Dictionary<uint, uint>();
            for (int i = 0; i < orig; i++)
            {
                if (!NeedsEncode(toks[i])) continue;
                if (asString.Contains((uint)i)) { keepCopy[(uint)i] = (uint)toks.Count; toks.Add(toks[i]); }
                toks[i] = Encode(toks[i]);
                changed++;
            }
            if (changed == 0) return data;

            var outp = new MemoryStream();
            outp.Write(data, 0, data.Length);
            void Pad() { while (outp.Length % 8 != 0) outp.WriteByte(0); }
            void I64(long v) { var b = BitConverter.GetBytes(v); outp.Write(b, 0, 8); }

            // 新しい TOKENS
            var ms = new MemoryStream();
            foreach (var t in toks) { var b = Encoding.UTF8.GetBytes(t); ms.Write(b, 0, b.Length); ms.WriteByte(0); }
            var raw2 = ms.ToArray();
            Pad();
            long newTokStart = outp.Length;
            I64(toks.Count);
            if (compressed)
            {
                var comp = FastCompress(raw2);
                I64(raw2.Length); I64(comp.Length); outp.Write(comp, 0, comp.Length);
            }
            else { I64(raw2.Length); outp.Write(raw2, 0, raw2.Length); }
            long newTokSize = outp.Length - newTokStart;

            // 新しい STRINGS（元の文字のトークンを指す）
            long newStrStart = -1, newStrSize = 0;
            if (strSec.name != null && keepCopy.Count > 0)
            {
                Pad();
                newStrStart = outp.Length;
                I64(strIdx.Length);
                foreach (var ix in strIdx) { var b = BitConverter.GetBytes(keepCopy.TryGetValue(ix, out var c) ? c : ix); outp.Write(b, 0, 4); }
                newStrSize = outp.Length - newStrStart;
            }

            // 新しい目次
            Pad();
            long newToc = outp.Length;
            I64(secs.Count);
            foreach (var s in secs)
            {
                var nb = new byte[16]; var n = Encoding.ASCII.GetBytes(s.name); Buffer.BlockCopy(n, 0, nb, 0, Math.Min(15, n.Length));
                outp.Write(nb, 0, 16);
                if (s.name == "TOKENS") { I64(newTokStart); I64(newTokSize); }
                else if (s.name == "STRINGS" && newStrStart >= 0) { I64(newStrStart); I64(newStrSize); }
                else { I64(s.start); I64(s.size); }
            }
            var res = outp.ToArray();
            Buffer.BlockCopy(BitConverter.GetBytes(newToc), 0, res, 16, 8);
            return res;
        }

        // TfFastCompression: 先頭 1 バイト = チャンク数（0 なら LZ4 ブロック 1 つ）。それ以外は（int32 大きさ + LZ4 ブロック）の繰り返し
        static byte[] FastDecompress(byte[] src, int off, int len, int outLen)
        {
            var dst = new byte[outLen];
            int nChunks = src[off];
            int op = 0;
            if (nChunks == 0) Lz4Decode(src, off + 1, len - 1, dst, ref op);
            else
            {
                int p = off + 1;
                for (int c = 0; c < nChunks; c++)
                {
                    int cs = BitConverter.ToInt32(src, p); p += 4;
                    Lz4Decode(src, p, cs, dst, ref op); p += cs;
                }
            }
            if (op != outLen) throw new Exception("トークンを展開できません (" + op + "/" + outLen + ")");
            return dst;
        }

        static void Lz4Decode(byte[] src, int off, int len, byte[] dst, ref int op)
        {
            int ip = off, end = off + len;
            while (ip < end)
            {
                int token = src[ip++];
                int lit = token >> 4;
                if (lit == 15) { int b; do { b = src[ip++]; lit += b; } while (b == 255); }
                Buffer.BlockCopy(src, ip, dst, op, lit); ip += lit; op += lit;
                if (ip >= end) break;
                int offset = src[ip] | (src[ip + 1] << 8); ip += 2;
                int ml = token & 15;
                if (ml == 15) { int b; do { b = src[ip++]; ml += b; } while (b == 255); }
                ml += 4;
                int mp = op - offset;
                if (offset <= 0 || mp < 0) throw new Exception("LZ4 のデータが壊れています");
                for (int k = 0; k < ml; k++) dst[op++] = dst[mp++];
            }
        }

        // 圧縮はしない（リテラルだけの LZ4 ブロック。LZ4 として正しく、どの版の USD でも読める）
        static byte[] FastCompress(byte[] raw)
        {
            var ms = new MemoryStream();
            ms.WriteByte(0);
            int L = raw.Length;
            if (L < 15) ms.WriteByte((byte)(L << 4));
            else { ms.WriteByte(0xF0); int r = L - 15; while (r >= 255) { ms.WriteByte(255); r -= 255; } ms.WriteByte((byte)r); }
            ms.Write(raw, 0, L);
            return ms.ToArray();
        }
    }
}
#endif
