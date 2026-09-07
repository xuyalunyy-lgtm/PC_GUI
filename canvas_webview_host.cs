using System;
using System.Drawing;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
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
            Text = "LVGL GUI"
        };

        var web = new WebView2 { Dock = DockStyle.Fill };
        form.Controls.Add(web);

        bool allowClose = false;
        int closeRequestSeq = 0;
        bool closePromptPending = false;

        form.FormClosing += (sender, e) =>
        {
            if (allowClose || parent != IntPtr.Zero)
                return;
            e.Cancel = true;
            if (closePromptPending || web.CoreWebView2 == null)
                return;
            closePromptPending = true;
            int requestId = ++closeRequestSeq;
            string payload = "{\"messages\":[{\"type\":\"host_event\",\"name\":\"close_request\",\"request_id\":\"" + requestId + "\"}]}";
            try
            {
                web.CoreWebView2.PostWebMessageAsJson(payload);
            }
            catch
            {
                closePromptPending = false;
                // 宿主异常：保留恢复草稿后允许退出。
                var choice = MessageBox.Show(
                    "无法与编辑器通信。是否保留恢复草稿并退出？",
                    "退出确认",
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning);
                if (choice == DialogResult.Yes)
                {
                    allowClose = true;
                    form.BeginInvoke(new Action(() => form.Close()));
                }
            }
        };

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
                var bridgeBase = new Uri(url).GetLeftPart(UriPartial.Authority) + "/";
                var bridgeClient = new HttpClient { BaseAddress = new Uri(bridgeBase), Timeout = TimeSpan.FromSeconds(30) };
                var bridgeCancel = new System.Threading.CancellationTokenSource();
                web.CoreWebView2.WebMessageReceived += async (source, message) =>
                {
                    try
                    {
                        var json = message.WebMessageAsJson;
                        if (json != null && json.IndexOf("allow_close", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            allowClose = true;
                            closePromptPending = false;
                            form.BeginInvoke(new Action(() => form.Close()));
                            return;
                        }
                        if (json != null && json.IndexOf("close_cancelled", StringComparison.OrdinalIgnoreCase) >= 0)
                        {
                            closePromptPending = false;
                            return;
                        }
                        using (var body = new StringContent(json, Encoding.UTF8, "application/json"))
                            await bridgeClient.PostAsync("api/push", body);
                    }
                    catch { /* Python bridge 短暂重启时由下一条消息恢复。 */ }
                };
                form.FormClosed += (closedSender, closedArgs) =>
                {
                    bridgeCancel.Cancel();
                    bridgeClient.Dispose();
                    bridgeCancel.Dispose();
                };
                bool relayStarted = false;
                web.CoreWebView2.NavigationCompleted += (navSender, navArgs) =>
                {
                    if (relayStarted || !navArgs.IsSuccess) return;
                    relayStarted = true;
                    var relayTask = RelayOutboundAsync(web, bridgeClient, bridgeCancel.Token, () =>
                    {
                        allowClose = true;
                        closePromptPending = false;
                        form.BeginInvoke(new Action(() =>
                        {
                            if (!form.IsDisposed) form.Close();
                        }));
                    });
                };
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

    private static async Task RelayOutboundAsync(
        WebView2 web,
        HttpClient client,
        System.Threading.CancellationToken cancel,
        Action onAllowClose)
    {
        while (!cancel.IsCancellationRequested)
        {
            bool retry = false;
            try
            {
                var json = await client.GetStringAsync("api/pull?wait=20");
                if (cancel.IsCancellationRequested || web.IsDisposed) return;
                if (json != null && json.IndexOf("\"host_control\"", StringComparison.Ordinal) >= 0
                    && json.IndexOf("allow_close", StringComparison.Ordinal) >= 0)
                {
                    onAllowClose();
                    // 仍转发给页面，便于清理 UI 状态。
                }
                web.BeginInvoke(new Action(() =>
                {
                    if (!web.IsDisposed && web.CoreWebView2 != null)
                        web.CoreWebView2.PostWebMessageAsJson(json);
                }));
            }
            catch
            {
                if (cancel.IsCancellationRequested) return;
                retry = true;
            }
            if (retry) await Task.Delay(150);
        }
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
