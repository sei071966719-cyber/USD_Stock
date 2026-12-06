// Stock Paste USD - Setup window (C# WinForms, .NET Framework 4.x, C# 5).
// The work itself is done by install.ps1 / uninstall.ps1 / install_project.ps1 next to this exe,
// so the window always behaves exactly like the .bat files. This window only chooses what to pass to them.
// Build: build_setup.bat (csc.exe /codepage:65001)
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("Stock Paste USD Setup")]
[assembly: System.Reflection.AssemblyVersion("3.1.0.0")]

namespace StockPasteUSDSetup
{
    class Item
    {
        public string Key;
        public string Label;
        public bool Found;
        public CheckBox Box;
    }

    class SetupForm : Form
    {
        readonly string here;
        readonly List<Item> items = new List<Item>();
        FlowLayoutPanel list;
        TextBox dirBox, logBox;
        ProgressBar bar;
        Label status;
        Button installBtn, uninstallBtn, projectBtn, browseBtn, allBtn;
        bool busy;

        public SetupForm()
        {
            here = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
            Text = "Stock Paste USD 3.1.0 セットアップ";
            Font = UiFont(9f);
            // the window is DPI aware: scale the fixed sizes for 125 % / 150 % / 200 % displays
            float k = 1f;
            try { using (var g = CreateGraphics()) k = Math.Max(1f, g.DpiX / 96f); } catch { }
            ClientSize = new Size((int)(620 * k), (int)(600 * k));
            MinimumSize = new Size((int)(560 * k), (int)(520 * k));
            StartPosition = FormStartPosition.CenterScreen;

            var root = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 7, Padding = new Padding(10) };
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 45));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 55));
            Controls.Add(root);

            var head = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, WrapContents = false };
            head.Controls.Add(new Label { Text = "入れる先（この PC で見つかったもの）", AutoSize = true, Margin = new Padding(0, 6, 12, 0) });
            allBtn = new Button { Text = "すべて選ぶ / 外す", AutoSize = true };
            allBtn.Click += delegate { ToggleAll(); };
            head.Controls.Add(allBtn);
            root.Controls.Add(head);

            list = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown, WrapContents = true, AutoScroll = true, BorderStyle = BorderStyle.FixedSingle };
            root.Controls.Add(list);

            var dirRow = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, ColumnCount = 3 };
            dirRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            dirRow.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            dirRow.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            dirRow.Controls.Add(new Label { Text = "本体のフォルダ", AutoSize = true, Anchor = AnchorStyles.Left, Margin = new Padding(0, 6, 6, 0) }, 0, 0);
            dirBox = new TextBox { Dock = DockStyle.Fill };
            dirRow.Controls.Add(dirBox, 1, 0);
            browseBtn = new Button { Text = "参照…", AutoSize = true };
            browseBtn.Click += delegate { BrowseDir(); };
            dirRow.Controls.Add(browseBtn, 2, 0);
            root.Controls.Add(dirRow);

            root.Controls.Add(new Label
            {
                AutoSize = true,
                ForeColor = Color.DimGray,
                Text = "ストック（保存したデータ）は、アンインストールしても消えません。\n" +
                       "Unity・Unreal はプロジェクトごとに「プロジェクトを選ぶ」で入れます。"
            });

            var buttons = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill };
            installBtn = new Button { Text = "インストール", AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
            uninstallBtn = new Button { Text = "アンインストール", AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
            projectBtn = new Button { Text = "プロジェクトを選ぶ（Unity / Unreal）", AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
            installBtn.Click += delegate { Install(); };
            uninstallBtn.Click += delegate { Uninstall(); };
            projectBtn.Click += delegate { ChooseProject(); };
            buttons.Controls.Add(installBtn);
            buttons.Controls.Add(uninstallBtn);
            buttons.Controls.Add(projectBtn);
            root.Controls.Add(buttons);

            var prog = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, ColumnCount = 2 };
            prog.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            prog.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            bar = new ProgressBar { Dock = DockStyle.Fill, Maximum = 8, Height = 18 };
            status = new Label { AutoSize = true, Text = "", Margin = new Padding(8, 3, 0, 0) };
            prog.Controls.Add(bar, 0, 0);
            prog.Controls.Add(status, 1, 0);
            root.Controls.Add(prog);

            logBox = new TextBox { Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Both, WordWrap = false, Font = MonoFont(9f), BackColor = Color.White };
            root.Controls.Add(logBox);

            Shown += delegate { Start(); };
        }

        // ---------- start: find the scripts, the DCCs and the folder ----------
        string Script(string name) { return Path.Combine(here, name); }

        void Start()
        {
            if (!File.Exists(Script("install.ps1")) || !File.Exists(Script("spu_common.ps1")) || !Directory.Exists(Path.Combine(here, "stock_paste_usd")))
            {
                Log("install.ps1 などが見つかりません。zip を全部展開して、展開したフォルダの中の StockPasteUSD_Setup.exe を開いてください。");
                Log("  探した場所: " + here);
                SetButtons(false);
                return;
            }
            dirBox.Text = DefaultDir();
            Log("本体のフォルダ: " + dirBox.Text);
            SetButtons(false);
            status.Text = "DCC を探しています…";
            Run("install.ps1", "-List", true, delegate (string output, int code)
            {
                ParseItems(output);
                if (code != 0 || output.IndexOf("ITEM|", StringComparison.Ordinal) < 0)
                {
                    Log(string.Format("DCC を探せませんでした（終了コード {0}）。", code));
                    Hint(output);
                }
                status.Text = "";
                SetButtons(true);
                ActiveControl = installBtn;
            });
        }

        void ParseItems(string output)
        {
            list.Controls.Clear();
            items.Clear();
            foreach (string raw in output.Split('\n'))
            {
                string line = raw.Trim();
                if (!line.StartsWith("ITEM|")) continue;
                string[] p = line.Split('|');
                if (p.Length < 4) continue;
                var it = new Item { Key = p[1], Label = p[2], Found = p[3] == "1" };
                string text = it.Label;
                if (it.Key == "unreal") text = (it.Label.Length > 7 ? it.Label : "Unreal") + "（UE_PYTHONPATH・全プロジェクト共通）";
                if (it.Key == "nuke" && it.Label == "Nuke") text = "Nuke";
                if (it.Key == "painter") text = "Substance 3D Painter";
                if (!it.Found) text += "（見つかりません）";
                it.Box = new CheckBox { Text = text, AutoSize = true, Checked = it.Found, Enabled = it.Found, Margin = new Padding(6, 4, 12, 2) };
                items.Add(it);
                list.Controls.Add(it.Box);
            }
            Log(string.Format("見つかった DCC: {0} 個", items.FindAll(delegate (Item i) { return i.Found; }).Count));
        }

        static bool CanWrite(string dir)
        {
            try
            {
                string probeDir = Directory.Exists(dir) ? dir : Path.GetDirectoryName(dir);
                string probe = Path.Combine(probeDir, ".spu_write_test_" + Guid.NewGuid().ToString("N"));
                File.WriteAllText(probe, "x");
                File.Delete(probe);
                return true;
            }
            catch { return false; }
        }

        static bool HasFont(string name)
        {
            try { using (var f = new Font(name, 9f)) return string.Equals(f.Name, name, StringComparison.OrdinalIgnoreCase); }
            catch { return false; }
        }

        static Font UiFont(float size)
        {
            // Japanese fonts are not on every Windows (English Windows without the Japanese fonts): fall back to the system font
            foreach (string n in new[] { "Yu Gothic UI", "Meiryo UI", "MS UI Gothic" }) if (HasFont(n)) return new Font(n, size);
            return new Font(SystemFonts.MessageBoxFont.FontFamily, size);
        }

        static Font MonoFont(float size)
        {
            foreach (string n in new[] { "MS Gothic", "BIZ UDGothic", "Consolas" }) if (HasFont(n)) return new Font(n, size);
            return new Font(FontFamily.GenericMonospace, size);
        }

        static bool PlainPath(string d)
        {
            // Maya / 3ds Max start-up scripts can only use ASCII paths without quote characters
            return Regex.IsMatch(d, @"^[\x20-\x7E]+$") && d.IndexOfAny(new[] { '\'', '"', '`' }) < 0;
        }

        static string Env(string name) { return Environment.GetEnvironmentVariable(name) ?? ""; }

        string DefaultDir()
        {
            // 1) where it is installed now (the Maya module file / Nuke menu line point at it)
            string existing = FindInstalledDir();
            if (existing != null) return existing;
            // 2) ProgramData (shared by every user), 3) the Public folder (always ASCII), 4) LOCALAPPDATA
            //    (the same order as install.ps1; a folder that cannot be written or has non-ASCII letters is skipped)
            foreach (string b in new[] { Env("ProgramData"), Env("PUBLIC"), Env("LOCALAPPDATA") })
            {
                if (b == "") continue;
                string d = Path.Combine(b, "StockPasteUSD");
                if (PlainPath(d) && CanWrite(d)) return d;
            }
            return Path.Combine(Env("LOCALAPPDATA"), "StockPasteUSD");
        }

        string Documents()
        {
            string d = Env("SPU_DOCUMENTS");
            return d != "" ? d : Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
        }

        string FindInstalledDir()
        {
            var cands = new List<string>();
            try
            {
                string maya = Env("MAYA_APP_DIR") != "" ? Env("MAYA_APP_DIR").Split(';')[0] : Path.Combine(Documents(), "maya");
                cands.Add(Path.Combine(maya, @"modules\stockPasteUSD.mod"));
                if (Directory.Exists(maya))
                    foreach (string d in Directory.GetDirectories(maya)) cands.Add(Path.Combine(d, @"modules\stockPasteUSD.mod"));
            }
            catch { }
            foreach (string f in cands)
            {
                try
                {
                    if (!File.Exists(f)) continue;
                    var m = Regex.Match(File.ReadAllText(f), @"^\+\s+StockPasteUSD\s+\S+\s+(.+?)/maya\s*$", RegexOptions.Multiline);
                    if (m.Success)
                    {
                        string dir = m.Groups[1].Value.Replace('/', '\\');
                        if (Directory.Exists(Path.Combine(dir, "stock_paste_usd"))) return dir;
                    }
                }
                catch { }
            }
            foreach (string b in new[] { Env("ProgramData"), Env("PUBLIC"), Env("LOCALAPPDATA") })
            {
                if (b == "") continue;
                string d = Path.Combine(b, "StockPasteUSD");
                if (Directory.Exists(Path.Combine(d, "stock_paste_usd"))) return d;
            }
            return null;
        }

        void BrowseDir()
        {
            using (var dlg = new FolderBrowserDialog { Description = "本体を入れるフォルダ（中に StockPasteUSD フォルダを作ります）", ShowNewFolderButton = true })
            {
                if (dlg.ShowDialog(this) != DialogResult.OK) return;
                string d = dlg.SelectedPath.TrimEnd('\\');
                if (!string.Equals(Path.GetFileName(d), "StockPasteUSD", StringComparison.OrdinalIgnoreCase)) d = Path.Combine(d, "StockPasteUSD");
                dirBox.Text = d;
            }
        }

        string InstallDir()
        {
            string d = dirBox.Text.Trim().Trim('"').TrimEnd('\\', '/');
            if (d == "") return "";
            if (!string.Equals(Path.GetFileName(d), "StockPasteUSD", StringComparison.OrdinalIgnoreCase)) d = Path.Combine(d, "StockPasteUSD");
            return d;
        }

        void ToggleAll()
        {
            bool any = false;
            foreach (var it in items) if (it.Found && !it.Box.Checked) any = true;
            foreach (var it in items) if (it.Found) it.Box.Checked = any;
        }

        // ---------- actions ----------
        List<Item> Checked() { return items.FindAll(delegate (Item i) { return i.Found && i.Box.Checked; }); }
        bool AllChecked() { return items.TrueForAll(delegate (Item i) { return !i.Found || i.Box.Checked; }); }

        string TargetsArg()
        {
            // everything checked: no -Targets, exactly like install.bat / uninstall.bat
            if (AllChecked()) return "";
            var keys = new List<string>();
            foreach (var it in Checked()) keys.Add(it.Key);
            return " -Targets " + Quote(string.Join(",", keys.ToArray()));
        }

        static string Quote(string s) { return "\"" + s.Replace("\"", "") + "\""; }

        void Install()
        {
            if (Checked().Count == 0) { MessageBox.Show(this, "入れる先を 1 つ以上選んでください。", Text); return; }
            string dir = InstallDir();
            if (dir == "") { MessageBox.Show(this, "本体のフォルダを入れてください。", Text); return; }
            if (!PlainPath(dir))
            {
                MessageBox.Show(this, "本体のフォルダに日本語・全角文字・' などが入っています。Maya / 3ds Max はこの場所からプラグインを読めません。\n半角英数字だけのフォルダ（例: C:\\Tools）を選んでください。", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            dirBox.Text = dir;
            Log("");
            Log("=== インストール: " + Names());
            Run("install.ps1", "-Progress -InstallDir " + Quote(dir) + TargetsArg(), false, delegate (string o, int code)
            {
                Finish(code, "インストールしました。開いている DCC は再起動してください（Blender はアドオンを有効にします）。");
            });
        }

        void Uninstall()
        {
            if (Checked().Count == 0) { MessageBox.Show(this, "外す先を 1 つ以上選んでください。", Text); return; }
            bool all = AllChecked();
            string msg = all
                ? "選んだすべての DCC から外し、本体のファイルも消します。ストックは消えません。\n続けますか？"
                : "選んだ DCC からだけ外します（ほかの DCC が使うので、本体のファイルは残します）。\n続けますか？";
            if (MessageBox.Show(this, msg, Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            Log("");
            Log("=== アンインストール: " + Names());
            string args = "-Progress" + TargetsArg() + (all ? "" : " -KeepFiles");
            string dir = InstallDir();
            if (dir != "") args += " -InstallDir " + Quote(dir);
            Run("uninstall.ps1", args, false, delegate (string o, int code)
            {
                Finish(code, "外しました。開いている DCC は再起動してください。");
            });
        }

        void ChooseProject()
        {
            using (var dlg = new FolderBrowserDialog { Description = "Unity または Unreal のプロジェクトフォルダを選んでください（Assets または .uproject があるフォルダ）", ShowNewFolderButton = false })
            {
                if (dlg.ShowDialog(this) != DialogResult.OK) return;
                string proj = dlg.SelectedPath.TrimEnd('\\');
                bool unity = Directory.Exists(Path.Combine(proj, "Assets"));
                bool unreal = Directory.GetFiles(proj, "*.uproject").Length > 0;
                if (!unity && !unreal)
                {
                    MessageBox.Show(this, "Unity（Assets フォルダ）でも Unreal（.uproject）でもないフォルダです:\n" + proj, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return;
                }
                Log("");
                Log("=== プロジェクト: " + proj);
                string args = "";
                string dir = InstallDir();
                if (dir != "") args += "-InstallDir " + Quote(dir) + " ";
                args += Quote(proj);
                Run("install_project.ps1", args, false, delegate (string o, int code)
                {
                    Finish(code, unity ? "Unity に切り替えると、スクリプトのコンパイルと USD パッケージの追加が始まります。メニュー: Stock USD"
                                       : "Unreal Editor を再起動すると、メニューに Stock USD が出ます。");
                });
            }
        }

        string Names()
        {
            var n = new List<string>();
            foreach (var it in Checked()) n.Add(it.Label);
            return string.Join(", ", n.ToArray());
        }

        void Finish(int code, string ok)
        {
            SetButtons(true);
            if (code == 0)
            {
                bar.Value = bar.Maximum;
                status.Text = "完了";
                Log(ok);
            }
            else if (code == 1)
            {
                // install.ps1: done, but some DCC could not be set up
                bar.Value = bar.Maximum;
                status.Text = "一部失敗";
                Log("一部の DCC には入れられませんでした（ERROR の行）。ほかの DCC には入っています。");
                Hint(logBox.Text);
                MessageBox.Show(this, "一部の DCC には入れられませんでした。ウィンドウ下のログ（ERROR の行）を確認してください。", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            else
            {
                status.Text = "失敗";
                Log(string.Format("失敗しました（終了コード {0}）。上のログを確認してください。", code));
                Hint(logBox.Text);
                MessageBox.Show(this, "途中で失敗しました。ウィンドウ下のログを確認してください。", Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        void Hint(string text)
        {
            // typical reasons on other PCs, explained in Japanese
            if (Regex.IsMatch(text, "PSSecurityException|not digitally signed|デジタル署名|UnauthorizedAccess.*スクリプト|running scripts is disabled|スクリプトの実行が無効"))
                Log("  → この PC では PowerShell スクリプトの実行が会社のポリシーなどで禁止されています。管理者に相談するか、README の「手動で入れる」を見てください。");
            if (Regex.IsMatch(text, "Constrained|ConstrainedLanguage|AppLocker|WDAC"))
                Log("  → PowerShell が制限モード（AppLocker / WDAC）で動いています。管理者に相談してください。");
            if (Regex.IsMatch(text, "Controlled folder access|ransomware|Access to the path|アクセスが拒否|denied"))
                Log("  → Windows セキュリティの「コントロールされたフォルダー アクセス（ランサムウェア対策）」やウイルス対策ソフトが書き込みを止めている可能性があります。powershell.exe を許可するか、一時的にオフにしてもう一度実行してください。");
            if (Regex.IsMatch(text, "being used by another process|別のプロセスが使用中"))
                Log("  → ファイルが使用中です。DCC を閉じてからもう一度実行してください。");
        }

        void SetButtons(bool on)
        {
            busy = !on;
            installBtn.Enabled = uninstallBtn.Enabled = projectBtn.Enabled = browseBtn.Enabled = allBtn.Enabled = on;
            UseWaitCursor = !on;
        }

        void Log(string s)
        {
            logBox.AppendText(s + Environment.NewLine);
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (busy && MessageBox.Show(this, "まだ処理中です。閉じますか？", Text, MessageBoxButtons.YesNo) != DialogResult.Yes) e.Cancel = true;
            base.OnFormClosing(e);
        }

        // ---------- run a ps1 without a console window, stream its output into the log ----------
        delegate void Done(string output, int code);

        void Run(string script, string args, bool quiet, Done done)
        {
            SetButtons(false);
            bar.Value = 0;
            status.Text = "実行中…";
            var psi = new ProcessStartInfo
            {
                FileName = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe"),
                Arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File " + Quote(Script(script)) + " " + args,
                WorkingDirectory = here,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                RedirectStandardInput = true,
            };
            // powershell.exe writes redirected output in the console (OEM) code page
            Encoding enc = Encoding.GetEncoding(CultureInfo.CurrentCulture.TextInfo.OEMCodePage);
            psi.StandardOutputEncoding = enc;
            psi.StandardErrorEncoding = enc;
            var all = new StringBuilder();
            var t = new Thread(delegate ()
            {
                int code = -1;
                try
                {
                    using (var p = Process.Start(psi))
                    {
                        p.StandardInput.Close();      // never wait for keyboard input (Read-Host)
                        var errThread = new Thread(delegate ()
                        {
                            string l;
                            while ((l = p.StandardError.ReadLine()) != null) { string x = l; BeginInvoke((MethodInvoker)delegate { Log("! " + x); }); }
                        });
                        errThread.IsBackground = true;
                        errThread.Start();
                        string line;
                        while ((line = p.StandardOutput.ReadLine()) != null)
                        {
                            lock (all) all.AppendLine(line);
                            string ln = line;
                            BeginInvoke((MethodInvoker)delegate { OnLine(ln, quiet); });
                        }
                        p.WaitForExit();
                        errThread.Join(3000);
                        code = p.ExitCode;
                    }
                }
                catch (Exception ex)
                {
                    string m = ex.Message;
                    BeginInvoke((MethodInvoker)delegate { Log("! " + m); });
                }
                int c = code;
                BeginInvoke((MethodInvoker)delegate { done(all.ToString(), c); });
            });
            t.IsBackground = true;
            t.Start();
        }

        void OnLine(string line, bool quiet)
        {
            var m = Regex.Match(line, @"^@@PROGRESS (\d+) (\d+) (\S+)");
            if (m.Success)
            {
                bar.Maximum = Math.Max(1, int.Parse(m.Groups[2].Value));
                bar.Value = Math.Min(bar.Maximum, Math.Max(0, int.Parse(m.Groups[1].Value) - 1));
                status.Text = m.Groups[3].Value + "…";
                return;
            }
            if (!quiet) Log(line);
        }
    }

    static class Program
    {
        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new SetupForm());
        }
    }
}
