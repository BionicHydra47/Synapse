using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Drawing;
using System.Threading.Tasks;
using System.Text.RegularExpressions;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

sealed class Setup : Form
{
    static Stream Resource(string name) => Assembly.GetExecutingAssembly().GetManifestResourceStream(name);

    static void Check(string folder)
    {
        using var process = Process.Start(new ProcessStartInfo(Path.Combine(folder, "Window.exe"), "--check")
        {
            CreateNoWindow = true, UseShellExecute = false, WorkingDirectory = folder
        });
        InstallSite.Require(process.WaitForExit(45000), "自检超时。");
        InstallSite.Require(process.ExitCode == 0, process.ExitCode == 2 ?
            "需要 Microsoft Edge WebView2 Runtime x64，请从微软官网下载后再安装。" :
            "运行环境自检失败（" + process.ExitCode + "），请核对 Windows x64、.NET Framework 和安装包。");
    }

    // Every service and scheduled worker keeps this exact image mapped, even after the window exits.
    static void EnsureIdle(InstallSite site)
    {
        if (!File.Exists(site.Owner)) return;
        site.CheckRoot();
        if (!Directory.Exists(site.Versions)) return;
        foreach (string dir in Directory.EnumerateDirectories(site.Versions))
        {
            string python = InstallSite.Entry(dir, "python/python.exe");
            if (!File.Exists(python)) continue;
            try { using var probe = File.Open(python, FileMode.Open, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException)
            {
                throw new IOException("后台还在使用程序。请打开 Synapse，选择彻底退出后再试。");
            }
        }
    }

    static void Install(InstallSite site)
    {
        using var payload = Resource("payload.zip");
        InstallSite.Require(InstallSite.Hash(payload) == Pins.Payload, "安装包已损坏，请核对 SHA-256。");
        payload.Position = 0;
        Directory.CreateDirectory(site.Root);
        if (!Directory.EnumerateFileSystemEntries(site.Root).Any()) File.WriteAllText(site.Owner, InstallSite.Signature);
        site.CheckRoot();
        if (File.Exists(site.Launcher))
        {
            using var installed = File.OpenRead(site.Launcher);
            CheckLauncher(site, installed);
        }
        if (File.Exists(site.Current))
        {
            string current = InstallSite.Id(site.Current);
            if (current.StartsWith(Pins.Manifest + "-") && File.Exists(site.Launcher))
            {
                string verified = null;
                try { verified = site.Verify(current); }
                catch (InvalidDataException) {}
                catch (FileNotFoundException) {}
                catch (DirectoryNotFoundException) {}
                if (verified != null) { Check(verified); return; }
                // Keep the old files. A fresh directory avoids overwriting a user edit.
            }
        }
        Directory.CreateDirectory(site.Versions);
        string id = Pins.Manifest + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
        string folder = Path.Combine(site.Versions, id);
        InstallSite.Require(!Directory.Exists(folder), "版本目录已被占用。");
        Directory.CreateDirectory(folder);
        using (var zip = new ZipArchive(payload, ZipArchiveMode.Read))
        {
            foreach (var entry in zip.Entries)
            {
                string path = InstallSite.Entry(folder, entry.FullName);
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                using var input = entry.Open();
                using var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write);
                input.CopyTo(output);
            }
        }
        Check(site.Verify(id));
        using var launcher = Resource("Synapse.exe");
        InstallSite.Require(InstallSite.Hash(launcher) == Pins.Launcher, "入口程序损坏。");
        launcher.Position = 0;
        if (!File.Exists(site.Launcher))
        {
            string next = Path.Combine(site.Root, Guid.NewGuid().ToString("N"));
            using (var output = new FileStream(next, FileMode.CreateNew, FileAccess.Write))
                launcher.CopyTo(output);
            File.Move(next, site.Launcher);
        }
        Switch(site, id);
    }

    static void Switch(InstallSite site, string id)
    {
        if (File.Exists(site.Previous)) InstallSite.Id(site.Previous);
        string pointer = Path.Combine(site.Root, Guid.NewGuid().ToString("N"));
        File.WriteAllText(pointer, id);
        if (File.Exists(site.Current)) File.Replace(pointer, site.Current, site.Previous);
        else File.Move(pointer, site.Current);
    }

    static Dictionary<string, string> RemovalPlan(InstallSite site)
    {
        site.CheckRoot();
        var plan = new Dictionary<string, string>();
        using var installed = File.OpenRead(site.Launcher);
        plan.Add(site.Launcher, CheckLauncher(site, installed));
        foreach (var pointer in new[] { site.Current, site.Previous })
        {
            if (!File.Exists(pointer)) continue;
            InstallSite.Id(pointer);
            plan.Add(pointer, InstallSite.Hash(pointer));
        }
        foreach (var dir in Directory.EnumerateDirectories(site.Versions))
        {
            if (!Regex.IsMatch(Path.GetFileName(dir), @"^[0-9a-f]{64}-[0-9a-f]{8}$")) continue;
            InstallSite.NoLinks(dir);
            if (!File.Exists(Path.Combine(dir, InstallSite.Inventory))) continue;
            foreach (var entry in InstallSite.Files(dir))
                if (File.Exists(entry.Key) && InstallSite.Hash(entry.Key) == entry.Value)
                    plan.Add(entry.Key, entry.Value);
        }
        return plan;
    }

    // The launcher is immutable in an existing installation. The previous artwork
    // is accepted only for the original byte-identical entry and a known prior inventory.
    static bool HasPreviousRelease(InstallSite site)
    {
        if (!File.Exists(site.Current) || !Directory.Exists(site.Versions)) return false;
        InstallSite.Id(site.Current);
        foreach (var dir in Directory.EnumerateDirectories(site.Versions))
        {
            var id = Path.GetFileName(dir);
            if (!Regex.IsMatch(id, @"^[0-9a-f]{64}-[0-9a-f]{8}$")) continue;
            var digest = id.Substring(0, 64);
            if (digest != "f4b96645b4c079880c7bb52674b59bfea16eb74b89cae1741e5accdc66093ad2" &&
                digest != "63c5e91e5c4e5052cb60444cf0bb66de2d8bbb7df6efb2a7d825e519b2654c46") continue; // B04
            var inventory = InstallSite.Entry(dir, InstallSite.Inventory);
            if (File.Exists(inventory) && InstallSite.Hash(inventory) == digest) return true;
        }
        return false;
    }

    // Caller has checked the root and keeps this stream open through switch or launch.
    static string CheckLauncher(InstallSite site, Stream launcher)
    {
        const string prior = "d7dafcc335f829e34e193fe118ba3f24f208835a24e7066d1ab4bee8683f03a3";
        var digest = InstallSite.Hash(launcher);
        InstallSite.Require(digest == Pins.Launcher || (digest == prior && HasPreviousRelease(site)),
                            "入口程序已变化，请核对原目录或另选空目录安装。");
        return digest;
    }

    static void RunAction(InstallSite site, string action, Func<int, bool> consent = null)
    {
        using var gate = new Mutex(true, site.Gate, out bool first);
        InstallSite.Require(first, "请先在 Synapse 中彻底退出，再试一次。");
        EnsureIdle(site);
        if (action == "--install") Install(site);
        else if (action == "--rollback")
        {
            site.CheckRoot();
            using var launcher = File.OpenRead(site.Launcher);
            CheckLauncher(site, launcher);
            InstallSite.Id(site.Current);
            string old = InstallSite.Id(site.Previous);
            Check(site.Verify(old));
            Switch(site, old);
        }
        else if (action == "--preview-uninstall")
        {
            var files = RemovalPlan(site);
            if (consent == null) { Console.WriteLine(files.Count); return; }
            if (!consent(files.Count)) throw new OperationCanceledException("已取消卸载。");
            foreach (var pair in files)
            {
                InstallSite.NoLinks(pair.Key);
                if (File.Exists(pair.Key) && InstallSite.Hash(pair.Key) == pair.Value) File.Delete(pair.Key);
            }
        }
        else throw new InvalidDataException("不支持此操作。");
    }

    readonly TextBox path = new TextBox { Left = 32, Top = 123, Width = 508, AccessibleName = "安装目录" };
    readonly Label status = new Label { Left = 30, Top = 234, Width = 606, Height = 74 };
    readonly Button install, launch;
    bool busy;

    Button ButtonAt(string text, int left, int top, Action action)
    {
        var button = new Button { Text = text, Left = left, Top = top, Width = 140, Height = 38,
            FlatStyle = FlatStyle.Flat };
        button.Click += (_, __) => action();
        Controls.Add(button);
        return button;
    }

    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    void PaintSetup()
    {
        bool contrast = SystemInformation.HighContrast;
        BackColor = contrast ? SystemColors.Window : Color.FromArgb(250, 249, 246);
        ForeColor = contrast ? SystemColors.WindowText : Color.FromArgb(41, 41, 36);
        if (IsHandleCreated)
        {
            int color = contrast ? -1 : ColorTranslator.ToWin32(BackColor);
            int text = contrast ? -1 : ColorTranslator.ToWin32(ForeColor);
            if (DwmSetWindowAttribute(Handle, 35, ref color, 4) == 0)
                DwmSetWindowAttribute(Handle, 36, ref text, 4);
        }
        var primary = launch?.Enabled == true ? launch : install;
        foreach (var button in Controls.OfType<Button>())
        {
            bool active = button == primary && button.Enabled;
            button.FlatStyle = contrast ? FlatStyle.System : FlatStyle.Flat;
            button.BackColor = active ? Color.FromArgb(172, 65, 39) : Color.FromArgb(255, 254, 250);
            button.ForeColor = active ? Color.White : ForeColor;
            button.FlatAppearance.BorderColor = active ? button.BackColor : Color.FromArgb(208, 205, 194);
        }
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        PaintSetup();
    }

    protected override void OnSystemColorsChanged(EventArgs e)
    {
        base.OnSystemColorsChanged(e);
        PaintSetup();
    }

    protected override void OnLayout(LayoutEventArgs e)
    {
        base.OnLayout(e);
        if (launch == null) return;
        // At non-100% DPI WinForms may rescale static labels a second time.
        // Constrain them to the same edges as the input and buttons.
        foreach (var label in Controls.OfType<Label>().Where(item => !item.AutoSize))
        {
            label.Width = ClientSize.Width - label.Left - path.Left;
            label.Height = label == status ? launch.Top - status.Top - 8 : path.Height;
        }
    }

    Setup()
    {
        SuspendLayout();
        Text = "Synapse · 安装与维护";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        Font = new Font("Microsoft YaHei UI", 10);
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(672, 386);
        Controls.Add(new PictureBox { Left = 30, Top = 22, Width = 42, Height = 42,
            Image = Icon.ToBitmap(), SizeMode = PictureBoxSizeMode.Zoom });
        Controls.Add(new Label { Left = 78, Top = 24, AutoSize = true, Font = new Font("Georgia", 21),
            Text = "Synapse" });
        Controls.Add(new Label { Left = 470, Top = 31, Width = 172, Height = 26,
            TextAlign = ContentAlignment.MiddleRight, Text = "Windows Beta" });
        Controls.Add(new Label { Left = 30, Top = 87, Width = 610, Height = 28,
            Text = "选择一个空的专用目录，或选择原安装目录进行维护。" });
        path.Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                 "Programs", "Synapse");
        Controls.Add(path);
        var browse = ButtonAt("选择…", 552, 116, () =>
        {
            using var dialog = new FolderBrowserDialog { Description = "选择 Synapse 程序目录" };
            if (dialog.ShowDialog(this) == DialogResult.OK) path.Text = dialog.SelectedPath;
        });
        browse.Width = 88;
        install = ButtonAt("安装或修复", 32, 176, () => Apply("--install"));
        ButtonAt("退回上一版", 184, 176, () => Apply("--rollback"));
        ButtonAt("卸载…", 336, 176, () => Apply("--preview-uninstall"));
        status.Text = "安装无需联网。需 Windows x64、.NET Framework 4.8 和 Microsoft Edge WebView2 运行时。此测试版未签名。";
        Controls.Add(status);
        launch = ButtonAt("打开 Synapse", 478, 317, () =>
        {
            try
            {
                var site = new InstallSite(path.Text);
                site.CheckRoot();
                using var launcher = File.OpenRead(site.Launcher);
                CheckLauncher(site, launcher);
                Process.Start(new ProcessStartInfo(site.Launcher) { UseShellExecute = false, WorkingDirectory = site.Root });
                Close();
            }
            catch (Exception ex) { status.Text = ex.Message; }
        });
        launch.Width = 162;
        launch.EnabledChanged += (_, __) => PaintSetup();
        launch.Enabled = false;
        path.TextChanged += (_, __) => launch.Enabled = false;
        FormClosing += (_, e) => e.Cancel = busy;
        ResumeLayout(true);
    }

    async void Apply(string action)
    {
        busy = true;
        foreach (Control item in Controls)
            if (item is Button || item is TextBox) item.Enabled = false;
        status.Text = "正在核对安装目录和程序文件…";
        bool ready = false;
        try
        {
            InstallSite.Require(Path.IsPathRooted(path.Text) && Path.GetPathRoot(path.Text).Length == 3,
                         "请填入完整的本地目录。");
            var site = new InstallSite(path.Text);
            bool Confirm(int count) => (bool)Invoke(new Func<bool>(() => MessageBox.Show(this,
                "卸载此目录中已核实的 " + count + " 个程序文件和版本指针？\n\n" + site.Root +
                "\n\n保留用户新增或修改的文件、工作资料和账号连接。如需断开账号，请先返回应用单独操作。",
                "确认卸载 Synapse", MessageBoxButtons.YesNo, MessageBoxIcon.Warning,
                MessageBoxDefaultButton.Button2) == DialogResult.Yes));
            await Task.Run(() => RunAction(site, action, Confirm));
            ready = action != "--preview-uninstall";
            status.Text = ready ? (action == "--rollback" ? "已退回上一版。" : "已安装并通过本机自检。") +
                                  "以后可双击此目录里的 Synapse.exe 打开。"
                                : "已卸载程序。原目录标记、个人资料和账号连接保留。";
        }
        catch (Exception ex) { status.Text = ex.Message; }
        finally
        {
            foreach (Control item in Controls)
                if (item is Button || item is TextBox) item.Enabled = true;
            launch.Enabled = ready;
            busy = false;
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            if (args.Length == 0)
            {
                Application.EnableVisualStyles();
                Application.Run(new Setup());
            }
            else
            {
                InstallSite.Require(args.Length == 2, "请选择安装目录。");
                RunAction(new InstallSite(args[1]), args[0]);
            }
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error.Message); return 1; }
    }
}
