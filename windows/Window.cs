using System;
using System.Drawing;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.WinForms;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

sealed class Window : Form
{
    static readonly string Folder = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    static readonly string Python = Path.Combine(Folder, "python", "python.exe");

    static ProcessStartInfo StartInfo(string file, string arguments)
    {
        return new ProcessStartInfo(file, arguments)
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Folder,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
        };
    }

    static bool Works(string file, string arguments)
    {
        using var p = Process.Start(StartInfo(file, arguments));
        p.StandardInput.Close();
        p.BeginOutputReadLine();
        p.BeginErrorReadLine();
        return p.WaitForExit(15000) && p.ExitCode == 0;
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool check = args.Length == 1 && args[0] == "--check";
        try
        {
            CoreWebView2Environment.SetLoaderDllFolderPath(Folder);
            if (String.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString())) return 2;
        }
        catch (Exception)
        {
            if (!check) MessageBox.Show("需要 Microsoft Edge WebView2 Runtime x64。请查看安装说明。", "Synapse");
            return 2;
        }
        if (check)
        {
            if (!Works(Python, "-I -S -B -X utf8 -c \"import sys,ssl,ctypes,http.server,_winapi; " +
                              "sys.path.insert(0,'.'); import runtime, runtime.worker, app\"")) return 3;
            if (!Works(Path.Combine(Folder, "node", "node.exe"), "-e \"require('node:crypto')\"")) return 4;
            return 0;
        }
        bool simulation = args.Length == 2 && (args[0] == "--simulation" || args[0] == "--simulation-disconnected") &&
                          Path.IsPathRooted(args[1]) && Path.GetPathRoot(args[1]).Length == 3;
        if (args.Length != 0 && !simulation) return 1;
        string root = simulation ? Path.GetFullPath(args[1]) :
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Synapse", "Beta");
        Application.EnableVisualStyles();
        using var form = new Window(root, simulation, simulation && args[0] == "--simulation-disconnected");
        Application.Run(form);
        return form.failed ? 1 : 0;
    }

    static readonly Color Snow = Color.FromArgb(250, 249, 246);
    static readonly Color Ink = Color.FromArgb(35, 36, 33);
    // Otherwise WinForms infers the pane's name from a hidden recovery label.
    static WebView2 CreateWorkspace() => new WebView2 { Dock = DockStyle.Fill, AccessibleName = "Synapse 工作区" };
    WebView2 view = CreateWorkspace();
    readonly TableLayoutPanel recovery = new TableLayoutPanel {
        Dock = DockStyle.Fill, RowCount = 3, ColumnCount = 1, Visible = false
    };
    readonly Button retry = new Button {
        Anchor = AnchorStyles.Top, AutoSize = true, Padding = new Padding(14, 5, 14, 5),
        Text = "重新打开工作区", FlatStyle = FlatStyle.Flat, Enabled = false
    };
    string resume;
    readonly Label notice = new Label {
        Dock = DockStyle.Top, Height = 48, Padding = new Padding(18, 6, 12, 6),
        TextAlign = ContentAlignment.MiddleCenter, Text = "正在打开本机工作区…"
    };
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly string data;
    readonly bool simulation, disconnected;
    Process service;
    StreamWriter pipe;
    bool ready, requested, done, failed, draftWarning;
    string origin;

    Window(string root, bool simulate, bool startDisconnected)
    {
        data = root;
        snow = !UseDarkTheme();
        PaintSurfaces();
        simulation = simulate;
        disconnected = startDisconnected;
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
        Text = simulation ? "Synapse · 模拟" : "Synapse";
        Font = new Font("Microsoft YaHei UI", 10);
        StartPosition = FormStartPosition.CenterScreen;
        var screen = Screen.FromPoint(Cursor.Position).WorkingArea;
        using var desktop = Graphics.FromHwnd(IntPtr.Zero);
        var scale = desktop.DpiX / 96f;
        Size = new Size(Math.Min(screen.Width, (int)(1280 * scale)), Math.Min(screen.Height, (int)(800 * scale)));
        MinimumSize = new Size(340, 400);
        recovery.RowStyles.Add(new RowStyle(SizeType.Percent, 48));
        recovery.RowStyles.Add(new RowStyle(SizeType.Absolute, (int)(58 * scale)));
        recovery.RowStyles.Add(new RowStyle(SizeType.Percent, 52));
        recovery.Controls.Add(new Label {
            Dock = DockStyle.Fill, TextAlign = ContentAlignment.BottomCenter,
            Font = new Font(Font.FontFamily, 14, FontStyle.Bold), Text = "页面意外关闭"
        });
        recovery.Controls.Add(new Label {
            Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
            Padding = new Padding(12, 0, 12, 0), Text = "重新打开后可找回已保存的草稿。未保存的内容可能已丢失。"
        });
        recovery.Controls.Add(retry);
        retry.Click += Reopen;
        Controls.Add(recovery);
        Controls.Add(view);
        Controls.Add(notice);
        Shown += Run;
        FormClosing += ClosingRequest;
    }

    // Windows 11 DWM attributes apply only to this HWND. Older systems retain their native frame.
    [System.Runtime.InteropServices.DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    bool snow;
    string Preference => Path.Combine(data, "browser", "Synapse.appearance");

    static bool IsTheme(string value) => value == "ink" || value == "snow";

    bool UseDarkTheme()
    {
        try
        {
            var file = new FileInfo(Preference);
            return file.Exists && file.Length == 3 && !file.Attributes.HasFlag(FileAttributes.ReparsePoint) &&
                   File.ReadAllText(Preference) == "ink";
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }

    // Each loopback port has different session storage. Only carry this window's
    // two appearance choices across launches, alongside its own browser profile.
    void ChooseTheme(bool light)
    {
        if (snow == light) return;
        snow = light;
        MatchBrowserTheme(view.CoreWebView2);
        PaintSurfaces();
        PaintCaption();
        try
        {
            var file = new FileInfo(Preference);
            if (file.Exists && (file.Attributes.HasFlag(FileAttributes.ReparsePoint) || file.Length > 4 ||
                !IsTheme(File.ReadAllText(Preference)))) return;
            File.WriteAllText(Preference, snow ? "snow" : "ink");
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    void MatchBrowserTheme(CoreWebView2 web)
    {
        // Without a matching profile the renderer can present its dark default
        // for one frame before the local page paints, despite DefaultBackgroundColor.
        web.Profile.PreferredColorScheme = snow ? CoreWebView2PreferredColorScheme.Light
                                                : CoreWebView2PreferredColorScheme.Dark;
    }

    void PaintSurfaces()
    {
        bool highContrast = SystemInformation.HighContrast;
        BackColor = highContrast ? SystemColors.Window : (snow ? Snow : Ink);
        if (view != null) view.BackColor = view.DefaultBackgroundColor = BackColor;
        recovery.ForeColor = highContrast ? SystemColors.WindowText : (snow ? Ink : Snow);
        retry.ForeColor = highContrast ? SystemColors.HighlightText : (snow ? Snow : Ink);
        retry.BackColor = highContrast ? SystemColors.Highlight : (snow ? Ink : Snow);
        if (notice.TextAlign == ContentAlignment.MiddleCenter)
        {
            notice.BackColor = BackColor;
            notice.ForeColor = highContrast ? SystemColors.WindowText :
                (snow ? Color.FromArgb(104, 104, 98) : Color.FromArgb(189, 189, 181));
        }
        else
        {
            notice.ForeColor = highContrast ? SystemColors.WindowText : Color.FromArgb(73, 61, 36);
            notice.BackColor = highContrast ? SystemColors.Window : Color.FromArgb(255, 245, 218);
        }
    }

    void PaintCaption()
    {
        if (!IsHandleCreated) return;
        bool highContrast = SystemInformation.HighContrast;
        int color = highContrast ? -1 : ColorTranslator.ToWin32(BackColor);
        int text = highContrast ? -1 : ColorTranslator.ToWin32(snow ? Color.FromArgb(41, 41, 36)
                                                                  : Color.FromArgb(241, 240, 234));
        if (DwmSetWindowAttribute(Handle, 35, ref color, 4) == 0)
            DwmSetWindowAttribute(Handle, 36, ref text, 4);
    }

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        PaintCaption();
    }

    protected override void OnSystemColorsChanged(EventArgs e)
    {
        base.OnSystemColorsChanged(e);
        PaintSurfaces();
        PaintCaption();
    }

    void ShowNotice(string text, bool unsaved = false)
    {
        draftWarning = unsaved;
        notice.TextAlign = ContentAlignment.MiddleLeft;
        PaintSurfaces();
        notice.Text = text;
        notice.Visible = true;
        if (draftWarning) CheckDraftRecovery();
    }

    void CheckDraftRecovery()
    {
        var web = view?.CoreWebView2;
        if (draftWarning && web != null && Local(web.Source) && web.DocumentTitle.EndsWith(" · 草稿已保存", StringComparison.Ordinal))
        {
            draftWarning = false;
            notice.Visible = false;
        }
    }

    sealed class Reply
    {
        public bool ok { get; set; }
        public string op { get; set; }
        public string origin { get; set; }
        public string launch { get; set; }
        public string message { get; set; }
        public string code { get; set; }
        public bool? background { get; set; }
    }

    async Task<Reply> Receive()
    {
        var line = await service.StandardOutput.ReadLineAsync();
        if (line == null) throw new EndOfStreamException();
        return json.Deserialize<Reply>(line);
    }

    async void Run(object sender, EventArgs args)
    {
        try
        {
            var config = StartInfo(Python, "-I -S -B -X utf8 \"" + Path.Combine(Folder, "desktop") + "\"");
            config.StandardOutputEncoding = Encoding.UTF8;
            service = Process.Start(config);
            service.BeginErrorReadLine();
            pipe = new StreamWriter(service.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true };
            object start = simulation ? (object)new { op = "start", mode = "simulation", root = data }
                                      : new { op = "start", mode = "direct" };
            if (disconnected) start = new { op = "start", mode = "simulation", root = data, fakeAccount = "disconnected" };
            pipe.WriteLine(json.Serialize(start));
            var pending = Receive();
            if (await Task.WhenAny(pending, Task.Delay(30000)) != pending) throw new TimeoutException();
            var reply = await pending;
            if (!reply.ok)
            {
                failed = true;
                ShowNotice(reply.message ?? "工作区暂时无法打开，请关闭窗口后重试。");
                return;
            }
            origin = reply.origin;
            var uri = new Uri(origin);
            if (uri.Scheme != "http" || uri.Host != "127.0.0.1" || uri.Port <= 0 ||
                origin != "http://127.0.0.1:" + uri.Port || String.IsNullOrEmpty(reply.launch))
                throw new InvalidDataException();
            await Connect(reply.launch);
            ready = true;
            if (requested) RequestClose();
            while (true)
            {
                reply = await Receive();
                if (reply.op == "pageLost" && reply.ok && !String.IsNullOrEmpty(reply.launch))
                {
                    resume = reply.launch;
                    ready = true;
                    if (requested) RequestClose();
                    else EnableRetry();
                    continue;
                }
                if (reply.op == "exited" || (requested && reply.ok && reply.background.HasValue))
                {
                    ready = false;
                    pipe.Close();
                    pipe = null;
                    if (!await Task.Run(() => service.WaitForExit(15000)) || service.ExitCode != 0)
                        throw new IOException();
                    done = true;
                    Close();
                    return;
                }
                // A close already waiting for the lost page can fail before the
                // replacement is issued. Check again once the service revokes it.
                if (view == null && !ready && requested) continue;
                requested = false;
                if (resume != null) EnableRetry();
                ShowNotice(reply.message ?? "还不能关闭，请先保存输入或停止当前工作。", reply.code == "unsaved");
            }
        }
        catch (Exception)
        {
            failed = true;
            retry.Enabled = false;
            ShowNotice(ready ? "本机服务意外中断。请复制未发文字，重开后核对进度。"
                             : "无法打开工作区。请检查本机 WebView2、安装目录和资料目录后重试。");
        }
        finally
        {
            pipe?.Dispose();
            service?.Dispose();
        }
    }

    bool Local(string address) => address.StartsWith(origin + "/", StringComparison.Ordinal);

    void EnableRetry()
    {
        retry.Enabled = true;
        retry.Select();
    }

    void PageLost(WebView2 previous)
    {
        if (previous != view || failed || pipe == null || IsDisposed) return;
        ready = false;
        view = null;
        previous.Dispose();
        retry.Enabled = false;
        recovery.Visible = true;
        notice.Visible = false;
        try { pipe.WriteLine("{\"op\":\"pageLost\"}"); }
        catch (IOException)
        {
            failed = true;
            ShowNotice("本机服务已中断，请关闭后重开。");
        }
    }

    async void Reopen(object sender, EventArgs args)
    {
        if (resume == null || requested || failed) return;
        var launch = resume;
        resume = null;
        retry.Enabled = ready = false;
        var next = view = CreateWorkspace();
        PaintSurfaces();
        Controls.Add(next);
        next.BringToFront();
        try
        {
            await Connect(launch);
            if (view != next || failed) return;
            recovery.Visible = false;
            next.Focus();
            ready = true;
            if (requested) RequestClose();
        }
        catch (Exception) { PageLost(next); }
    }

    async Task Connect(string launch)
    {
        var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "browser"));
        await view.EnsureCoreWebView2Async(env);
        var web = view.CoreWebView2;
        var current = view;
        web.ProcessFailed += (_, e) =>
        {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited ||
                e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                BeginInvoke(new Action(() => PageLost(current)));
        };
        MatchBrowserTheme(web);
        web.Settings.AreHostObjectsAllowed = false;
        web.Settings.IsWebMessageEnabled = false;
        web.Settings.AreDevToolsEnabled = false;
        web.Settings.AreDefaultContextMenusEnabled = false;
        web.Settings.IsStatusBarEnabled = false;
        bool loaded = false;
        web.NavigationStarting += (_, e) =>
        {
            e.Cancel = !Local(e.Uri);
            if (!e.Cancel) loaded = false;
        };
        web.FrameNavigationStarting += (_, e) => e.Cancel = true;
        web.NewWindowRequested += (_, e) => e.Handled = true;
        web.LaunchingExternalUriScheme += (_, e) => e.Cancel = true;
        web.PermissionRequested += (_, e) => e.State = CoreWebView2PermissionState.Deny;
        web.WindowCloseRequested += (_, e) => Close();
        web.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All,
                                          CoreWebView2WebResourceRequestSourceKinds.All);
        web.WebResourceRequested += (_, e) =>
        {
            if (!Local(e.Request.Uri) && !e.Request.Uri.StartsWith("blob:" + origin + "/", StringComparison.Ordinal))
                e.Response = env.CreateWebResourceResponse(Stream.Null, 403, "Blocked", "");
        };
        // Observe appearance and recovery only; a page signal can never initiate or approve closing.
        web.DocumentTitleChanged += (_, __) =>
        {
            if (current != view || !Local(web.Source)) return;
            CheckDraftRecovery();
            if (loaded) ChooseTheme(web.DocumentTitle.StartsWith("Synapse · 雪纸", StringComparison.Ordinal));
        };
        await web.AddScriptToExecuteOnDocumentCreatedAsync(
            "if (window === top && location.origin === " + json.Serialize(origin) + @") {
                if (!sessionStorage.getItem('appearance'))
                    sessionStorage.setItem('appearance', " + json.Serialize(snow ? "snow" : "ink") + @");
                addEventListener('DOMContentLoaded', () => {
                    const root = document.documentElement;
                    const sync = () => document.title =
                        (root.dataset.theme === 'snow' ? 'Synapse · 雪纸' : 'Synapse') +
                        (root.hasAttribute('data-close-recovered') ? ' · 草稿已保存' : '');
                    new MutationObserver(sync).observe(root, {attributes:true, attributeFilter:['data-theme','data-close-recovered']});
                    sync();
                }, {once:true});
            }");
        web.DownloadStarting += SaveFile;
        web.NavigationCompleted += (_, e) =>
        {
            if (current != view) return;
            loaded = e.IsSuccess;
            if (e.IsSuccess && !requested) notice.Visible = false;
            else if (!e.IsSuccess) ShowNotice("本地页面加载失败，请关闭后重新打开。");
        };
        web.Navigate(origin + "/#" + Uri.EscapeDataString(launch));
    }

    void SaveFile(object sender, CoreWebView2DownloadStartingEventArgs e)
    {
        e.Cancel = true;
        if (!e.DownloadOperation.Uri.StartsWith("blob:" + origin + "/", StringComparison.Ordinal)) return;
        using var dialog = new SaveFileDialog
        {
            FileName = Path.GetFileName(e.ResultFilePath), Title = "保存 Synapse 成果",
            OverwritePrompt = true, RestoreDirectory = true
        };
        if (dialog.ShowDialog(this) != DialogResult.OK) return;
        e.ResultFilePath = dialog.FileName;
        e.Handled = true;
        e.Cancel = false;
    }

    void RequestClose()
    {
        try { pipe.WriteLine("{\"op\":\"close\"}"); }
        catch (IOException)
        {
            failed = true;
            ShowNotice("本机连接已中断，请复制未发内容后关闭。");
        }
    }

    void ClosingRequest(object sender, FormClosingEventArgs e)
    {
        if (done || failed) return;
        e.Cancel = true;
        if (requested) return;
        requested = true;
        retry.Enabled = false;
        ShowNotice(view == null ? "正在检查前台工作…" : "正在保存草稿并检查前台工作…");
        if (ready) RequestClose();
    }
}
