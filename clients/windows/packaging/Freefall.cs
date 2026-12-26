// Freefall desktop window: perceives and acts; freefall.agent plans. C# 5 (.NET Framework csc).
using System; using System.Collections; using System.Collections.Generic; using System.Diagnostics; using System.Drawing;
using System.Drawing.Imaging; using System.IO; using System.Linq; using System.Runtime.InteropServices;
using System.Text; using System.Threading; using System.Web.Script.Serialization; using System.Windows.Automation;
using System.Windows.Forms;
using Dict = System.Collections.Generic.Dictionary<string, object>;

static class Native {
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc f, IntPtr p);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(Point p);
  [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h, uint flags);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern short VkKeyScan(char c);
  [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
  [DllImport("user32.dll")] public static extern bool SetWindowDisplayAffinity(IntPtr h, uint affinity);
  [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr h, int id, uint mods, uint vk);
  [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vk);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int value, int size);
  [DllImport("user32.dll", SetLastError = true)] public static extern uint SendInput(uint n, INPUT[] inputs, int size);
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy, data; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Sequential)] public struct KEYBDINPUT { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Explicit)] public struct Union { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public Union u; }
}

partial class App : Form {
  static readonly string Here = AppDomain.CurrentDomain.BaseDirectory;
  static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Freefall");
  static readonly string LogFile = Path.Combine(Data, "app.log"), History = Path.Combine(Data, "history.jsonl");
  static string Perms = Path.Combine(Data, "permissions.txt");
  static readonly string Provider = Environment.GetEnvironmentVariable("FREEFALL_PROVIDER") ?? "chatgpt:default", Share = "share:" + Provider;  // another provider needs its own consent
  static readonly HashSet<string> Vaults = new HashSet<string> { "keepass", "keepassxc", "keepassx", "1password", "bitwarden", "lastpass", "dashlane", "enpass", "keeper", "protonpass", "roboform", "nordpass" };
  static readonly HashSet<string> Undoable = new HashSet<string> { "notepad", "notepad++", "winword", "wordpad", "code", "devenv", "cursor", "pycharm64", "idea64", "sublime_text", "excel", "powerpnt", "mspaint", "soffice.bin", "explorer" };
  IntPtr undoWindow; Form confirmBox;
  readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
  Label state = new Label(), brainState = new Label(), control = new Label();
  TextBox task = new TextBox(), chat = new TextBox();
  Button send = new Button(), stop = new Button();
  Process agent; StreamWriter input;
  volatile bool stopped, busy, ready;
  IntPtr self, lastOther;
  Rectangle view; double scale = 1;  // screenshot pixels -> screen pixels

  App() {
    Text = "Freefall"; ClientSize = new Size(420, 536); Font = new Font("Segoe UI", 9);
    FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
    Add(state, 12, 8, 260, 20); Add(brainState, 275, 8, 140, 20); Add(control, 12, 30, 396, 18);
    Add(chat, 12, 52, 396, 236); chat.Multiline = true; chat.ReadOnly = true; chat.ScrollBars = ScrollBars.Vertical;
    Add(task, 12, 394, 396, 66); task.Multiline = true;
    task.KeyDown += (s, e) => { if (e.KeyCode == Keys.Enter && !e.Shift) { e.SuppressKeyPress = true; Send(); } };
    Button undo = new Button { Text = "Deshacer última acción (Ctrl+Z)" }; Add(undo, 12, 292, 396, 30); undo.Click += delegate { Undo(); };
    Add(send, 12, 328, 196, 30); send.Text = "Enviar"; send.Enabled = false; send.Click += delegate { Send(); };
    Add(stop, 212, 328, 196, 30); stop.Text = "Detener (Ctrl+Alt+Q)"; stop.Click += delegate { Stop(); };
    AddButton("Permisos", 12, delegate { Permissions(); });
    AddButton("Nueva conversación", 112, delegate {
      if (busy) return;
      if (File.Exists(History)) File.Move(History, Path.Combine(Data, "history-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".jsonl"));
      chat.Clear();
    });
    AddButton("Historial", 212, delegate { Process.Start("explorer.exe", "\"" + Data + "\""); });
    AddButton("Actividad", 312, delegate { Process.Start("notepad.exe", "\"" + LogFile + "\""); });
    Directory.CreateDirectory(Data);
    BuildVoice();
    LayoutBar();
    LoadHistory(); ShowControl();
    var timer = new System.Windows.Forms.Timer { Interval = 300 };
    timer.Tick += delegate { var h = Native.GetForegroundWindow(); if (h != IntPtr.Zero && !Ours(h)) lastOther = h; };
    timer.Start();
    Shown += delegate {
      self = Handle;
      Native.SetWindowDisplayAffinity(self, 0x11);  // keep this window out of the screenshots
      if (!Native.RegisterHotKey(self, 1, 0x1 | 0x2, (uint)Keys.Q)) Say("Atajo Ctrl+Alt+Q no disponible: usa el botón Detener.");
      if (!Native.RegisterHotKey(self, 2, 0x4000, (uint)Keys.F9)) Say("Atajo global F9 no disponible: usa el botón Hablar.");
      new Thread(StartAgent) { IsBackground = true }.Start();
    };
    FormClosing += delegate { stopped = true; Kill(agent); };
  }
  protected override void WndProc(ref Message m) {
    if (m.Msg == 0x312) { if (m.WParam.ToInt64() == 2) GlobalHold(); else Stop(); }
    base.WndProc(ref m);
  }
  void Add(Control c, int x, int y, int w, int h) { c.SetBounds(x, y, w, h); Controls.Add(c); }
  void AddButton(string text, int x, EventHandler click) { var b = new Button { Text = text }; Add(b, x, 360, 96, 30); b.Click += click; }
  void UI(Action a) { if (!IsDisposed && IsHandleCreated) BeginInvoke(a); }
  void Log(string s) { try { File.AppendAllText(LogFile, DateTime.Now.ToString("s") + " " + s + "\r\n"); } catch (IOException) { } }
  void Say(string s) { Log(s); UI(delegate { chat.AppendText(s + "\r\n"); }); }
  void State(string s) { UI(delegate { state.Text = "Estado: " + s; }); }

  // ---- permissions: desktop control and sharing with the provider are separate, both persisted ----
  static bool Has(string key) { try { var lines = File.ReadAllLines(Perms); return lines.Contains(key) || (key == Share && Provider == "chatgpt:default" && lines.Contains("share")); } catch (IOException) { return false; } }
  static void Save(bool control, bool share) {
    var keep = new List<string>();
    try { keep.AddRange(File.ReadAllLines(Perms).Where(l => l != "control" && l != Share && l != "share" && l != "")); } catch (IOException) { }
    if (control) keep.Add("control");
    if (share) keep.Add(Share);
    Directory.CreateDirectory(Path.GetDirectoryName(Perms));
    File.WriteAllLines(Perms, keep.ToArray());
  }
  static int PermissionTest(string report) {
    Perms = report + ".perms"; File.Delete(Perms);
    var failures = 0;
    Action<string, bool> check = (name, ok) => { File.AppendAllText(report, (ok ? "PASS " : "FAIL ") + name + "\r\n"); if (!ok) failures++; };
    check("sin permisos al empezar", !Has("control") && !Has(Share));
    Save(true, false); check("control no implica compartir", Has("control") && !Has(Share));
    Save(true, true); check("persisten en disco", File.ReadAllLines(Perms).Length == 2 && Has("control") && Has(Share));
    check("no valen para otro proveedor", !Has("share:openrouter:default"));
    Save(false, false); check("revocados", !Has("control") && !Has(Share));
    File.Delete(Perms);
    return failures == 0 ? 0 : 1;
  }
  void ShowControl() {
    control.Text = "Control del escritorio: " + (Has("control") ? "CONCEDIDO" : "no concedido") + "  |  Enviar pantalla a " + Provider + ": " + (Has(Share) ? "sí" : "no");
    control.ForeColor = Has("control") ? Color.Salmon : Color.Silver;
  }
  void Permissions() {
    using (var d = new Form { Text = "Permisos de Freefall", ClientSize = new Size(440, 292), StartPosition = FormStartPosition.CenterParent,
                              FormBorderStyle = FormBorderStyle.FixedDialog, TopMost = true }) {
      var c = new CheckBox { Text = "Permitir a Freefall controlar ratón, teclado, ventanas y portapapeles", Checked = Has("control") };
      var s = new CheckBox { Text = "Compartir con " + Provider + " la PANTALLA COMPLETA y permitir búsquedas web (DuckDuckGo)", Checked = Has(Share) };
      var note = new Label { Text = "Puede recibir todo lo visible: otras apps, notificaciones, documentos y datos personales; además títulos de ventanas, texto del campo activo, nombres de archivos y tu historial. Cierra lo privado antes.\r\nSe recuerda entre sesiones; desmarca para revocar. Otro proveedor pedirá permiso aparte. Las acciones de alto riesgo siempre preguntan." };
      var m = new CheckBox { Text = "Permitir usar el micrófono (el audio no sale de este PC)", Checked = Has("mic") };
      m.SetBounds(12, 218, 416, 24);
      var ok = new Button { Text = "Guardar", DialogResult = DialogResult.OK };
      c.SetBounds(12, 12, 416, 36); s.SetBounds(12, 56, 416, 40); note.SetBounds(12, 104, 416, 104); ok.SetBounds(300, 250, 128, 30);
      d.Controls.AddRange(new Control[] { c, s, m, note, ok });
      if (d.ShowDialog(this) != DialogResult.OK) return;
      Save(c.Checked, s.Checked);
      SetFlag("mic", m.Checked); if (!m.Checked) { converse.Checked = false; CloseEar(); }
      if (busy && !(c.Checked && s.Checked)) Stop();
      ShowControl();
    }
  }

  void LoadHistory() {
    try {
      var lines = File.ReadAllLines(History);
      foreach (var line in lines.Skip(Math.Max(0, lines.Length - 20))) {
        var t = json.Deserialize<Dict>(line);
        chat.AppendText("Tú: " + Str(t, "user") + "\r\nFreefall [" + Str(t, "status") + "]: " + Str(t, "text") + "\r\n");
      }
    } catch (Exception e) { if (!(e is IOException || e is ArgumentException)) throw; }
  }

  // ---- agent process ----
  void StartAgent() {
    try {
      ready = false; State("Iniciando");
      var info = new ProcessStartInfo(Path.Combine(Here, @"brain\python\python.exe"), "-I -B -m freefall.agent") {
        UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true,
        RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
      info.EnvironmentVariables["FREEFALL_HISTORY"] = History;
      info.EnvironmentVariables["FREEFALL_PROVIDER"] = Provider;
      var p = new Process { StartInfo = info };
      p.ErrorDataReceived += (s, e) => { if (e.Data != null) Log(e.Data); };
      p.Start(); p.BeginErrorReadLine();
      agent = p; var w = new StreamWriter(p.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true }; input = w;
      string line;
      while ((line = p.StandardOutput.ReadLine()) != null) {
        if (p != agent) return;
        var m = json.Deserialize<Dict>(line);
        switch (Str(m, "type")) {
          case "ready": ready = true; Log("Brain conectado"); State("Preparado"); UI(delegate { send.Enabled = true; brainState.Text = "Brain: conectado"; NextQueued(); }); break;
          case "provider":
            var ok = m["ok"] is bool && (bool)m["ok"];
            UI(delegate { brainState.Text = ok ? "Brain: ChatGPT ✓" : "ChatGPT: sin conexión"; });
            if (!ok) Say("ChatGPT: " + Str(m, "msg"));
            break;
          case "status": Finish(Str(m, "status"), Str(m, "text")); break;
          default: Reply(w, Respond(m)); break;
        }
      }
      if (p == agent && !IsDisposed) { Finish("Error", "El Brain se cerró. Mira la actividad."); UI(delegate { send.Enabled = false; }); }
    } catch (Exception e) { if (!stopped) Finish("Error", e.Message); }
  }
  void Reply(StreamWriter w, Dict d) { d["type"] = "result"; try { w.WriteLine(json.Serialize(d)); } catch (IOException) { } catch (ObjectDisposedException) { } }

  void Send() {
    var text = task.Text.Trim();
    if (text == "" || (!busy && !ready)) return;
    Hush(); task.Clear();
    if (busy) { queued.Add(text); queuedVoice = false; Say("(en cola) " + text); if (lastOther != IntPtr.Zero) Focus(lastOther); return; }
    Submit(text, false);
  }
  void Submit(string text, bool voice) {
    if (!Has("control") || !Has(Share)) { Permissions(); if (!Has("control") || !Has(Share)) { Say("Sin los dos permisos no puedo actuar."); return; } }
    Say((voice ? "Tú (voz): " : "Tú: ") + text); control.Text = "● Compartiendo PANTALLA COMPLETA con ChatGPT"; control.ForeColor = Color.Red;
    stopped = false; busy = true; State("Trabajando");
    TopMost = true;
    if (lastOther != IntPtr.Zero) Focus(lastOther);  // never leave the keyboard on Freefall
    try { input.WriteLine(json.Serialize(new Dict { { "type", "task" }, { "text", text }, { "voice", voice } })); }
    catch (IOException e) { Finish("Error", e.Message); }
  }
  void Finish(string status, string text) {
    busy = false; Say("Freefall [" + status + "]: " + text); State(status);
    UI(delegate {
      send.Enabled = ready; region = Rectangle.Empty; ShowControl();
      if (status == "Detenido") return;
      if (queued.Count > 0) NextQueued(); else Speak(text);
    });
  }
  void Undo() {
    if (busy || !Has("control") || undoWindow == IntPtr.Zero) { Say("No hay nada que pueda deshacer."); return; }
    var window = undoWindow; undoWindow = IntPtr.Zero; stopped = false;
    if (!Windows().Contains(window) || !Undoable.Contains(ProcessName(window))) { Say("No hay nada que pueda deshacer en esa ventana."); return; }
    if (!Focus(window)) { Say("No pude volver a esa ventana."); return; }
    Say(Combo("ctrl+z")["ok"] is bool ? "Enviado Ctrl+Z: comprueba el resultado." : "No pude deshacer.");
  }
  void Stop() {  // button and Ctrl+Alt+Q: also silences and closes the microphone
    Hush(); queued.Clear(); converse.Checked = false; CloseEar();
    CloseConfirm();
    Halt();
  }
  void CloseConfirm() { var d = confirmBox; confirmBox = null; if (d != null && !d.IsDisposed) { try { d.DialogResult = DialogResult.No; } catch (InvalidOperationException) { } } }
  bool ConfirmDialog(string reason, string action) {
    bool answer = false;
    Invoke((Action)delegate {
      confirming = true; Speak("Necesito que confirmes en pantalla.");
      using (var d = new Form { Text = "Freefall pide confirmación", ClientSize = new Size(460, 250), StartPosition = FormStartPosition.CenterScreen,
                                FormBorderStyle = FormBorderStyle.FixedDialog, MaximizeBox = false, MinimizeBox = false, TopMost = true, ShowInTaskbar = false }) {
        var text = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
          Text = "Acción de riesgo: " + reason + "\r\n\r\n" + action + "\r\n\r\n¿Permitir?" };
        text.SetBounds(12, 12, 436, 180);
        var no = new Button { Text = "No", DialogResult = DialogResult.No };
        var si = new Button { Text = "Sí, permitir", DialogResult = DialogResult.Yes };
        no.SetBounds(228, 204, 100, 30); si.SetBounds(336, 204, 112, 30);
        d.Controls.AddRange(new Control[] { text, no, si });
        d.AcceptButton = si; d.CancelButton = no;
        d.FormClosed += delegate { confirming = false; };
        confirmBox = d;
        answer = d.ShowDialog(this) == DialogResult.Yes;
        confirmBox = null;
      }
    });
    return answer;
  }
  void Halt() {
    stopped = true; ReleaseAll();
    if (!busy) return;
    var old = agent; agent = null; Kill(old);  // also aborts the model call in flight
    ReleaseAll();
    Finish("Detenido", "Detenido por ti."); ready = false; UI(delegate { send.Enabled = false; });
    new Thread(StartAgent) { IsBackground = true }.Start();
  }
  static void Kill(Process p) {
    try {
      if (p == null || p.HasExited) return;
      using (var k = Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + p.Id) { UseShellExecute = false, CreateNoWindow = true })) k.WaitForExit();
    } catch (InvalidOperationException) { }
  }

  Dict Respond(Dict m) {
    try {
      var type = Str(m, "type");
      if (stopped || !Has("control") || !Has(Share)) { var no = Fail("detenido o sin permiso"); no["stopped"] = true; return no; }
      if (type == "inspect") { var q = (Dict)m["action"]; var bad = Resolve(q); return bad ?? Inspect(q); }
      if (type == "observe") return Observe(m.ContainsKey("since") ? Convert.ToDouble(m["since"]) : 0);
      if (type == "confirm") {
        var yes = ConfirmDialog(Str(m, "reason"), json.Serialize(m["action"]));
        Log("Confirmación " + Str(m, "reason") + ": " + yes);
        if (yes && lastOther != IntPtr.Zero) Focus(lastOther);
        return new Dict { { "ok", yes && !stopped }, { "stopped", stopped } };
      }
      var a = (Dict)m["action"];
      var missing = Resolve(a); if (missing != null) return missing;
      var changedTarget = m.ContainsKey("expect") && (Str(m, "level") == "bajo"
        ? !Str(m, "expect").EndsWith("|" + Native.GetForegroundWindow().ToInt64()) && Str(a, "action") != "click" && Str(a, "action") != "open"
        : Str(Inspect(a), "signature") != Str(m, "expect"));
      if (changedTarget) return Fail("el destino cambió antes de actuar; vuelve a mirar");
      if (Str(m, "level") == "medio") {
        Log("RIESGO MEDIO: " + Str(m, "reason") + " " + Cut(json.Serialize(a), 300));
        if (m.ContainsKey("undo") && (bool)m["undo"]) undoWindow = Native.GetForegroundWindow();
      }
      Say("· " + Str(a, "action") + " " + (a.ContainsKey("target") ? Str(a, "target") : Str(a, "combo")));
      State("Trabajando · " + ProcessName(Native.GetForegroundWindow()) + " · " + Str(a, "action"));
      var result = Act(a); result["window"] = Native.GetForegroundWindow().ToInt64(); if (stopped) result["stopped"] = true; return result;
    } catch (Exception e) { Log(e.ToString()); return Fail(e.Message); }
  }

  // ---- perception ----
  static string Str(Dict d, string k) { object v; return d.TryGetValue(k, out v) && v != null ? v.ToString() : ""; }
  static int Int(Dict d, string k, int fallback) { object v; return d.TryGetValue(k, out v) && v != null ? Convert.ToInt32(v) : fallback; }
  static Dict Ok(string info) { return new Dict { { "ok", true }, { "info", info } }; }
  static Dict Fail(string info) { return new Dict { { "ok", false }, { "info", info } }; }
  static string Cut(string s, int n) { return s == null ? "" : s.Length > n ? s.Substring(0, n) : s; }
  bool Ours(IntPtr h) { uint pid; Native.GetWindowThreadProcessId(h, out pid); return pid == Process.GetCurrentProcess().Id; }
  static string ProcessName(IntPtr h) {
    uint pid; Native.GetWindowThreadProcessId(h, out pid);
    try { return Process.GetProcessById((int)pid).ProcessName.ToLowerInvariant(); } catch (ArgumentException) { return ""; }
  }
  static string Title(IntPtr h) { var s = new StringBuilder(300); Native.GetWindowText(h, s, 300); return s.ToString(); }
  static List<Native.RECT> VaultRects() {
    var list = new List<Native.RECT>();
    Native.EnumWindows((h, p) => {
      int cloaked; Native.DwmGetWindowAttribute(h, 14, out cloaked, 4);
      if (Native.IsWindowVisible(h) && cloaked == 0 && Vaults.Contains(ProcessName(h))) {
        Native.RECT r; if (Native.GetWindowRect(h, out r)) list.Add(r);
      }
      return true;
    }, IntPtr.Zero);
    return list;
  }
  List<IntPtr> Windows() {
    var list = new List<IntPtr>();
    Native.EnumWindows((h, p) => {
      int cloaked; Native.DwmGetWindowAttribute(h, 14, out cloaked, 4);
      if (Native.IsWindowVisible(h) && cloaked == 0 && Title(h) != "" && !Ours(h) && !Vaults.Contains(ProcessName(h))) list.Add(h);
      return true;
    }, IntPtr.Zero);
    return list;
  }

  Dict Observe(double since) {
    view = SystemInformation.VirtualScreen;
    scale = Math.Max(1.0, view.Width / 1600.0);
    var d = new Dict(); var clock = Stopwatch.StartNew();
    using (var full = new Bitmap(view.Width, view.Height)) {
      using (var g = Graphics.FromImage(full)) {
        g.CopyFromScreen(view.Location, Point.Empty, view.Size);
        foreach (var r in VaultRects()) {  // password managers: never shared with the model
          var box = Rectangle.Intersect(view, Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom));
          if (box.Width > 0 && box.Height > 0) g.FillRectangle(Brushes.Black, box.X - view.X, box.Y - view.Y, box.Width, box.Height);
        }
      }
      using (var small = new Bitmap(full, (int)(view.Width / scale), (int)(view.Height / scale)))
      using (var stream = new MemoryStream()) {
        small.Save(stream, ImageFormat.Jpeg);
        d["jpeg"] = Convert.ToBase64String(stream.ToArray()); d["width"] = small.Width; d["height"] = small.Height;
      }
    }
    d["capture_ms"] = clock.ElapsedMilliseconds;
    var front = Native.GetForegroundWindow();
    d["front_window"] = front.ToInt64(); d["front_title"] = Title(front); d["front_process"] = ProcessName(front);
    d["windows"] = Windows().Take(30).Select(h => new Dict { { "window", h.ToInt64() }, { "title", Cut(Title(h), 120) }, { "process", ProcessName(h) } }).ToList();
    d["focused"] = FocusedInfo();
    clock.Restart(); d["elements"] = Elements(front); d["elements_ms"] = clock.ElapsedMilliseconds;
    if (!region.IsEmpty) d["selected_region"] = new[] { (int)((region.X - view.X) / scale), (int)((region.Y - view.Y) / scale), (int)(region.Width / scale), (int)(region.Height / scale) };
    if (since > 0) {
      var from = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(since);
      d["files_changed"] = new[] { "downloads", "documents", "pictures", "desktop" }.SelectMany(f => Files(f).Where(x => x.LastWriteTimeUtc >= from)).Take(20)
        .Select(x => x.FullName + " (" + x.Length + " bytes)").ToList();
    }
    return d;
  }
  static IEnumerable<FileInfo> Files(string folder) {
    var path = folder == "documents" ? Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments)
      : folder == "pictures" ? Environment.GetFolderPath(Environment.SpecialFolder.MyPictures)
      : folder == "desktop" ? Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory)
      : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
    try { return new DirectoryInfo(path).GetFiles().OrderByDescending(f => f.LastWriteTimeUtc).ToArray(); }
    catch (IOException) { return new FileInfo[0]; }
    catch (UnauthorizedAccessException) { return new FileInfo[0]; }
  }
  static string Value(AutomationElement e) {
    object p;
    if (e.Current.IsPassword) return "";
    if (e.TryGetCurrentPattern(ValuePattern.Pattern, out p)) return ((ValuePattern)p).Current.Value;
    if (e.TryGetCurrentPattern(TextPattern.Pattern, out p)) return ((TextPattern)p).DocumentRange.GetText(2000);
    return "";
  }
  Dict FocusedInfo() {
    try {
      var e = AutomationElement.FocusedElement;
      return new Dict { { "name", Cut(e.Current.Name, 100) }, { "type", e.Current.ControlType.ProgrammaticName.Replace("ControlType.", "") },
        { "password", e.Current.IsPassword }, { "value", Cut(Value(e), 1500) } };
    } catch (Exception) { return new Dict(); }
  }
  List<Dict> Elements(IntPtr window) {
    var list = new List<Dict>();
    try {
      var types = new[] { ControlType.Button, ControlType.Edit, ControlType.Document, ControlType.MenuItem, ControlType.ListItem,
        ControlType.TabItem, ControlType.Hyperlink, ControlType.CheckBox, ControlType.ComboBox, ControlType.TreeItem };
      var condition = new OrCondition(types.Select(t => (Condition)new PropertyCondition(AutomationElement.ControlTypeProperty, t)).ToArray());
      var cache = new CacheRequest();
      cache.Add(AutomationElement.NameProperty); cache.Add(AutomationElement.ControlTypeProperty);
      cache.Add(AutomationElement.BoundingRectangleProperty); cache.Add(AutomationElement.IsOffscreenProperty);
      AutomationElementCollection all;
      using (cache.Activate()) all = AutomationElement.FromHandle(window).FindAll(TreeScope.Descendants, condition);
      foreach (AutomationElement e in all) {
        var r = e.Cached.BoundingRectangle;
        if (e.Cached.IsOffscreen || r.IsEmpty) continue;
        list.Add(new Dict { { "name", Cut(e.Cached.Name, 80) }, { "type", e.Cached.ControlType.ProgrammaticName.Replace("ControlType.", "") },
          { "rect", new[] { (int)((r.X - view.X) / scale), (int)((r.Y - view.Y) / scale), (int)(r.Width / scale), (int)(r.Height / scale) } } });
        if (list.Count >= 120 || stopped) break;
      }
    } catch (Exception e) { Log("UIA: " + e.Message); }
    return list;
  }

  // What an input action would really touch, read just before it happens.
  static Dict Describe(AutomationElement e) {
    var d = new Dict();
    try {
      var walker = TreeWalker.ControlViewWalker;
      var hit = e;
      for (int i = 0; i < 4 && e != null; i++, e = walker.GetParent(e)) {  // a label inside a button is the button
        var t = e.Current.ControlType;
        if (t == ControlType.Button || t == ControlType.MenuItem || t == ControlType.Hyperlink || t == ControlType.SplitButton) { hit = e; break; }
      }
      var name = hit.Current.Name;
      if (string.IsNullOrEmpty(name)) {
        var child = walker.GetFirstChild(hit);
        for (int i = 0; i < 5 && child != null; i++, child = walker.GetNextSibling(child)) name += child.Current.Name + " ";
      }
      d["name"] = Cut(name, 150).Trim(); d["help"] = Cut(hit.Current.HelpText, 100); d["id"] = Cut(hit.Current.AutomationId, 60);
      d["type"] = hit.Current.ControlType.ProgrammaticName.Replace("ControlType.", "");
    } catch (Exception) { }  // unreadable: stays unidentified, which the risk engine treats as such
    return d;
  }
  Dict Target(Point p) {
    try { return Describe(AutomationElement.FromPoint(new System.Windows.Point(p.X, p.Y))); }
    catch (Exception) { return new Dict(); }
  }
  static string DialogText(IntPtr window) {
    var text = new StringBuilder();
    try {
      var condition = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text);
      foreach (AutomationElement e in AutomationElement.FromHandle(window).FindAll(TreeScope.Descendants, condition)) {
        if (!e.Current.IsOffscreen) text.Append(e.Current.Name).Append(' ');
        if (text.Length > 4000) break;
      }
    } catch (Exception) { }
    return text.ToString();
  }
  Dict Inspect(Dict a) {
    var kind = Str(a, "action");
    var window = Native.GetForegroundWindow();
    var d = new Dict { { "ok", true } };
    var signature = kind;
    if ((kind == "click" || kind == "drag") && a.ContainsKey("x") && a.ContainsKey("y")) {
      var p = Screenpoint(a, "x", "y");
      StepAside(p);
      window = Native.GetAncestor(Native.WindowFromPoint(p), 2);
      if (Ours(window)) return Fail("no actúo sobre la propia ventana de Freefall");
      var target = Target(p); d["target"] = target;
      if (kind == "drag") d["drop"] = Target(Screenpoint(a, "x2", "y2"));
      signature += "|" + Str(target, "name") + "|" + Str(target, "type") + "|" + Str(target, "id");
    } else if (kind == "type" || kind == "keys") {
      var focused = FocusedInfo(); d["focused"] = focused;
      signature += "|" + Str(focused, "name") + "|" + Str(focused, "type");
      if (kind == "keys") {
        var clip = "";
        Invoke((Action)delegate { try { clip = Clipboard.GetText(); } catch (ExternalException) { } });
        d["clipboard"] = Cut(clip, 4000);
      }
    }
    d["window"] = window.ToInt64(); d["front_process"] = ProcessName(window); d["front_title"] = Title(window); d["context"] = DialogText(window);
    d["signature"] = signature + "|" + window.ToInt64();
    return d;
  }
  void StepAside(Point p) {
    Invoke((Action)delegate {
      if (Bounds.Contains(p)) { var w = Screen.FromPoint(p).WorkingArea; Location = new Point(p.X > w.X + w.Width / 2 ? w.Left : w.Right - Width, w.Top); }
    });
  }

  // Turns {"name": ...} into the coordinates of the single matching control of the front window.
  Dict Resolve(Dict a) {
    if (Str(a, "action") != "click" || Str(a, "name") == "") return null;
    if (view.IsEmpty) { view = SystemInformation.VirtualScreen; scale = Math.Max(1.0, view.Width / 1600.0); }
    var found = Elements(Native.GetForegroundWindow()).Where(e => Plain(Str(e, "name")) == Plain(Str(a, "name"))).Take(2).ToList();
    if (found.Count != 1) return Fail(found.Count == 0 ? "no encuentro ese control" : "hay varios controles con ese nombre; usa coordenadas");
    var r = (int[])found[0]["rect"];
    a["x"] = r[0] + r[2] / 2; a["y"] = r[1] + r[3] / 2;
    return null;
  }
  Dict WaitFor(string text, int seconds) {
    var want = Plain(text); if (want == "") return Fail("falta el texto");
    for (var clock = Stopwatch.StartNew(); clock.Elapsed.TotalSeconds < Math.Max(1, Math.Min(seconds, 20)) && !stopped; Thread.Sleep(100)) {
      var front = Native.GetForegroundWindow();
      if (Plain(Title(front)).Contains(want) || Elements(front).Any(e => Plain(Str(e, "name")).Contains(want))) return Ok("apareció");
    }
    return Fail("no apareció: " + text);
  }

  // ---- actions ----
  Dict Act(Dict a) {
    if (stopped) return Fail("detenido");
    switch (Str(a, "action")) {
      case "highlight": Highlight(Screenpoint(a, "x", "y"), 90, 90, Cut(Str(a, "label"), 40)); Thread.Sleep(900); return Ok("señalado");
      case "open": return Open(Str(a, "target"));
      case "wait_for": return WaitFor(Str(a, "text"), Int(a, "seconds", 10));
      case "focus": return Focus(new IntPtr(Convert.ToInt64(a["window"]))) ? Ok("en primer plano") : Fail("no pude activar la ventana");
      case "close": {
        var h = new IntPtr(Convert.ToInt64(a["window"]));
        if (!Windows().Contains(h)) return Fail("no existe esa ventana");
        Native.PostMessage(h, 0x10, IntPtr.Zero, IntPtr.Zero); Thread.Sleep(800);
        return Windows().Contains(h) ? Fail("sigue abierta (quizá pide guardar)") : Ok("cerrada");
      }
      case "click": case "scroll": case "drag": return Mouse(a);
      case "type": return TypeText(Str(a, "text"));
      case "keys": return Combo(Str(a, "combo"));
      case "set_clipboard": {
        var text = Str(a, "text"); if (text == "") return Fail("texto vacío");
        Invoke((Action)delegate { Clipboard.SetText(text); }); return Ok("copiado");
      }
      case "wait": for (int i = 0; i < Math.Min(Int(a, "seconds", 1), 20) * 10 && !stopped; i++) Thread.Sleep(100); return Ok("");
      case "files": return Ok(string.Join("; ", Files(Str(a, "folder")).Take(15).Select(f => f.Name + " " + f.Length + " bytes " + f.LastWriteTime.ToString("s")).ToArray()));
    }
    return Fail("acción desconocida");
  }

  bool Focus(IntPtr h) {
    if (Native.IsIconic(h)) Native.ShowWindow(h, 9);
    if (Native.GetForegroundWindow() != h) {
      Key(0x12, 0, false); Key(0x12, 0, true);  // a tap of Alt lets SetForegroundWindow succeed
      Native.SetForegroundWindow(h);
      for (int i = 0; i < 25 && Native.GetForegroundWindow() != h; i++) Thread.Sleep(10);
    }
    return Native.GetForegroundWindow() == h;
  }

  static string Plain(string s) {
    return new string(s.Normalize(NormalizationForm.FormD).Where(c => System.Globalization.CharUnicodeInfo.GetUnicodeCategory(c) != System.Globalization.UnicodeCategory.NonSpacingMark).ToArray()).ToLowerInvariant().Trim();
  }
  Dict Open(string target) {
    target = target.Trim(); if (target == "") return Fail("falta qué abrir");
    var n = Plain(target); if (n.Contains("freefall") && !n.StartsWith("http")) return Fail("no me controlo a mí mismo");
    var known = new Dictionary<string, string> { { "chrome", "chrome.exe" }, { "google chrome", "chrome.exe" }, { "edge", "msedge.exe" }, { "firefox", "firefox.exe" },
      { "bloc de notas", "notepad.exe" }, { "notepad", "notepad.exe" }, { "paint", "mspaint.exe" }, { "calculadora", "calc.exe" },
      { "explorador", "explorer.exe" }, { "explorador de archivos", "explorer.exe" }, { "navegador", "https://www.google.com" } };
    string what;
    if (!known.TryGetValue(n, out what)) {
      what = target;
      if (!target.Contains("://") && !target.StartsWith("ms-") && !File.Exists(target) && !Directory.Exists(target)) {
        var links = new[] { Environment.SpecialFolder.CommonPrograms, Environment.SpecialFolder.Programs }.SelectMany(f => {
          try { return Directory.GetFiles(Environment.GetFolderPath(f), "*.lnk", SearchOption.AllDirectories); }
          catch (IOException) { return new string[0]; } catch (UnauthorizedAccessException) { return new string[0]; }
        }).Where(l => Plain(Path.GetFileNameWithoutExtension(l)).Contains(n)).OrderBy(l => Path.GetFileName(l).Length).ToArray();
        if (links.Length > 0) what = links[0];
      }
    }
    var before = Windows(); var front = Native.GetForegroundWindow();
    try { Process.Start(what); }
    catch (System.ComponentModel.Win32Exception) { return Fail("no encontrado; prueba con la tecla win y escribe su nombre"); }
    for (int i = 0; i < 200 && !stopped; i++) {
      Thread.Sleep(50);
      var fresh = Windows().FirstOrDefault(h => !before.Contains(h));
      if (fresh != IntPtr.Zero) { Focus(fresh); Thread.Sleep(150); return Ok("ventana nueva: " + Title(fresh) + " (" + ProcessName(fresh) + ")"); }
      var now = Native.GetForegroundWindow();
      if (i > 15 && now != front && !Ours(now)) return Ok("en primer plano: " + Title(now) + " (" + ProcessName(now) + ")");
    }
    return Ok("lanzado, pero no apareció ninguna ventana nueva: comprueba la pantalla");
  }

  static void Send1(Native.INPUT i) {
    if (Native.SendInput(1, new[] { i }, Marshal.SizeOf(typeof(Native.INPUT))) != 1) throw new Exception("Windows bloqueó la entrada (¿ventana de administrador o UAC?)");
  }
  static void Key(ushort vk, ushort scan, bool up, bool unicode = false) {
    var i = new Native.INPUT { type = 1 };
    bool extended = vk >= 0x21 && vk <= 0x2E || vk == 0x5B;
    i.u.ki = new Native.KEYBDINPUT { vk = vk, scan = scan, flags = (uint)((up ? 2 : 0) | (unicode ? 4 : 0) | (extended ? 1 : 0)) };
    Send1(i);
    lock (HeldGate) { if (!unicode) { if (up) down.Remove(vk); else down.Add(vk); } }
  }
  static void Press(uint flags, int data = 0) { var i = new Native.INPUT { type = 0 }; i.u.mi = new Native.MOUSEINPUT { flags = flags, data = data }; Send1(i);
    lock (HeldGate) { if (flags == 2 || flags == 8) buttons |= flags; else if (flags == 4) buttons &= ~2u; else if (flags == 16) buttons &= ~8u; }
  }

  Point Screenpoint(Dict a, string x, string y) { return new Point(view.X + (int)(Int(a, x, 0) * scale), view.Y + (int)(Int(a, y, 0) * scale)); }
  Dict Mouse(Dict a) {
    if (!a.ContainsKey("x") || !a.ContainsKey("y")) return Fail("faltan coordenadas");
    var p = Screenpoint(a, "x", "y");
    if (!view.Contains(p)) return Fail("fuera de la pantalla");
    StepAside(p);
    Native.SetCursorPos(p.X, p.Y);
    Highlight(p, 44, 44, "");
    Thread.Sleep(40);
    if (UserMoved(p)) { Thread.Sleep(2000); return Fail("el usuario está usando el ratón; vuelve a mirar antes de actuar"); }
    if (stopped) return Fail("detenido");
    var kind = Str(a, "action");
    if (kind == "scroll") Press(0x800, Math.Max(-20, Math.Min(20, Int(a, "amount", -3))) * 120);
    else if (kind == "drag") {
      var q = Screenpoint(a, "x2", "y2");
      Press(2);
      try { for (int i = 1; i <= 20 && !stopped; i++) { Native.SetCursorPos(p.X + (q.X - p.X) * i / 20, p.Y + (q.Y - p.Y) * i / 20); Thread.Sleep(15); } }
      finally { Press(4); }
    } else {
      bool right = Str(a, "button") == "right";
      for (int i = 0; i < Math.Max(1, Math.Min(3, Int(a, "count", 1))) && !stopped; i++) { Press(right ? 8u : 2u); Press(right ? 16u : 4u); Thread.Sleep(30); }
    }
    Thread.Sleep(80);
    return Ok("hecho en " + Title(Native.GetForegroundWindow()));
  }

  Dict TypeText(string text) {
    var window = Native.GetForegroundWindow();
    if (window == IntPtr.Zero || Ours(window)) return Fail("activa primero la ventana de destino");
    if (text.Length > 1500) return Fail("máximo 1500 caracteres por acción");
    var mouse = Cursor.Position; var sent = 0;
    foreach (var c in text.Replace("\r\n", "\n")) {
      if (stopped) return Fail("detenido");
      if (UserMoved(mouse)) return Fail("el usuario intervino; dejé de escribir");
      if (Native.GetForegroundWindow() != window) return Fail("cambió la ventana mientras escribía");
      if (c == '\n' || c == '\t') { ushort vk = (ushort)(c == '\n' ? 13 : 9); Key(vk, 0, false); Key(vk, 0, true); }
      else { Key(0, c, false, true); Key(0, c, true, true); }
      if (++sent % 20 == 0) Thread.Sleep(5);
    }
    Thread.Sleep(60);
    return Ok("escrito; campo enfocado: " + Cut(Str(FocusedInfo(), "value"), 400));
  }

  Dict Combo(string combo) {
    var names = new Dictionary<string, int> { { "ctrl", 0x11 }, { "control", 0x11 }, { "alt", 0x12 }, { "shift", 0x10 }, { "win", 0x5B }, { "enter", 13 }, { "tab", 9 },
      { "esc", 27 }, { "escape", 27 }, { "backspace", 8 }, { "delete", 46 }, { "del", 46 }, { "supr", 46 }, { "space", 32 }, { "up", 38 }, { "down", 40 },
      { "left", 37 }, { "right", 39 }, { "home", 36 }, { "end", 35 }, { "pageup", 33 }, { "pagedown", 34 } };
    var keys = new List<ushort>();
    foreach (var part in combo.ToLowerInvariant().Split(new[] { '+' }, StringSplitOptions.RemoveEmptyEntries)) {
      var k = part.Trim(); int vk, f;
      if (names.TryGetValue(k, out vk)) keys.Add((ushort)vk);
      else if (k.Length > 1 && k[0] == 'f' && int.TryParse(k.Substring(1), out f) && f >= 1 && f <= 12) keys.Add((ushort)(0x6F + f));
      else if (k.Length == 1) keys.Add((ushort)(Native.VkKeyScan(k[0]) & 0xFF));
      else return Fail("tecla desconocida: " + k);
    }
    if (keys.Count == 0) return Fail("sin teclas");
    if (Ours(Native.GetForegroundWindow()) && !keys.Contains(0x5B)) return Fail("activa primero la ventana de destino");
    var held = new List<ushort>();
    try { foreach (var k in keys) { if (stopped) return Fail("detenido"); Key(k, 0, false); held.Add(k); } }
    finally { held.Reverse(); foreach (var k in held) Key(k, 0, true); }
    Thread.Sleep(keys.Contains(0x5B) ? 300 : 70);
    return Ok("pulsado; delante: " + Title(Native.GetForegroundWindow()));
  }

  // ---- real Windows checks of the action layer, without the model (CI and support) ----
  int SelfTest(string report) {
    var failures = 0;
    Action<string, bool> check = (name, ok) => { File.AppendAllText(report, (ok ? "PASS " : "FAIL ") + name + "\r\n"); if (!ok) failures++; };
    var h = Handle;  // Invoke needs it
    var worker = new Thread(delegate() {
      try {
        view = SystemInformation.VirtualScreen;
        check("abre el Bloc de notas", (bool)Open("bloc de notas")["ok"] && ProcessName(Native.GetForegroundWindow()) == "notepad");
        var notepad = Native.GetForegroundWindow();
        TypeText("hola freefall ñ 123");
        check("escribe y lo verifica leyendo el campo", Str(FocusedInfo(), "value").Contains("hola freefall ñ 123"));
        TypeText("\nsegunda instrucción");
        check("instrucciones consecutivas", Str(FocusedInfo(), "value").Contains("segunda instrucción"));
        Open("chrome");
        var until = DateTime.UtcNow.AddSeconds(10);
        while (DateTime.UtcNow < until && !Windows().Any(w => ProcessName(w) == "chrome")) Thread.Sleep(200);
        check("abre Chrome", Windows().Any(w => ProcessName(w) == "chrome"));
        check("vuelve al Bloc de notas", Focus(notepad) && ProcessName(Native.GetForegroundWindow()) == "notepad");
        check("captura de pantalla", Str(Observe(0), "jpeg").Length > 1000);
        var field = (Dict)Inspect(new Dict { { "action", "type" } })["focused"];
        check("inspecciona el campo enfocado", Str(field, "type") != "");
        var box = AutomationElement.FocusedElement.Current.BoundingRectangle;
        var at = Inspect(new Dict { { "action", "click" }, { "x", (int)((box.X + box.Width / 2 - view.X) / scale) }, { "y", (int)((box.Y + box.Height / 2 - view.Y) / scale) } });
        check("identifica el elemento bajo unas coordenadas", Str((Dict)at["target"], "type") != "");
        stopped = true;
        check("Detener bloquea nuevas acciones", !(bool)TypeText("NO")["ok"] && !Str(FocusedInfo(), "value").Contains("NO"));
      } catch (Exception e) { check(e.Message, false); }
      BeginInvoke((Action)Application.ExitThread);
    });
    worker.SetApartmentState(ApartmentState.MTA);
    worker.Start(); Application.Run();
    return failures == 0 ? 0 : 1;
  }

  [STAThread] static int Main(string[] args) {
    if (args.Length == 2 && args[0] == "--permtest") return PermissionTest(args[1]);
    if (args.Length == 2 && args[0] == "--voicetest") return VoiceTest(args[1]);
    Native.SetProcessDPIAware();
    Application.EnableVisualStyles();
    if (args.Length == 2 && args[0] == "--selftest") return new App().SelfTest(args[1]);
    bool first;
    using (new Mutex(true, "FreefallApp", out first)) { if (first) Application.Run(new App()); }
    return 0;
  }
}
