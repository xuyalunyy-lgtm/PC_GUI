using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

/// <summary>
/// Tiny WinForms WebView2 host embedded into the Tk canvas HWND.
/// Built on demand into runtime/webview2/sdk/CanvasWebViewHost.exe.
/// </summary>
internal static class Program
{
    [DllImport("user32.dll")]
    private static extern IntPtr SetParent(IntPtr hWndChild, IntPtr hWndNewParent);

    [DllImport("user32.dll")]
    private static extern bool MoveWindow(IntPtr hWnd, int X, int Y, int nWidth, int nHeight, bool bRepaint);

    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [STAThread]
    private static void Main(string[] args)
    {
        IntPtr parent = IntPtr.Zero;
        string url = "about:blank";
        string browserFolder = null;
        string userData = null;

        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            if (arg == "--parent" && i + 1 < args.Length)
                parent = ParseHandle(args[++i]);
            else if (arg.StartsWith("--parent=", StringComparison.Ordinal))
                parent = ParseHandle(arg.Substring(9));
            else if (arg == "--url" && i + 1 < args.Length)
                url = args[++i];
            else if (arg.StartsWith("--url=", StringComparison.Ordinal))
                url = arg.Substring(6);
            else if (arg == "--browser-folder" && i + 1 < args.Length)
                browserFolder = args[++i];
            else if (arg.StartsWith("--browser-folder=", StringComparison.Ordinal))
                browserFolder = arg.Substring(17);
            else if (arg == "--user-data" && i + 1 < args.Length)
                userData = args[++i];
            else if (arg.StartsWith("--user-data=", StringComparison.Ordinal))
                userData = arg.Substring(12);
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        var form = new Form
        {
            FormBorderStyle = parent == IntPtr.Zero ? FormBorderStyle.Sizable : FormBorderStyle.None,
            ShowInTaskbar = parent == IntPtr.Zero,
            StartPosition = FormStartPosition.CenterScreen,
            Location = new Point(0, 0),
            Size = new Size(1440, 900),
            MinimumSize = new Size(960, 640),
            BackColor = Color.FromArgb(23, 27, 34),
            Text = "UI Productivity"
        };

        var web = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(web);

        form.Shown += async (sender, e) =>
        {
            try
            {
                if (parent != IntPtr.Zero)
                {
                    SetParent(form.Handle, parent);
                    ResizeToParent(form, parent);
                }

                CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(
                    string.IsNullOrWhiteSpace(browserFolder) ? null : browserFolder,
                    string.IsNullOrWhiteSpace(userData) ? null : userData,
                    new CoreWebView2EnvironmentOptions());
                await web.EnsureCoreWebView2Async(env);
                web.CoreWebView2.Settings.AreDefaultContextMenusEnabled = false;
                web.CoreWebView2.Settings.AreDevToolsEnabled = true;
                web.CoreWebView2.Settings.IsStatusBarEnabled = false;
                web.CoreWebView2.Navigate(url);
            }
            catch (Exception ex)
            {
                MessageBox.Show(ex.Message, "Instant Canvas Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
                Application.Exit();
            }
        };

        var timer = new Timer { Interval = 100 };
        timer.Tick += (sender, e) =>
        {
            if (parent != IntPtr.Zero)
                ResizeToParent(form, parent);
        };
        timer.Start();

        Application.Run(form);
    }

    private static IntPtr ParseHandle(string text)
    {
        if (text.StartsWith("0x", StringComparison.OrdinalIgnoreCase))
            return new IntPtr(Convert.ToInt64(text, 16));
        return new IntPtr(long.Parse(text));
    }

    private static void ResizeToParent(Form form, IntPtr parent)
    {
        RECT rect;
        if (!GetClientRect(parent, out rect))
            return;
        int width = Math.Max(1, rect.Right - rect.Left);
        int height = Math.Max(1, rect.Bottom - rect.Top);
        if (form.Width != width || form.Height != height)
            MoveWindow(form.Handle, 0, 0, width, height, true);
    }
}
