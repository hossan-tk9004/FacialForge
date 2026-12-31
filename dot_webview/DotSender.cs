using System;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

sealed class DotSender : Form
{
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };
    readonly Label guidance = new Label { Dock = DockStyle.Top, Height = 32 };
    readonly JavaScriptSerializer json = new JavaScriptSerializer();
    readonly string job, run, profile;
    readonly bool fixture;
    bool attempted, terminal, interactive, restoredDestination;
    string selectedDot;
    string lastStage;
    Uri destination;
    DateTime stageSince = DateTime.UtcNow;
    [DllImport("user32.dll")] static extern bool FlashWindow(IntPtr window, bool invert);

    DotSender(string job, string profile, bool fixture)
    {
        this.job = job;
        run = Path.GetFileName(job);
        this.profile = profile;
        this.fixture = fixture;
        Text = "FacialForge — Dot";
        ClientSize = new Size(1000, 760);
        Controls.Add(view);
        Controls.Add(guidance);
        Shown += async delegate { Hide(); await Run(); };
        FormClosed += delegate {
            if (!terminal)
                Report(attempted ? "unknown" : "not_sent", "", "Dotウィンドウが閉じられました。");
        };
    }

    protected override bool ShowWithoutActivation { get { return !interactive; } }
    string ResultPath { get { return Path.Combine(job, "webview-result.json"); } }
    string AttemptPath { get { return Path.Combine(job, "webview-attempt.json"); } }

    void Write(string path, object value)
    {
        string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        File.WriteAllText(temp, json.Serialize(value));
        if (File.Exists(path)) File.Replace(temp, path, null);
        else File.Move(temp, path);
    }

    void Report(string stage, string url, string detail = "")
    {
        Write(ResultPath, new { run, stage, url, detail });
    }

    void Stage(string stage, string help = "")
    {
        if (stage == lastStage) return;
        lastStage = stage;
        stageSince = DateTime.UtcNow;
        Report(stage, "", help);
        if (help.Length > 0) { guidance.Text = help; Reveal(); }
    }

    void Reveal()
    {
        interactive = true;
        WindowState = FormWindowState.Normal;
        Show();
        Activate();
        view.Focus();
        if (!ContainsFocus) FlashWindow(Handle, true);
    }

    void Finish(string stage, string url = "", string detail = "")
    {
        Report(stage, url, detail);
        terminal = true;
        Close();
    }

    bool Stopping()
    {
        // Dot skips individual poses using the same file before each generation.
        string path = Path.Combine(job, "cancel.request.json");
        if (!File.Exists(path)) return false;
        var request = json.Deserialize<System.Collections.Generic.Dictionary<string, object>>(File.ReadAllText(path));
        return Equals(request["run"], run) && (bool)request["all"];
    }

    static bool IsDot(Uri url)
    {
        return url != null && url.Scheme == "https" && url.Host == "chatgpt.com" &&
            url.AbsolutePath.StartsWith("/dots/") && url.AbsolutePath.Trim('/').Split('/').Length >= 2;
    }

    async Task<string> Script(string source)
    {
        return json.Deserialize<string>(await view.CoreWebView2.ExecuteScriptAsync(source));
    }

    const string Editor = @"
        const editors=[...document.querySelectorAll('[contenteditable=true][role=textbox],textarea')]
          .filter(e=>e.getClientRects().length&&!e.disabled&&!e.readOnly&&/^(Message|メッセージ)$/i.test(e.getAttribute('aria-label')||''));
        if(editors.length!==1)return 'no_editor';
        const editor=editors[0];";

    async Task Run()
    {
        try
        {
            if (File.Exists(AttemptPath)) { Finish("unknown"); return; }
            Stage("connecting");
            var environment = await CoreWebView2Environment.CreateAsync(null, profile);
            if (IsDisposed) return;
            await view.EnsureCoreWebView2Async(environment);
            view.CoreWebView2.Settings.AreDevToolsEnabled = false;
            if (fixture) view.NavigateToString(@"<div role='log'></div><form>
                <div aria-label='Message' role='textbox' contenteditable='true'></div>
                <button aria-label='Send'>Send</button></form><script>
                document.querySelector('form').onsubmit=e=>{e.preventDefault();
                let node=document.createElement('article'); node.dataset.messageAuthorRole='user';
                node.textContent=document.querySelector('[role=textbox]').innerText;
                document.querySelector('[role=log]').append(node);};</script>");
            else
            {
                string path = Path.Combine(profile, "destination.txt");
                if (File.Exists(path) && Uri.TryCreate(File.ReadAllText(path), UriKind.Absolute, out destination) && IsDot(destination))
                {
                    selectedDot = destination.AbsolutePath;
                    view.CoreWebView2.Navigate(destination.AbsoluteUri);
                }
                else
                {
                    destination = null;
                    view.CoreWebView2.Navigate("https://chatgpt.com/");
                }
            }
            while (!IsDisposed)
            {
                await Task.Delay(700);
                if (IsDisposed) return;
                if (Stopping()) { Finish("cancelled"); return; }
                string reveal = Path.Combine(job, "webview-show.request");
                if (File.Exists(reveal)) { File.Delete(reveal); Reveal(); }
                if (DateTime.UtcNow - stageSince > TimeSpan.FromMinutes(lastStage == "connecting" ? 1 : 10))
                { Finish("not_sent", "", "Dot画面の準備が制限時間内に完了しませんでした。"); return; }
                var page = view.Source;
                if (fixture || IsDot(page))
                {
                    if (fixture || await PrepareConversation(page))
                    {
                        if (await Submit(page)) return;
                    }
                }
                if (!fixture && page != null && !IsDot(page) &&
                    (lastStage != "connecting" || DateTime.UtcNow - stageSince > TimeSpan.FromSeconds(10)))
                {
                    bool home = page.Scheme == "https" && page.Host == "chatgpt.com";
                    bool login = !home || page.AbsolutePath.StartsWith("/auth") ||
                        await Script(@"(()=>[...document.querySelectorAll('button,a')].some(
                          e=>e.getClientRects().length&&/^(Log in|Sign in|ログイン)$/i.test((e.innerText||'').trim()))
                          ?'login':'ready')()") == "login";
                    if (login) Stage("login_required", "Dot画面でログインしてください。ログイン後に依頼を続けます。");
                    else if (lastStage == "login_required" && destination != null && !restoredDestination)
                    {
                        restoredDestination = true;
                        Stage("connecting");
                        view.CoreWebView2.Navigate(destination.AbsoluteUri);
                    }
                    else Stage("destination_required", "画像生成に使うDotを開いてください。");
                }
            }
        }
        catch (Exception error)
        {
            if (!IsDisposed) Finish(attempted ? "unknown" : "not_sent", "", error.GetType().Name);
        }
    }

    async Task<bool> PrepareConversation(Uri page)
    {
        string dot = page.AbsolutePath;
        if (selectedDot != null && dot != selectedDot)
        {
            Stage("conversation_required", "送信先として設定済みのDotに戻ってください。");
            return false;
        }
        if (await Script("(()=>{" + Editor + "return 'ready';})()") != "ready")
        {
            if (DateTime.UtcNow - stageSince > TimeSpan.FromSeconds(12))
                Stage("conversation_required", "Dotでメッセージ入力欄が表示されるまでお待ちください。");
            return false;
        }
        selectedDot = dot;
        if (destination == null)
        {
            destination = page;
            File.WriteAllText(Path.Combine(profile, "destination.txt"), page.AbsoluteUri);
        }
        string state = await Script("(()=>{" + Editor + "const run=" + json.Serialize(run) + @";
            if((document.body.innerText||'').includes(run))return 'seen';
            return (editor.innerText||editor.value||'').trim()?'draft':'ready';})()");
        if (state == "ready") return true;
        if (state == "seen") { Finish("submitted", page.AbsoluteUri); return false; }
        Stage("conversation_required", "Dotの下書きを送信または消去すると、FacialForgeの依頼を続けます。");
        return false;
    }

    async Task<bool> Submit(Uri page)
    {
        string prompt = File.ReadAllText(Path.Combine(job, "Dot-request.txt")).Trim();
        string fill = await Script("(()=>{" + Editor +
            "if ((editor.innerText||editor.value||'').trim())return 'draft';" +
            "editor.focus(); return document.execCommand('insertText',false," + json.Serialize(prompt) +
            ") ? 'filled' : 'failed';})()");
        if (fill != "filled") return false;
        await Task.Delay(400);
        if (Stopping()) { Finish("cancelled"); return true; }
        if (!Equals(page, view.Source)) { Finish("not_sent"); return true; }
        Write(AttemptPath, new { run, url = page.AbsoluteUri });
        attempted = true;
        Stage("sending");
        var result = await Script("(()=>{" + Editor + @"
            const normalize=s=>s.replace(/\s+/g,' ').trim();
            if(normalize(editor.innerText||editor.value||'')!==normalize(" + json.Serialize(prompt) + @"))return 'draft';
            const area=editor.closest('form')||document;
            const buttons=[...area.querySelectorAll('button')].filter(b=>b.getClientRects().length&&!b.disabled&&
              b.getAttribute('aria-disabled')!=='true'&&/^(Send|Send message|送信|メッセージを送信)$/i.test(
              b.getAttribute('aria-label')||(b.textContent||'').trim()));
            if(buttons.length!==1)return 'no_button';
            buttons[0].click();return 'clicked';})()");
        if (result != "clicked")
        {
            if (result == "draft" || result == "no_button" || result == "no_editor")
            {
                File.Delete(AttemptPath);
                attempted = false;
                Finish("not_sent", "", "Dotの送信ボタンまたは入力内容を確認できませんでした。");
            }
            else Finish("unknown", view.Source.AbsoluteUri);
            return true;
        }
        for (int i = 0; i < 20; i++)
        {
            await Task.Delay(750);
            var current = view.Source;
            if (!fixture && (!IsDot(current) || current.AbsolutePath != selectedDot)) break;
            string seen = await Script("(()=>{" +
                "const run=" + json.Serialize(run) + ";" +
                "return [...document.querySelectorAll('[data-message-author-role=user], [role=log] article, main article')]" +
                ".some(e=>(e.innerText||'').includes(run))?'seen':'pending';})()");
            if (seen == "seen") { Finish("submitted", current.AbsoluteUri); return true; }
        }
        Finish("unknown", view.Source.AbsoluteUri);
        return true;
    }

    [STAThread]
    static void Main(string[] args)
    {
        if (args.Length < 2) { Environment.ExitCode = 2; return; }
        Application.EnableVisualStyles();
        bool acquired;
        using (var mutex = new Mutex(true, @"Local\FacialForge.Dot." + Path.GetFileName(args[0]), out acquired))
        {
            if (!acquired) { Environment.ExitCode = 3; return; }
            Application.Run(new DotSender(args[0], args[1], args.Length == 3 && args[2] == "--fixture"));
        }
    }
}
