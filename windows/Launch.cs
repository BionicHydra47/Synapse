using System;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Runtime.InteropServices;
using System.Diagnostics;
using System.Windows.Forms;

static class Launch
{
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr handle);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr handle, int window);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr handle);

    static void Activate(string path)
    {
        foreach (var process in Process.GetProcessesByName("Synapse"))
            using (process)
                try
                {
                    var handle = process.MainWindowHandle;
                    if (handle == IntPtr.Zero ||
                        !String.Equals(process.MainModule.FileName, path, StringComparison.OrdinalIgnoreCase)) continue;
                    if (IsIconic(handle)) ShowWindow(handle, 9);
                    SetForegroundWindow(handle);
                    return;
                }
                catch (System.ComponentModel.Win32Exception) {}
                catch (InvalidOperationException) {}
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            var site = new InstallSite(AppDomain.CurrentDomain.BaseDirectory);
            using var gate = new Mutex(true, site.Gate, out bool first);
            if (!first)
            {
                Activate(site.Launcher);
                return 0;
            }
            site.CheckRoot();
            string folder = site.Verify(InstallSite.Id(site.Current));
            var window = Assembly.LoadFrom(Path.Combine(folder, "Window.exe"));
            return (int)window.EntryPoint.Invoke(null, new object[] { args });
        }
        catch (Exception)
        {
            MessageBox.Show("无法打开当前版本。请重新运行安装包修复或退回上一版，工作资料会保留。", "Synapse");
            return 1;
        }
    }
}
