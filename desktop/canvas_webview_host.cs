using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net.Http;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

/// <summary>
/// Tiny WinForms WebView2 host embedded into the Tk canvas HWND.
/// Built on demand into runtime/webview2/sdk/CanvasWebViewHost.exe.
/// </summary>
internal static class Program
{
    // Far deeper than any editor message (the default is 100): a page message the host
    // cannot read is dropped instead of being forwarded unchecked.
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024, RecursionLimit = 512 };
    // A second X click within this time after posting close_request is ignored.
    private static readonly TimeSpan CloseFallbackGrace = TimeSpan.FromSeconds(3);

    private static bool MessageBool(System.Collections.Generic.IDictionary<string, object> message, string key)
    {
        object value;
        if (message == null || !message.TryGetValue(key, out value) || value == null) return false;
        if (value is bool) return (bool)value;
        bool parsed;
        return bool.TryParse(Convert.ToString(value), out parsed) && parsed;
    }

    private static string SafeInitialDir(string candidate)
    {
        if (String.IsNullOrWhiteSpace(candidate)) return "";
        if (Directory.Exists(candidate)) return candidate;
        try
        {
            string parentDir = Path.GetDirectoryName(candidate);
            if (!String.IsNullOrWhiteSpace(parentDir) && Directory.Exists(parentDir)) return parentDir;
        }
        catch { }
        return "";
    }

    private static string PickOpenFile(IWin32Window owner, string title, string filter, string initialDir)
    {
        using (var dialog = new OpenFileDialog { Title = title, Filter = filter, CheckFileExists = true, InitialDirectory = initialDir ?? "" })
            return dialog.ShowDialog(owner) == DialogResult.OK ? dialog.FileName : null;
    }

    private static string PickSaveFile(IWin32Window owner, string title, string filter, string defaultExt, string initialDir, string initialFile)
    {
        using (var dialog = new SaveFileDialog
        {
            Title = title, Filter = filter, DefaultExt = defaultExt, AddExtension = true, OverwritePrompt = true,
            InitialDirectory = initialDir ?? "", FileName = initialFile ?? "",
        })
            return dialog.ShowDialog(owner) == DialogResult.OK ? dialog.FileName : null;
    }

    private static string PickFolder(IWin32Window owner, string description, string initialDir)
    {
        using (var dialog = new FolderBrowserDialog { Description = description, ShowNewFolderButton = true, SelectedPath = initialDir ?? "" })
            return dialog.ShowDialog(owner) == DialogResult.OK ? dialog.SelectedPath : null;
    }

    private static bool IsEditorDocument(string editorDocument, string candidate)
    {
        // Match the full launch URL (including its query); only fragments can vary.
        return candidate != null
            && (candidate.Length == editorDocument.Length
                || (candidate.Length > editorDocument.Length && candidate[editorDocument.Length] == '#'))
            && candidate.StartsWith(editorDocument, StringComparison.Ordinal);
    }

    private static string MessageString(System.Collections.Generic.IDictionary<string, object> message, string key)
    {
        object value;
        return message != null && message.TryGetValue(key, out value) && value != null ? Convert.ToString(value) : "";
    }

    private static System.Collections.Generic.IDictionary<string, object> MessageObject(
        System.Collections.Generic.IDictionary<string, object> message, string key)
    {
        object value;
        return message != null && message.TryGetValue(key, out value)
            ? value as System.Collections.Generic.IDictionary<string, object> : null;
    }

    // Payload keys that only this host adds after its own file dialog. A command
    // from the page (or a script injected into it) must not pick a file path for the
    // user, so page-supplied values are dropped before the host decides on a dialog.
    private static bool RemoveHostOnlyKeys(System.Collections.Generic.IDictionary<string, object> payload)
    {
        if (payload == null) return false;
        var keys = new List<string>();
        foreach (var key in payload.Keys)
            if (key.StartsWith("_picked_", StringComparison.Ordinal)) keys.Add(key);
        foreach (var key in keys) payload.Remove(key);
        return keys.Count > 0;
    }

    private static System.Collections.Generic.IDictionary<string, object> ParseMessage(string json)
    {
        try { return Json.DeserializeObject(json) as System.Collections.Generic.IDictionary<string, object>; }
        catch { return null; }
    }

    private static IEnumerable<IDictionary<string, object>> HostControls(string json)
    {
        var envelope = ParseMessage(json);
        object raw;
        if (envelope == null || !envelope.TryGetValue("messages", out raw)) yield break;
        var messages = raw as object[];
        if (messages == null) yield break;
        foreach (var item in messages)
        {
            var message = item as IDictionary<string, object>;
            if (MessageString(message, "type") == "host_control") yield return message;
        }
    }

    // The host owns the foreground, and input during compilation can revoke
    // a grant made at click time. Activate the visible window once, from here.
    private static async Task FocusSimulatorAsync(Form editor, int pid)
    {
        try
        {
            using (var simulator = Process.GetProcessById(pid))
            {
                if (!String.Equals(simulator.ProcessName, "ui_lvgl_simulator", StringComparison.OrdinalIgnoreCase)) return;
                var startup = Stopwatch.StartNew();
                while (!editor.IsDisposed && GetForegroundWindow() == editor.Handle
                       && !simulator.HasExited && startup.ElapsedMilliseconds < 10000)
                {
                    simulator.Refresh();
                    var window = simulator.MainWindowHandle;
                    if (window != IntPtr.Zero)
                    {
                        SetForegroundWindow(window);
                        return;
                    }
                    await Task.Delay(40);
                }
            }
        }
        catch (ArgumentException) { /* Stopped before the launch message arrived. */ }
        catch (InvalidOperationException) { /* Exited while resolving its main window. */ }
        catch (System.ComponentModel.Win32Exception) { /* The process is no longer accessible. */ }
    }

    [DllImport("user32.dll")]
    private static extern IntPtr SetParent(IntPtr hWndChild, IntPtr hWndNewParent);

    [DllImport("user32.dll")]
    private static extern bool MoveWindow(IntPtr hWnd, int X, int Y, int nWidth, int nHeight, bool bRepaint);

    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr GetStdHandle(int nStdHandle);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetHandleInformation(IntPtr hObject, uint dwMask, uint dwFlags);

    private static void DisableStdioInheritance()
    {
        const int STD_INPUT_HANDLE = -10;
        const int STD_OUTPUT_HANDLE = -11;
        const uint HANDLE_FLAG_INHERIT = 1;
        try
        {
            SetHandleInformation(GetStdHandle(STD_INPUT_HANDLE), HANDLE_FLAG_INHERIT, 0);
            SetHandleInformation(GetStdHandle(STD_OUTPUT_HANDLE), HANDLE_FLAG_INHERIT, 0);
        }
        catch { }
    }

    private static void SetTitleBarTheme(IntPtr window, bool dark)
    {
        const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
        int enabled = dark ? 1 : 0;
        // Older Windows versions simply reject the unsupported attribute.
        DwmSetWindowAttribute(window, DWMWA_USE_IMMERSIVE_DARK_MODE, ref enabled, sizeof(int));
    }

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
        string url = null;
        string browserFolder = null;
        string userData = null;
        string automationScenario = null;
        string automationResult = null;
        string automationScreenshots = null;
        int automationTimeoutMs = 180000;
        string bridgeToken = null;
        bool stdioBridge = false;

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
            else if (arg == "--automation-scenario" && i + 1 < args.Length)
                automationScenario = args[++i];
            else if (arg.StartsWith("--automation-scenario=", StringComparison.Ordinal))
                automationScenario = arg.Substring(22);
            else if (arg == "--automation-result" && i + 1 < args.Length)
                automationResult = args[++i];
            else if (arg.StartsWith("--automation-result=", StringComparison.Ordinal))
                automationResult = arg.Substring(20);
            else if (arg == "--automation-screenshots" && i + 1 < args.Length)
                automationScreenshots = args[++i];
            else if (arg.StartsWith("--automation-screenshots=", StringComparison.Ordinal))
                automationScreenshots = arg.Substring(25);
            else if (arg == "--automation-timeout-ms" && i + 1 < args.Length)
                int.TryParse(args[++i], out automationTimeoutMs);
            else if (arg.StartsWith("--automation-timeout-ms=", StringComparison.Ordinal))
                int.TryParse(arg.Substring(24), out automationTimeoutMs);
            else if (arg == "--bridge-token" && i + 1 < args.Length)
                bridgeToken = args[++i];
            else if (arg.StartsWith("--bridge-token=", StringComparison.Ordinal))
                bridgeToken = arg.Substring(15);
            else if (arg == "--stdio-bridge")
                stdioBridge = true;
        }
        bool automation = !String.IsNullOrWhiteSpace(automationScenario)
            || !String.IsNullOrWhiteSpace(automationResult);
        if (automation && (String.IsNullOrWhiteSpace(automationScenario) || String.IsNullOrWhiteSpace(automationResult)))
        {
            MessageBox.Show("自动化模式需要 --automation-scenario 和 --automation-result", "Instant Canvas Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        Uri editorUri;
        if (!Uri.TryCreate(url, UriKind.Absolute, out editorUri) || editorUri.Scheme != Uri.UriSchemeHttp
            || editorUri.Host != "127.0.0.1" || editorUri.UserInfo.Length != 0)
        {
            var error = new ArgumentException("编辑器地址必须是 127.0.0.1 上的 HTTP URL。");
            if (automation) WriteAutomationFailure(automationResult, error);
            else MessageBox.Show(error.Message, "Instant Canvas Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        string editorDocument = editorUri.GetLeftPart(UriPartial.Query);
        if (String.IsNullOrWhiteSpace(bridgeToken))
        {
            var error = new ArgumentException("缺少本机控制通道令牌。");
            if (automation) WriteAutomationFailure(automationResult, error);
            else MessageBox.Show(error.Message, "Instant Canvas Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        automationTimeoutMs = Math.Max(1000, automationTimeoutMs);
        if (automation) AutomationTrace(automationResult, "host started");

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        var form = new Form
        {
            FormBorderStyle = parent == IntPtr.Zero ? FormBorderStyle.Sizable : FormBorderStyle.None,
            ShowInTaskbar = parent == IntPtr.Zero,
            // Minimizing a visual acceptance run suspends WebView2 animation
            // frames, even though command acknowledgements keep arriving.
            MinimizeBox = !automation,
            StartPosition = FormStartPosition.CenterScreen,
            Location = new Point(0, 0),
            Size = new Size(1440, 900),
            MinimumSize = new Size(960, 640),
            BackColor = Color.FromArgb(22, 24, 29),
            Text = automation ? "LVGL GUI Automation" : "LVGL GUI",
        };

        if (parent == IntPtr.Zero)
            form.HandleCreated += (sender, e) => SetTitleBarTheme(form.Handle, true);
        var web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = form.BackColor };
        form.Controls.Add(web);

        bool allowClose = false;
        int closeRequestSeq = 0;
        bool closePromptPending = false;
        // When the pending close_request was posted. The page answers it within
        // moments, or shows its own save prompt. A later X click while it is still
        // pending offers the native exit, so a hung page or kernel never traps the window.
        var closePromptClock = new Stopwatch();
        bool closeFallbackOpen = false;
        bool automationStarted = false;
        Action startAutomation = null;
        System.Threading.Timer automationFallback = null;
        CoreWebView2 core = null;
        // Never close underneath the exit prompt below: it closes the window itself
        // once it returns and finds allowClose set.
        Action closeWindow = () =>
        {
            if (!form.IsDisposed && !closeFallbackOpen) form.Close();
        };
        // Exit without the editor's confirmation. The kernel then writes the recovery
        // draft on shutdown and keeps it while the document has unsaved changes.
        Action exitKeepingDrafts = () =>
        {
            allowClose = true;
            closePromptPending = false;
            form.BeginInvoke(closeWindow);
        };

        form.FormClosing += (sender, e) =>
        {
            if (allowClose || parent != IntPtr.Zero)
                return;
            e.Cancel = true;
            if (closePromptPending)
            {
                // A quick second click is ignored; after the grace period the user may
                // leave even if the page or the kernel never answers the close request.
                if (closeFallbackOpen || closePromptClock.Elapsed < CloseFallbackGrace)
                    return;
                closeFallbackOpen = true;
                DialogResult waited;
                try
                {
                    waited = MessageBox.Show(
                        form,
                        "编辑器尚未完成关闭确认（可能正在询问是否保存，也可能已停止响应）。\n\n是否保留恢复草稿并直接退出？选择“否”返回编辑器。",
                        "退出确认",
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Warning,
                        MessageBoxDefaultButton.Button2);
                }
                finally
                {
                    closeFallbackOpen = false;
                }
                // The editor may have allowed the close (or exited) while the prompt was open.
                if (waited == DialogResult.Yes || allowClose)
                {
                    if (!allowClose) AutomationTrace(automationResult, "close request unanswered; exiting with recovery drafts");
                    exitKeepingDrafts();
                }
                return;
            }
            try
            {
                if (core != null && IsEditorDocument(editorDocument, core.Source))
                {
                    closePromptPending = true;
                    closePromptClock.Restart();
                    int requestId = ++closeRequestSeq;
                    string payload = "{\"messages\":[{\"type\":\"host_event\",\"name\":\"close_request\",\"request_id\":\"" + requestId + "\"}]}";
                    core.PostWebMessageAsJson(payload);
                    return;
                }
            }
            catch { /* The editor document cannot answer; use the native fallback. */ }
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
                    new CoreWebView2EnvironmentOptions
                    {
                        // Keep GPU compositing, but rasterize UI tiles on CPU. On a cold
                        // profile, compiling the first selection's shaders can block
                        // the compositor for hundreds of milliseconds after UI updates.
                        // Limit each V8 young-generation semi-space to 4 MiB for
                        // temporary preview data. Keep normal old-generation growth
                        // for large projects and latency-sensitive tree clicks.
                        AdditionalBrowserArguments = "--disable-gpu-rasterization --js-flags=--max-semi-space-size=4"
                    });
                await web.EnsureCoreWebView2Async(env);
                core = web.CoreWebView2;
                if (core == null) throw new InvalidOperationException("WebView2 core initialization returned null");
                if (automation) AutomationTrace(automationResult, "WebView2 core ready");
                core.Settings.AreDefaultContextMenusEnabled = false;
                core.Settings.AreDevToolsEnabled = false;
                core.Settings.IsStatusBarEnabled = false;
                core.NavigationStarting += (navSender, navArgs) =>
                {
                    if (IsEditorDocument(editorDocument, navArgs.Uri)) return;
                    navArgs.Cancel = true;
                    AutomationTrace(automationResult, "navigation blocked outside editor document");
                };
                core.NewWindowRequested += (windowSender, windowArgs) =>
                {
                    windowArgs.Handled = true;
                    AutomationTrace(automationResult, "new window blocked");
                };
                bool processFailurePrompt = false;
                var unresponsiveQuiet = new Stopwatch();
                core.ProcessFailed += (failedSender, failedArgs) =>
                {
                    var kind = failedArgs.ProcessFailedKind;
                    AutomationTrace(automationResult, "WebView2 process failed: " + kind);
                    // GPU, utility and sub-frame processes are restarted by WebView2. Only
                    // the editor page's renderer or the browser itself leave the window
                    // without anyone to answer a close request.
                    bool browserExited = kind == CoreWebView2ProcessFailedKind.BrowserProcessExited;
                    bool unresponsive = kind == CoreWebView2ProcessFailedKind.RenderProcessUnresponsive;
                    if (!browserExited && !unresponsive && kind != CoreWebView2ProcessFailedKind.RenderProcessExited)
                        return;
                    closePromptPending = false;
                    if (automation || allowClose || processFailurePrompt
                        || (unresponsive && unresponsiveQuiet.IsRunning && unresponsiveQuiet.Elapsed < TimeSpan.FromSeconds(30)))
                        return;
                    processFailurePrompt = true;
                    Action ask = () =>
                    {
                        try
                        {
                            if (allowClose || form.IsDisposed) return;
                            if (browserExited)
                            {
                                MessageBox.Show(form,
                                    "WebView2 浏览器进程已退出，编辑器页面无法继续使用，窗口将关闭。\n最近的修改如已写入恢复草稿，下次启动时可以恢复。",
                                    "LVGL GUI", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                                exitKeepingDrafts();
                                return;
                            }
                            var choice = MessageBox.Show(form,
                                (unresponsive ? "编辑器页面没有响应。" : "编辑器页面意外退出。")
                                + "\n\n是：重新加载编辑器页面\n否：保留恢复草稿并退出"
                                + (unresponsive ? "\n取消：继续等待" : ""),
                                "LVGL GUI",
                                unresponsive ? MessageBoxButtons.YesNoCancel : MessageBoxButtons.YesNo,
                                MessageBoxIcon.Warning);
                            if (allowClose || form.IsDisposed) return;
                            if (choice == DialogResult.No)
                            {
                                exitKeepingDrafts();
                            }
                            else if (choice == DialogResult.Yes)
                            {
                                // The document lives in the kernel: the reloaded page
                                // sends "ready" and receives the full state again.
                                try { core.Reload(); }
                                catch (Exception ex)
                                {
                                    AutomationTrace(automationResult, "reload after process failure failed: " + ex);
                                    MessageBox.Show(form, "无法重新加载编辑器页面，窗口将关闭。\n最近的修改如已写入恢复草稿，下次启动时可以恢复。",
                                        "LVGL GUI", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                                    exitKeepingDrafts();
                                }
                            }
                            else
                            {
                                unresponsiveQuiet.Restart();  // "继续等待": do not ask again for a while
                            }
                        }
                        finally
                        {
                            processFailurePrompt = false;
                        }
                    };
                    // Never show a modal dialog inside a WebView2 callback.
                    try { form.BeginInvoke(ask); }
                    catch { processFailurePrompt = false; }
                };
                var bridgeBase = editorUri.GetLeftPart(UriPartial.Authority) + "/";
                // Do not send the loopback credential to a redirect target or proxy.
                var bridgeClient = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false })
                    { BaseAddress = new Uri(bridgeBase), Timeout = TimeSpan.FromSeconds(30) };
                bridgeClient.DefaultRequestHeaders.Add("X-Bridge-Token", bridgeToken);
                StreamReader stdioIn = null;
                StreamWriter stdioOut = null;
                if (stdioBridge)
                {
                    DisableStdioInheritance();
                    var utf8NoBom = new UTF8Encoding(false);
                    stdioIn = new StreamReader(Console.OpenStandardInput(), utf8NoBom);
                    stdioOut = new StreamWriter(Console.OpenStandardOutput(), utf8NoBom) { AutoFlush = true };
                    Console.SetOut(TextWriter.Null);
                }
                var bridgeCancel = new System.Threading.CancellationTokenSource();
                var automationCompletion = new TaskCompletionSource<string>();
                // Answer a command whose message could not reach the editor kernel,
                // so its caller is not left waiting. Safe to call from any thread.
                Action<string, string> reportTransportFailure = (commandName, requestId) =>
                {
                    if (String.IsNullOrEmpty(requestId)) return;
                    try
                    {
                        form.BeginInvoke(new Action(() =>
                        {
                            if (web.IsDisposed || bridgeCancel.IsCancellationRequested
                                || !IsEditorDocument(editorDocument, core.Source)) return;
                            core.PostWebMessageAsJson(Json.Serialize(new
                            {
                                messages = new object[] { new { type = "command_result", result = new {
                                    command = commandName, request_id = requestId, ok = false,
                                    error = "与编辑器内核通信失败，操作结果未知。请检查当前状态后再决定是否重试。",
                                    transport_error = true,
                                } } },
                            }));
                        }));
                    }
                    catch { /* The form is closing. */ }
                };
                // The pipe is written by one background thread. Writing it on the UI
                // thread would freeze the window whenever the kernel is busy and the
                // pipe buffer is full.
                BlockingCollection<string[]> stdioQueue = null;
                bool stdioBroken = false;
                if (stdioBridge && stdioOut != null)
                {
                    stdioQueue = new BlockingCollection<string[]>();
                    var pipeWriter = stdioOut;
                    var queued = stdioQueue;
                    var writerThread = new System.Threading.Thread(() =>
                    {
                        try
                        {
                            foreach (var item in queued.GetConsumingEnumerable())
                            {
                                if (stdioBroken)
                                {
                                    reportTransportFailure(item[1], item[2]);
                                    continue;
                                }
                                try { pipeWriter.WriteLine(item[0]); }
                                catch (Exception ex)
                                {
                                    stdioBroken = true;
                                    AutomationTrace(automationResult, "stdio write failed: " + ex);
                                    reportTransportFailure(item[1], item[2]);
                                }
                            }
                        }
                        catch (InvalidOperationException) { /* Completed while closing. */ }
                    }) { IsBackground = true, Name = "stdio-writer" };
                    writerThread.Start();
                }
                // A generate command follows the native folder picker, and a
                // takeover retry must use exactly the same approved directory.
                string selectedOutputFolder = null;
                core.WebMessageReceived += async (source, message) =>
                {
                    try
                    {
                        if (!IsEditorDocument(editorDocument, message.Source))
                        {
                            AutomationTrace(automationResult, "web message rejected from non-editor source");
                            return;
                        }
                        if (!IsEditorDocument(editorDocument, core.Source)) return;
                        var json = message.WebMessageAsJson;
                        var parsed = ParseMessage(json);
                        if (parsed == null)
                        {
                            // Forwarding it unread would skip the checks below.
                            AutomationTrace(automationResult, "unreadable web message dropped");
                            return;
                        }
                        var messageType = MessageString(parsed, "type");
                        var messageName = MessageString(parsed, "name");
                        if (messageType == "host_control" && messageName == "workspace_theme")
                        {
                            bool dark = MessageString(parsed, "theme") != "light";
                            form.BackColor = dark ? Color.FromArgb(22, 24, 29) : Color.White;
                            web.DefaultBackgroundColor = form.BackColor;
                            if (parent == IntPtr.Zero) SetTitleBarTheme(form.Handle, dark);
                            return;
                        }
                        if (automation && messageType == "automation_result")
                        {
                            string result = ExtractAutomationResult(json);
                            if (!String.IsNullOrWhiteSpace(result)) automationCompletion.TrySetResult(result);
                            return;
                        }
                        if (automation && messageType == "automation_started")
                        {
                            AutomationTrace(automationResult, "browser accepted automation message");
                            return;
                        }
                        if (automation && messageType == "automation_progress")
                        {
                            AutomationTrace(automationResult, "browser progress: " + json);
                            return;
                        }
                        if (automation && messageType == "ready")
                            AutomationTrace(automationResult, "browser bridge ready");
                        if (automation && messageType == "command")
                            AutomationTrace(automationResult, "browser command: " + json);
                        if (messageType == "command")
                        {
                            // The kernel reads the top level when the payload is missing or
                            // empty, so page keys are dropped there as well.
                            bool dropped = RemoveHostOnlyKeys(parsed);
                            if (RemoveHostOnlyKeys(MessageObject(parsed, "payload"))) dropped = true;
                            var data = MessageObject(parsed, "payload");
                            if (messageName == "generate" || messageName == "regenerate_last")
                            {
                                string folder = MessageString(data, "folder");
                                if (messageName == "generate" && !String.IsNullOrWhiteSpace(folder)
                                    && (automation || String.Equals(folder, selectedOutputFolder, StringComparison.Ordinal)))
                                    data["_picked_output_folder"] = folder;
                                if (data != null) data.Remove("folder");
                                parsed.Remove("folder");
                                json = Json.Serialize(parsed);
                            }
                            else if (messageName == "open_text" || messageName == "open_file")
                            {
                                if (data != null && messageName == "open_text") data.Remove("path");
                                parsed.Remove("path");
                                json = Json.Serialize(parsed);
                            }
                            if (dropped)
                            {
                                AutomationTrace(automationResult, "page-supplied _picked_* keys dropped: " + messageName);
                                json = Json.Serialize(parsed);
                            }
                        }
                        if (messageType == "host_control" && messageName == "close_cancelled" && closePromptPending
                            && MessageString(parsed, "request_id") == closeRequestSeq.ToString())
                        {
                            closePromptPending = false;
                            return;
                        }
                        if (messageType == "command" && messageName == "pick_output_folder")
                        {
                            object rawPayload;
                            var commandPayload = parsed != null && parsed.TryGetValue("payload", out rawPayload)
                                ? rawPayload as System.Collections.Generic.IDictionary<string, object>
                                : null;
                            string requestId = MessageString(commandPayload, "request_id");
                            string initialFolder = MessageString(commandPayload, "initial_folder");
                            string selectedFolder = null;
                            using (var dialog = new FolderBrowserDialog
                            {
                                Description = "选择 LVGL 生成文件的存放目录",
                                ShowNewFolderButton = true,
                                SelectedPath = Directory.Exists(initialFolder)
                                    ? initialFolder
                                    : (!String.IsNullOrWhiteSpace(initialFolder) && Directory.Exists(Path.GetDirectoryName(initialFolder))
                                        ? Path.GetDirectoryName(initialFolder)
                                        : ""),
                            })
                            {
                                if (dialog.ShowDialog(form) == DialogResult.OK)
                                    selectedFolder = dialog.SelectedPath;
                            }
                            if (web.IsDisposed || !IsEditorDocument(editorDocument, core.Source)) return;
                            selectedOutputFolder = selectedFolder;
                            var pickerResult = new
                            {
                                messages = new object[]
                                {
                                    new
                                    {
                                        type = "command_result",
                                        result = new
                                        {
                                            command = "pick_output_folder",
                                            request_id = requestId,
                                            ok = !String.IsNullOrWhiteSpace(selectedFolder),
                                            cancelled = String.IsNullOrWhiteSpace(selectedFolder),
                                            folder = selectedFolder,
                                        },
                                    },
                                },
                            };
                            core.PostWebMessageAsJson(Json.Serialize(pickerResult));
                            return;
                        }
                        if (messageType == "command" && messageName == "open_file")
                        {
                            var commandPayload = MessageObject(parsed, "payload");
                            // Only the host's automation runner supplies a path
                            // without interacting with this native dialog.
                            string existingPath = automation ? MessageString(commandPayload, "path") : "";
                            if (!String.IsNullOrWhiteSpace(existingPath))
                            {
                                commandPayload["_picked_open_path"] = existingPath;
                                commandPayload.Remove("path");
                                json = Json.Serialize(parsed);
                            }
                            else
                            {
                                string requestId = MessageString(commandPayload, "request_id");
                                string initialDir = SafeInitialDir(MessageString(commandPayload, "initial_dir"));
                                string selectedFile = null;
                                using (var dialog = new OpenFileDialog
                                {
                                    Title = "打开 DSL",
                                    Filter = "JSON 工程 (*.json)|*.json|所有文件 (*.*)|*.*",
                                    CheckFileExists = true,
                                    InitialDirectory = initialDir,
                                })
                                {
                                    if (dialog.ShowDialog(form) == DialogResult.OK)
                                        selectedFile = dialog.FileName;
                                }
                                if (web.IsDisposed || !IsEditorDocument(editorDocument, core.Source)) return;
                                if (String.IsNullOrWhiteSpace(selectedFile))
                                {
                                    core.PostWebMessageAsJson(Json.Serialize(new
                                    {
                                        messages = new object[] { new { type = "command_result", result = new {
                                            command = "open_file", request_id = requestId, ok = false, cancelled = true,
                                        } } },
                                    }));
                                    return;
                                }
                                if (commandPayload == null)
                                {
                                    commandPayload = new Dictionary<string, object>();
                                    parsed["payload"] = commandPayload;
                                }
                                commandPayload["_picked_open_path"] = selectedFile;
                                commandPayload.Remove("path");
                                json = Json.Serialize(parsed);
                            }
                        }
                        else if (messageType == "command" && (messageName == "save_as" || messageName == "save"))
                        {
                            var commandPayload = MessageObject(parsed, "payload");
                            string pickedSave = MessageString(commandPayload, "_picked_save_path");
                            bool needDialog = messageName == "save_as" || MessageBool(commandPayload, "need_file_dialog");
                            if (needDialog && String.IsNullOrWhiteSpace(pickedSave))
                            {
                                string requestId = MessageString(commandPayload, "request_id");
                                string initialDir = SafeInitialDir(MessageString(commandPayload, "initial_dir"));
                                string initialFile = MessageString(commandPayload, "initial_file");
                                if (String.IsNullOrWhiteSpace(initialFile)) initialFile = "project.json";
                                string selectedFile = null;
                                using (var dialog = new SaveFileDialog
                                {
                                    Title = messageName == "save_as" ? "另存为" : "保存 DSL",
                                    Filter = "JSON 工程 (*.json)|*.json|所有文件 (*.*)|*.*",
                                    DefaultExt = "json",
                                    AddExtension = true,
                                    OverwritePrompt = true,
                                    InitialDirectory = initialDir,
                                    FileName = initialFile,
                                })
                                {
                                    if (dialog.ShowDialog(form) == DialogResult.OK)
                                        selectedFile = dialog.FileName;
                                }
                                if (web.IsDisposed || !IsEditorDocument(editorDocument, core.Source)) return;
                                if (String.IsNullOrWhiteSpace(selectedFile))
                                {
                                    core.PostWebMessageAsJson(Json.Serialize(new
                                    {
                                        messages = new object[] { new { type = "command_result", result = new {
                                            command = messageName, request_id = requestId, ok = false, cancelled = true,
                                        } } },
                                    }));
                                    return;
                                }
                                if (commandPayload == null)
                                {
                                    commandPayload = new Dictionary<string, object>();
                                    parsed["payload"] = commandPayload;
                                }
                                commandPayload["_picked_save_path"] = selectedFile;
                                json = Json.Serialize(parsed);
                            }
                        }
                        else if (messageType == "command")
                        {
                            // The remaining file pickers also run here, owned by this window,
                            // so the kernel never blocks on a dialog while holding its lock.
                            var commandPayload = MessageObject(parsed, "payload");
                            string initialDir = SafeInitialDir(MessageString(commandPayload, "initial_dir"));
                            var picked = new Dictionary<string, object>();
                            bool needsDialog = true;
                            if (messageName == "pick_firmware_target")
                            {
                                string chosen = PickFolder(form, "选择固件工程中独立的 LVGL UI 目录", initialDir);
                                if (chosen != null) picked["_picked_firmware_target"] = chosen;
                            }
                            else if (messageName == "pick_firmware_receipt")
                            {
                                string chosen = PickOpenFile(form, "选择上次复制包的交付清单",
                                    "固件交付清单 (firmware-delivery.json)|firmware-delivery.json", initialDir);
                                if (chosen != null) picked["_picked_firmware_receipt"] = chosen;
                            }
                            else if (messageName == "pack_project" && String.IsNullOrWhiteSpace(MessageString(commandPayload, "_picked_archive_dst")))
                            {
                                string initialFile = MessageString(commandPayload, "initial_file");
                                string chosen = PickSaveFile(form, "导出工程包", "LVGL 工程包 (*.lvglproj.zip)|*.lvglproj.zip|所有文件 (*.*)|*.*",
                                    "lvglproj.zip", initialDir, String.IsNullOrWhiteSpace(initialFile) ? "project.lvglproj.zip" : initialFile);
                                if (chosen != null) picked["_picked_archive_dst"] = chosen;
                            }
                            else if (messageName == "unpack_project" && String.IsNullOrWhiteSpace(MessageString(commandPayload, "_picked_archive_src")))
                            {
                                string archivePath = PickOpenFile(form, "导入工程包", "LVGL 工程包 (*.lvglproj.zip)|*.lvglproj.zip", initialDir);
                                string extractDir = archivePath == null ? null : PickFolder(form, "选择展开工程的目录", initialDir);
                                if (archivePath != null && extractDir != null)
                                {
                                    picked["_picked_archive_src"] = archivePath;
                                    picked["_picked_archive_dest"] = extractDir;
                                }
                            }
                            else if (messageName == "install_native_sdk" && String.IsNullOrWhiteSpace(MessageString(commandPayload, "unverified_token")))
                            {
                                // A token is the kernel's grant for the archive picked here
                                // before; only a first attempt asks for a file.
                                string chosen = PickOpenFile(form, "选择 Native SDK 离线包", "Native SDK 离线包 (*.zip)|*.zip", initialDir);
                                if (chosen != null) picked["_picked_sdk_archive"] = chosen;
                            }
                            else if (messageName == "import_video" && String.IsNullOrWhiteSpace(MessageString(commandPayload, "_picked_video")))
                            {
                                string chosen = PickOpenFile(form, "选择 MP4 视频", "MP4 视频 (*.mp4)|*.mp4", initialDir);
                                if (chosen != null) picked["_picked_video"] = chosen;
                            }
                            else if ((messageName == "add_project_font"
                                      || (messageName == "set_asset_settings" && MessageBool(commandPayload, "import_font")))
                                     && String.IsNullOrWhiteSpace(MessageString(commandPayload, "_picked_font")))
                            {
                                string chosen = PickOpenFile(form, messageName == "add_project_font" ? "添加工程字体" : "导入项目字体",
                                    "TrueType / OpenType (*.ttf;*.otf)|*.ttf;*.otf", initialDir);
                                if (chosen != null) picked["_picked_font"] = chosen;
                            }
                            else
                            {
                                needsDialog = false;
                            }
                            if (needsDialog)
                            {
                                if (web.IsDisposed || !IsEditorDocument(editorDocument, core.Source)) return;
                                if (picked.Count == 0)
                                {
                                    core.PostWebMessageAsJson(Json.Serialize(new
                                    {
                                        messages = new object[] { new { type = "command_result", result = new {
                                            command = messageName, request_id = MessageString(commandPayload, "request_id"),
                                            ok = false, cancelled = true,
                                        } } },
                                    }));
                                    return;
                                }
                                if (commandPayload == null)
                                {
                                    commandPayload = new Dictionary<string, object>();
                                    parsed["payload"] = commandPayload;
                                }
                                foreach (var pair in picked) commandPayload[pair.Key] = pair.Value;
                                json = Json.Serialize(parsed);
                            }
                        }
                        // Never retry a command: a response failure does not
                        // prove that a save or edit was not already applied.
                        try
                        {
                            if (stdioBridge && stdioQueue != null)
                            {
                                string line = json.Replace("\r", "").Replace("\n", "");
                                string pendingId = messageType == "command"
                                    ? MessageString(MessageObject(parsed, "payload"), "request_id") : null;
                                if (stdioBroken) reportTransportFailure(messageName, pendingId);
                                else stdioQueue.Add(new[] { line, messageName, pendingId });
                            }
                            else
                            {
                                using (var body = new StringContent(json, Encoding.UTF8, "application/json"))
                                using (var response = await bridgeClient.PostAsync("api/push", body, bridgeCancel.Token))
                                    response.EnsureSuccessStatusCode();
                            }
                        }
                        catch (Exception ex)
                        {
                            if (web.IsDisposed || bridgeCancel.IsCancellationRequested) return;
                            var requestId = MessageString(MessageObject(parsed, "payload"), "request_id");
                            AutomationTrace(automationResult, "relay POST failed: " + messageType + " " + messageName
                                + " " + requestId + " " + ex);
                            if (messageType != "command" || String.IsNullOrEmpty(requestId)
                                || !IsEditorDocument(editorDocument, core.Source)) return;
                            core.PostWebMessageAsJson(Json.Serialize(new
                            {
                                messages = new object[] { new { type = "command_result", result = new {
                                    command = messageName, request_id = requestId, ok = false,
                                    error = "与编辑器内核通信失败，操作结果未知。请检查当前状态后再决定是否重试。",
                                    transport_error = true,
                                } } },
                            }));
                        }
                    }
                    catch (Exception ex) { AutomationTrace(automationResult, "host message failed: " + ex); }
                };
                form.FormClosed += (closedSender, closedArgs) =>
                {
                    if (automationFallback != null) automationFallback.Dispose();
                    if (stdioQueue != null) stdioQueue.CompleteAdding();
                    bridgeCancel.Cancel();
                    bridgeClient.Dispose();
                    bridgeCancel.Dispose();
                };
                startAutomation = () =>
                {
                    if (!automation || automationStarted) return;
                    automationStarted = true;
                    if (automationFallback != null) automationFallback.Dispose();
                    AutomationTrace(automationResult, "DOM content loaded; automation requested");
                    var automationTask = RunAutomationAsync(
                        core,
                        editorDocument,
                        web,
                        form,
                        automationScenario,
                        automationResult,
                        automationScreenshots,
                        automationTimeoutMs,
                        automationCompletion.Task,
                        () =>
                        {
                            allowClose = true;
                            closePromptPending = false;
                        });
                };
                core.DOMContentLoaded += (domSender, domArgs) =>
                {
                    // Posting an automation message directly from the DOM
                    // callback can re-enter the WebView COM callback. Queue
                    // it on the WinForms loop so the initial bridge exchange
                    // has unwound before the scenario begins.
                    try { form.BeginInvoke(new Action(startAutomation)); }
                    catch { /* Form is closing; the watchdog handles it. */ }
                };
                bool relayStarted = false;
                core.NavigationCompleted += (navSender, navArgs) =>
                {
                    if (relayStarted) return;
                    if (automation) AutomationTrace(automationResult, "navigation completed: " + navArgs.IsSuccess);
                    if (!navArgs.IsSuccess || !IsEditorDocument(editorDocument, core.Source)) return;
                    relayStarted = true;
                    Action<string> handleAllowClose = requestId =>
                    {
                        if (!closePromptPending || requestId != closeRequestSeq.ToString()) return;
                        allowClose = true;
                        closePromptPending = false;
                        form.BeginInvoke(closeWindow);
                    };
                    Action<int> handleShowSim = async pid => await FocusSimulatorAsync(form, pid);
                    // The kernel's output ended without an allowed close: it exited or
                    // crashed. Without it every click fails, so say so and close.
                    Action handleKernelExit = () =>
                    {
                        try
                        {
                            form.BeginInvoke(new Action(() =>
                            {
                                if (allowClose || form.IsDisposed) return;
                                allowClose = true;
                                closePromptPending = false;
                                if (automation)
                                    AutomationTrace(automationResult, "editor kernel exited");
                                else
                                    MessageBox.Show(form,
                                        "编辑器内核已退出，窗口将关闭。\n最近的修改如已写入恢复草稿，下次启动时可以恢复。",
                                        "LVGL GUI", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                                closeWindow();
                            }));
                        }
                        catch { /* The form is already closing. */ }
                    };
                    var relayTask = (stdioBridge && stdioIn != null)
                        ? RelayStdioOutboundAsync(core, editorDocument, web, stdioIn, bridgeCancel.Token, automationResult, handleAllowClose, handleShowSim, handleKernelExit)
                        : RelayOutboundAsync(core, editorDocument, web, bridgeClient, bridgeCancel.Token, automationResult, handleAllowClose, handleShowSim);

                };
                core.Navigate(editorUri.AbsoluteUri);
                if (automation) AutomationTrace(automationResult, "navigation requested: " + editorDocument);
                if (automation)
                {
                    automationFallback = new System.Threading.Timer(_ =>
                    {
                        AutomationTrace(automationResult, "navigation watchdog elapsed");
                        try { form.BeginInvoke(new Action(() => startAutomation())); }
                        catch { /* Closing form; no report is needed twice. */ }
                    }, null, 15000, System.Threading.Timeout.Infinite);
                }
            }
            catch (Exception ex)
            {
                allowClose = true;
                if (automation)
                {
                    WriteAutomationFailure(automationResult, ex);
                    Application.Exit();
                    return;
                }
                MessageBox.Show(DescribeStartupFailure(ex), "Instant Canvas Host", MessageBoxButtons.OK, MessageBoxIcon.Error);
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

    private static void PostEditorEnvelope(CoreWebView2 core, string json)
    {
        // Large document loads can contain thousands of widget objects. Send
        // them as UTF-16 once and parse them in the receiving JS context.
        if (json.Length > 65536) core.PostWebMessageAsString(json);
        else core.PostWebMessageAsJson(json);
    }

    private static Task RelayStdioOutboundAsync(
        CoreWebView2 core,
        string editorDocument,
        WebView2 web,
        StreamReader stdioIn,
        System.Threading.CancellationToken cancel,
        string automationResult,
        Action<string> onAllowClose,
        Action<int> onShowSimulator,
        Action onKernelExit)
    {
        return Task.Run(() =>
        {
            while (!cancel.IsCancellationRequested)
            {
                string json;
                try
                {
                    json = stdioIn.ReadLine();
                }
                catch (Exception ex)
                {
                    if (!cancel.IsCancellationRequested)
                    {
                        AutomationTrace(automationResult, "stdio relay read failed: " + ex);
                        onKernelExit();
                    }
                    return;
                }
                if (json == null)
                {
                    if (!cancel.IsCancellationRequested) onKernelExit();
                    return;
                }
                if (String.IsNullOrWhiteSpace(json)) continue;
                if (cancel.IsCancellationRequested || web.IsDisposed) return;
                if (json.IndexOf("\"host_control\"", StringComparison.Ordinal) >= 0)
                {
                    foreach (var control in HostControls(json))
                    {
                        var name = MessageString(control, "name");
                        int pid;
                        if (name == "allow_close") onAllowClose(MessageString(control, "request_id"));
                        else if (name == "show_simulator" && int.TryParse(MessageString(control, "pid"), out pid) && pid > 0)
                            onShowSimulator(pid);
                    }
                }
                try
                {
                    web.BeginInvoke(new Action(() =>
                    {
                        if (!web.IsDisposed && IsEditorDocument(editorDocument, core.Source))
                            PostEditorEnvelope(core, json);
                    }));
                }
                catch (Exception ex)
                {
                    if (!cancel.IsCancellationRequested)
                        AutomationTrace(automationResult, "stdio relay dispatch failed: " + ex);
                    return;
                }
            }
        });
    }

    private static async Task RelayOutboundAsync(
        CoreWebView2 core,
        string editorDocument,
        WebView2 web,
        HttpClient client,
        System.Threading.CancellationToken cancel,
        string automationResult,
        Action<string> onAllowClose,
        Action<int> onShowSimulator)
    {
        while (!cancel.IsCancellationRequested)
        {
            bool retry = false;
            try
            {
                var json = await client.GetStringAsync("api/pull?wait=20");
                if (cancel.IsCancellationRequested || web.IsDisposed) return;
                // Ordinary scene/program envelopes need no interpretation by the native host.
                if (json.IndexOf("\"host_control\"", StringComparison.Ordinal) >= 0)
                {
                    foreach (var control in HostControls(json))
                    {
                        var name = MessageString(control, "name");
                        int pid;
                        if (name == "allow_close") onAllowClose(MessageString(control, "request_id"));
                        else if (name == "show_simulator" && int.TryParse(MessageString(control, "pid"), out pid) && pid > 0)
                            onShowSimulator(pid);
                    }
                }
                web.BeginInvoke(new Action(() =>
                {
                    if (!web.IsDisposed && IsEditorDocument(editorDocument, core.Source))
                        PostEditorEnvelope(core, json);
                }));
            }
            catch (Exception ex)
            {
                if (cancel.IsCancellationRequested) return;
                AutomationTrace(automationResult, "relay GET failed: " + ex);
                retry = true;
            }
            if (retry) await Task.Delay(150);
        }
    }

    private static async Task RunAutomationAsync(
        CoreWebView2 core,
        string editorDocument,
        WebView2 web,
        Form form,
        string scenarioPath,
        string resultPath,
        string screenshots,
        int timeoutMs,
        Task<string> browserResultTask,
        Action markAllowClose)
    {
        var started = Stopwatch.StartNew();
        long workingSetStart = Process.GetCurrentProcess().WorkingSet64;
        string browserResult = "null";
        string error = null;
        try
        {
            try
            {
                // Start through the normal WebView message channel.  This avoids
                // ExecuteScriptAsync's differing Promise serialization behavior
                // across Evergreen builds and uses the same transport as editor
                // commands in the release host.
                await Task.Delay(250);
                if (web.IsDisposed || !IsEditorDocument(editorDocument, core.Source))
                    throw new InvalidOperationException("The editor document is not available for automation.");
                AutomationTrace(resultPath, "automation message starting; formDisposed=" + form.IsDisposed + "; webDisposed=" + web.IsDisposed);
                string scenario = File.ReadAllText(scenarioPath, Encoding.UTF8);
                core.PostWebMessageAsJson("{\"type\":\"automation_start\",\"scenario\":" + scenario + "}");
                var completed = await Task.WhenAny(browserResultTask, Task.Delay(timeoutMs));
                if (completed != browserResultTask)
                    throw new TimeoutException("WebView2 automation timed out");
                browserResult = await browserResultTask;
                if (String.IsNullOrWhiteSpace(browserResult)) throw new InvalidOperationException("Browser automation returned no result");
                if (browserResult.IndexOf("\"ok\":false", StringComparison.Ordinal) >= 0)
                    throw new InvalidOperationException("Browser automation failed: " + browserResult);
                AutomationTrace(resultPath, "automation message completed");
                if (!String.IsNullOrWhiteSpace(screenshots))
                {
                    Directory.CreateDirectory(screenshots);
                    string screenshot = Path.Combine(screenshots, "webview2-final.png");
                    using (var stream = File.Create(screenshot))
                        await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                }
            }
            catch (Exception ex)
            {
                error = ex.ToString();
                AutomationTrace(resultPath, "automation failed; window=" + form.WindowState
                    + "; webVisible=" + web.Visible + "; " + ex.Message);
            }
            if (error != null)
            {
                try
                {
                    if (!String.IsNullOrWhiteSpace(screenshots))
                    {
                        Directory.CreateDirectory(screenshots);
                        string screenshot = Path.Combine(screenshots, "webview2-failure.png");
                        using (var stream = File.Create(screenshot))
                            await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream);
                    }
                }
                catch { /* Preserve the primary automation failure. */ }
            }
        }
        finally
        {
            try
            {
                string directory = Path.GetDirectoryName(Path.GetFullPath(resultPath));
                if (!String.IsNullOrWhiteSpace(directory)) Directory.CreateDirectory(directory);
                long workingSet = Process.GetCurrentProcess().WorkingSet64;
                string report = "{\"host\":{\"elapsed_ms\":" + started.ElapsedMilliseconds
                    + ",\"working_set_start_bytes\":" + workingSetStart
                    + ",\"working_set_bytes\":" + workingSet
                    + ",\"working_set_delta_bytes\":" + (workingSet - workingSetStart)
                    + ",\"error\":" + JsonString(error) + "},\"browser\":" + browserResult + "}";
                File.WriteAllText(resultPath, report, Encoding.UTF8);
                AutomationTrace(resultPath, "result written");
            }
            catch { /* Result write failure is reflected by the Python harness. */ }
            markAllowClose();
            form.BeginInvoke(new Action(() =>
            {
                if (!form.IsDisposed) form.Close();
            }));
        }
    }

    private static string JsonString(string value)
    {
        if (value == null) return "null";
        return "\"" + value.Replace("\\", "\\\\").Replace("\"", "\\\"")
            .Replace("\r", "\\r").Replace("\n", "\\n") + "\"";
    }

    private static string ExtractAutomationResult(string json)
    {
        const string key = "\"result\":";
        int keyIndex = json.IndexOf(key, StringComparison.Ordinal);
        if (keyIndex < 0) return null;
        int start = keyIndex + key.Length;
        while (start < json.Length && Char.IsWhiteSpace(json[start])) start++;
        if (start >= json.Length || json[start] != '{') return null;
        int depth = 0;
        bool quoted = false;
        bool escaped = false;
        for (int index = start; index < json.Length; index++)
        {
            char current = json[index];
            if (quoted)
            {
                if (escaped) escaped = false;
                else if (current == '\\') escaped = true;
                else if (current == '\"') quoted = false;
                continue;
            }
            if (current == '\"') { quoted = true; continue; }
            if (current == '{') depth++;
            else if (current == '}' && --depth == 0) return json.Substring(start, index - start + 1);
        }
        return null;
    }

    private static void AutomationTrace(string resultPath, string message)
    {
        if (String.IsNullOrWhiteSpace(resultPath)) return;
        try
        {
            // A 4x500 ui_state can be several megabytes. Keep logs useful for
            // protocol diagnosis without letting one message dominate the CI
            // artifact or delay the relay thread itself.
            if (message != null && message.Length > 1200)
                message = message.Substring(0, 1200) + " …[truncated]";
            File.AppendAllText(resultPath + ".host.log", DateTime.UtcNow.ToString("o") + " " + message + Environment.NewLine, Encoding.UTF8);
        }
        catch { /* Automation evidence must not break the editor. */ }
    }

    /// <summary>Say what a WebView2 start-up failure means and what the user can do.</summary>
    internal static string DescribeStartupFailure(Exception error)
    {
        if (error is WebView2RuntimeNotFoundException)
            return "未找到 WebView2 运行时。请在编辑器中使用“修复 WebView2”，或安装 Microsoft Edge WebView2 Runtime 后重试。";
        string detail;
        switch (unchecked((uint)error.HResult))
        {
            case 0x80080005: // CO_E_SERVER_EXEC_FAILURE: the browser process never answered
                detail = "WebView2 浏览器进程未能启动。";
                detail += IsElevated()
                    ? "编辑器正以管理员身份运行，WebView2 在提权、远程或受限会话中常常无法启动；请以普通用户身份重新打开编辑器。"
                    : "可能被安全软件拦截或系统资源不足；请关闭其它编辑器窗口后重试，仍失败时使用“修复 WebView2”。";
                break;
            case 0x80070005: // E_ACCESSDENIED
                detail = "无法访问 WebView2 用户数据目录；请检查该目录的权限，或是否被安全软件锁定。";
                break;
            case 0x8007139F: // ERROR_INVALID_STATE: profile in use with other settings
                detail = "WebView2 用户数据目录正被另一个以不同设置运行的实例占用；请关闭其它编辑器窗口后重试。";
                break;
            case 0x80070002: // ERROR_FILE_NOT_FOUND
            case 0x80070003: // ERROR_PATH_NOT_FOUND
                detail = "WebView2 运行时文件缺失或已损坏；请使用“修复 WebView2”。";
                break;
            default:
                return error.Message;
        }
        return detail + "\n\n（错误码 0x" + unchecked((uint)error.HResult).ToString("X8") + "：" + error.Message + "）";
    }

    private static bool IsElevated()
    {
        try
        {
            using (WindowsIdentity identity = WindowsIdentity.GetCurrent())
                return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
        }
        catch { return false; }
    }

    private static void WriteAutomationFailure(string resultPath, Exception error)
    {
        try
        {
            string directory = Path.GetDirectoryName(Path.GetFullPath(resultPath));
            if (!String.IsNullOrWhiteSpace(directory)) Directory.CreateDirectory(directory);
            long workingSet = Process.GetCurrentProcess().WorkingSet64;
            string report = "{\"host\":{\"elapsed_ms\":0,\"working_set_start_bytes\":" + workingSet
                + ",\"working_set_bytes\":" + workingSet
                + ",\"working_set_delta_bytes\":0,\"error\":" + JsonString(error.ToString())
                + ",\"hint\":" + JsonString(DescribeStartupFailure(error)) + "},\"browser\":null}";
            File.WriteAllText(resultPath, report, Encoding.UTF8);
            AutomationTrace(resultPath, "startup failed: " + DescribeStartupFailure(error).Replace("\n", " "));
        }
        catch { /* The harness reports a missing result file explicitly. */ }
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
