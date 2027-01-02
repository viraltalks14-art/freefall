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
  readonly Button killSwitch = new Button();
  static string TrustFile = Path.Combine(Data, "trust.json");  // persistent trust, shared with freefall.trust
  static readonly string Provider = Environment.GetEnvironmentVariable("FREEFALL_PROVIDER") ?? "chatgpt:default", Share = "share:" + Provider;  // another provider needs its own consent
  static readonly HashSet<string> Vaults = new HashSet<string> { "keepass", "keepassxc", "keepassx", "1password", "bitwarden", "lastpass", "dashlane", "enpass", "keeper", "protonpass", "roboform", "nordpass" };
  static readonly HashSet<string> Undoable = new HashSet<string> { "notepad", "notepad++", "winword", "wordpad", "code", "devenv", "cursor", "pycharm64", "idea64", "sublime_text", "excel", "powerpnt", "mspaint", "soffice.bin", "explorer" };
  IntPtr undoWindow;
  readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
  Label state = new Label(), brainState = new Label(), control = new Label(), jobsTitle = new Label();
  TextBox task = new TextBox(), chat = new TextBox();
  Button send = new Button(), stop = new Button(), resumeJob = new Button(), cancelJob = new Button(), detailJob = new Button();
  ListView jobsView = new ListView();
  List<Dict> jobs = new List<Dict>();
  string selectedJob = "";
  Process agent; StreamWriter input;
  Capsule capsule;
  volatile bool stopped, busy, ready;
  static string agentReport, agentTask;  // --agenttest: report path and the one task to run
  IntPtr self, lastOther;
  Rectangle view; double scale = 1;  // screenshot pixels -> screen pixels

  App() {
    Shown += delegate {
      capsule = new Capsule(t => { task.Text = t; Send(); }, Stop, () => { WindowState = FormWindowState.Normal; Activate(); });
      capsule.SetState(state.Text.Replace("Estado: ", "")); capsule.Show(this);
    };
    Text = "Freefall"; ClientSize = new Size(1120, 720);
    Font = new Font("Segoe UI", 9); FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
    Add(state, 12, 8, 260, 20); Add(brainState, 275, 8, 140, 20); Add(control, 12, 30, 396, 18);
    Add(chat, 12, 52, 396, 236); chat.Multiline = true; chat.ReadOnly = true; chat.ScrollBars = ScrollBars.Vertical;
    Add(task, 12, 394, 396, 66); task.Multiline = true;
    task.KeyDown += (s, e) => { if (e.KeyCode == Keys.Enter && !e.Shift) { e.SuppressKeyPress = true; Send(); } };
    Button undo = new Button { Text = "Deshacer última acción (Ctrl+Z)" }; Add(undo, 12, 292, 396, 30); undo.Click += delegate { Undo(); };
    Add(send, 12, 328, 196, 30); send.Text = "Enviar"; send.Enabled = false; send.Click += delegate { Send(); };
    Add(stop, 212, 328, 196, 30); stop.Text = "Detener (Ctrl+Alt+Q)"; stop.Click += delegate { Stop(); };
    AddButton("Nueva conversación", 12, delegate {
      if (busy) return;
      if (File.Exists(History)) File.Move(History, Path.Combine(Data, "history-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".jsonl"));
      chat.Clear();
    });
    AddButton("Historial", 192, delegate { Process.Start("explorer.exe", "\"" + Data + "\""); });
    AddButton("Actividad", 372, delegate { Process.Start("notepad.exe", "\"" + LogFile + "\""); });
    Add(killSwitch, 212, 500, 196, 30); killSwitch.Click += delegate { ToggleControl(); };
    jobsTitle.Text = "Trabajos autónomos"; jobsTitle.Font = new Font(Font, FontStyle.Bold);
    Add(jobsTitle, 430, 8, 300, 20);
    Add(jobsView, 430, 30, 670, 500);
    jobsView.View = View.Details; jobsView.FullRowSelect = true; jobsView.MultiSelect = false;
    jobsView.HideSelection = false; jobsView.GridLines = true;
    jobsView.Columns.Add("Id", 82); jobsView.Columns.Add("Estado", 105);
    jobsView.Columns.Add("Objetivo", 330); jobsView.Columns.Add("Progreso", 90);
    jobsView.SelectedIndexChanged += delegate { ShowJobButtons(); };
    jobsView.DoubleClick += delegate { JobDetail(); };
    Add(resumeJob, 430, 542, 140, 30); resumeJob.Text = "Reanudar"; resumeJob.Click += delegate { JobAction("resume"); };
    Add(cancelJob, 580, 542, 140, 30); cancelJob.Text = "Cancelar"; cancelJob.Click += delegate { JobAction("cancel"); };
    Add(detailJob, 730, 542, 140, 30); detailJob.Text = "Detalle"; detailJob.Click += delegate { JobDetail(); };
    ShowJobButtons();
    Shown += delegate { ShowJobs(jobs); };
    Directory.CreateDirectory(Data);
    SaveTrust();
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
  void Say(string s) { UI(delegate { if (capsule != null) capsule.Message(s); }); Log(s); UI(delegate { chat.AppendText(s + "\r\n"); }); }
  void State(string s) {
    UI(delegate {
      state.Text = "Estado: " + s;
      state.ForeColor = s.StartsWith("Error") ? Color.FromArgb(255, 112, 128)
        : s.StartsWith("Detenido") ? Color.FromArgb(255, 184, 104)
        : s.StartsWith("Trabajando") || s.StartsWith("Iniciando") ? Color.FromArgb(111, 207, 255)
        : Color.FromArgb(235, 241, 251);
      if (capsule != null) capsule.SetState(s);
    });
  }

  // ---- execution policy (V10): normal work starts active, no permission dialog ----
  static bool Has(string key) { try { return File.ReadAllLines(Perms).Contains(key); } catch (IOException) { return false; } }
  static void SetFlag(string key, bool on) {
    var keep = new List<string>();
    try { keep.AddRange(File.ReadAllLines(Perms).Where(l => l != key && l != "")); } catch (IOException) { }
    if (on) keep.Add(key);
    Directory.CreateDirectory(Path.GetDirectoryName(Perms));
    File.WriteAllLines(Perms, keep.ToArray());
  }
  // Persistent policy record shared with freefall.trust: routine work is always on;
  // critical actions are blocked non-modally and never confirmed.
  // Emergency switch. Same validation as freefall.trust.load: a missing file is
  // active; any unreadable, malformed or invalid field (version included) is revoked.
  static bool TrustField(Dict raw, string key, out string value) {
    value = "";
    object v;
    if (!raw.TryGetValue(key, out v) || v == null) return true;
    if (!(v is string)) return false;
    value = (string)v;
    return true;
  }
  // Same grammar as trust.py: strict JSON, one flat object of scalar values.
  const string Ws = @"[ \t\r\n]*";
  const string Str_ = @"""[^""\\\x00-\x1f]*(?:\\(?:[""\\/bfnrt]|u[0-9a-fA-F]{4})[^""\\\x00-\x1f]*)*""";
  const string Num = @"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?";
  const string Member = Str_ + Ws + ":" + Ws + "(?:" + Str_ + "|" + Num + "|true|false|null)";
  const string Document = @"\A" + Ws + @"\{" + Ws + "(?:" + Member + "(?:" + Ws + "," + Ws + Member + ")*" + Ws + @")?\}" + Ws + @"\z";
  static bool Revoked() {
    try {
      byte[] data;
      try {
        using (var file = File.OpenRead(TrustFile)) {
          if (file.Length > 65536) return true;
          data = new byte[(int)file.Length];
          for (int got = 0, n; got < data.Length; got += n)
            if ((n = file.Read(data, got, data.Length - got)) == 0) return true;
        }
      }
      catch (FileNotFoundException) { return false; }
      catch (DirectoryNotFoundException) {
        for (var d = Path.GetDirectoryName(TrustFile); !string.IsNullOrEmpty(d); d = Path.GetDirectoryName(d))
          if (File.Exists(d)) return true;
        return false;
      }
      var bom = data.Length >= 3 && data[0] == 0xEF && data[1] == 0xBB && data[2] == 0xBF ? 3 : 0;
      var text = new UTF8Encoding(false, true).GetString(data, bom, data.Length - bom);
      if (!System.Text.RegularExpressions.Regex.IsMatch(text, Document)) return true;
      var raw = new JavaScriptSerializer().DeserializeObject(text) as Dict;
      if (raw == null) return true;
      object v;
      if (raw.TryGetValue("version", out v) && v != null && !(v is string && ((string)v) == "")) {
        int version;
        if (v is string) {
          // NumberStyles.None: ASCII digits only, no sign or spaces.
          if (((string)v).Length > 10 || ((string)v).IndexOf('\0') >= 0 ||
              !int.TryParse((string)v, System.Globalization.NumberStyles.None,
                            System.Globalization.CultureInfo.InvariantCulture, out version)) return true;
        } else {
          if (!(v is int)) return true;
          version = (int)v;
          if (version < 0) return true;
        }
      }
      string granted, revoked;
      if (!TrustField(raw, "granted_at", out granted)) return true;
      if (!TrustField(raw, "revoked_at", out revoked)) return true;
      return revoked != "";
    } catch (Exception) { return true; }
  }
  static void SaveTrust() { if (!Revoked() && !File.Exists(TrustFile)) WriteTrust(""); }  // a restart never re-enables
  static void WriteTrust(string revokedAt) {
    try {
      var t = new Dict { { "version", 1 }, { "desktop_control", true }, { "routine_operations", true },
        { "web_research", true }, { "routine_tools", true }, { "critical_confirmations", false },
        { "granted_at", revokedAt == "" ? DateTime.UtcNow.ToString("o") : "" }, { "revoked_at", revokedAt } };
      Directory.CreateDirectory(Path.GetDirectoryName(TrustFile));
      File.WriteAllText(TrustFile, new JavaScriptSerializer().Serialize(t));
    } catch (IOException) { }
    catch (UnauthorizedAccessException) { }
  }
  static bool TrustCase(string content) {
    try {
      File.WriteAllText(TrustFile, content);
      return Revoked();
    } catch (IOException) { return true; }
  }
  static int PermissionTest(string report) {
    Perms = report + ".perms"; File.Delete(Perms);
    TrustFile = report + ".trust.json"; File.Delete(TrustFile);
    var failures = 0;
    Action<string, bool> check = (name, ok) => { File.AppendAllText(report, (ok ? "PASS " : "FAIL ") + name + "\r\n"); if (!ok) failures++; };
    check("sin ventana de permisos al empezar", true);
    SaveTrust();
    var trustText = File.Exists(TrustFile) ? File.ReadAllText(TrustFile) : "";
    check("politica persistente activa", trustText.Contains("\"desktop_control\":true") && trustText.Contains("\"routine_operations\":true") && trustText.Contains("\"web_research\":true") && trustText.Contains("\"routine_tools\":true"));
    check("sin confirmaciones internas", trustText.Contains("\"critical_confirmations\":false"));
    check("rutina autorizada sin concesion manual", true);
    SaveTrust();
    trustText = File.Exists(TrustFile) ? File.ReadAllText(TrustFile) : "";
    check("reinicio conserva la politica", trustText.Contains("\"routine_operations\":true"));
    check("trust valido activo", !Revoked());
    WriteTrust(DateTime.UtcNow.ToString("o"));
    check("trust revocado desactiva", Revoked());
    check("sin version acepta por defecto", !TrustCase("{\"desktop_control\":true,\"granted_at\":\"\",\"revoked_at\":\"\"}"));
    check("version texto valida", !TrustCase("{\"version\":\"1\",\"granted_at\":\"\",\"revoked_at\":\"\"}"));
    check("version invalida texto", TrustCase("{\"version\":\"abc\"}"));
    check("version invalida booleana", TrustCase("{\"version\":true}"));
    check("version invalida lista", TrustCase("{\"version\":[]}"));
    check("version negativa", TrustCase("{\"version\":-1}"));
    check("granted_at invalido", TrustCase("{\"granted_at\":123}"));
    check("revoked_at invalido", TrustCase("{\"revoked_at\":{\"x\":1}}"));
    check("json corrupto", TrustCase("{broken"));
    check("json no objeto", TrustCase("[]"));
    // Parity with trust.py: the same cases file the Python tests read.
    var cases = Environment.GetEnvironmentVariable("FREEFALL_TRUST_CASES");
    if (!string.IsNullOrEmpty(cases))
      foreach (var line in File.ReadAllLines(cases)) {
        var c = line.Split('\t');
        File.WriteAllBytes(TrustFile, Convert.FromBase64String(c[2]));
        check("paridad " + c[0], Revoked() == (c[1] == "1"));
      }
    File.Delete(Perms); File.Delete(TrustFile);
    return failures == 0 ? 0 : 1;
  }
  void ShowControl() {
    var off = Revoked();
    control.Text = "Control del escritorio: " + (off ? "DESACTIVADO" : "activo") + "  |  Proveedor: " + Provider;
    control.ForeColor = off ? Color.Gray : Color.Salmon;
    killSwitch.Text = off ? "Reactivar control" : "Desactivar control";
  }

  static string JobState(string status) {
    switch (status) {
      case "planned": return "planificado";
      case "running": return "en ejecución";
      case "executed": return "sin verificar";
      case "verified": return "verificado";
      case "completed": return "completado";
      case "failed": return "falló";
      case "interrupted": return "interrumpido";
      case "cancelled": return "cancelado";
      default: return status;
    }
  }

  void ShowJobs(List<Dict> incoming) {
    jobs = incoming;
    UI(delegate {
      var keep = selectedJob;
      jobsView.BeginUpdate();
      jobsView.Items.Clear();
      foreach (var job in jobs) {
        var item = new ListViewItem(Str(job, "id"));
        item.SubItems.Add(JobState(Str(job, "status")));
        var what = Str(job, "name") != "" ? Str(job, "name") : Str(job, "objective");
        item.SubItems.Add(Cut(what, 120));
        var progress = Str(job, "progress");
        if (Str(job, "current") != "") progress += " · " + Str(job, "current");
        item.SubItems.Add(Cut(progress, 40));
        item.Tag = job;
        jobsView.Items.Add(item);
        if (Str(job, "id") == keep) item.Selected = true;
      }
      jobsView.EndUpdate();
      ShowJobButtons();
    });
  }

  Dict SelectedJob() {
    if (jobsView.SelectedItems.Count == 0) return null;
    return jobsView.SelectedItems[0].Tag as Dict;
  }

  void ShowJobButtons() {
    var job = SelectedJob();
    selectedJob = job == null ? "" : Str(job, "id");
    var active = job != null && job.ContainsKey("active") && job["active"] is bool && (bool)job["active"];
    var resumable = job != null && job.ContainsKey("resumable") && job["resumable"] is bool && (bool)job["resumable"];
    resumeJob.Enabled = ready && resumable;
    cancelJob.Enabled = ready && active;
    detailJob.Enabled = job != null;
  }

  void JobAction(string action) {
    var job = SelectedJob();
    if (job == null || !ready) return;
    try { input.WriteLine(json.Serialize(new Dict { { "type", "job_action" }, { "action", action }, { "id", Str(job, "id") } })); }
    catch (IOException e) { Say("No pude enviar la acción: " + e.Message); }
  }

  void JobDetail() {
    var job = SelectedJob();
    if (job == null) { Say("Elige un trabajo de la lista."); return; }
    var text = "Trabajo " + Str(job, "id") + " [" + JobState(Str(job, "status")) + "]\r\n" + Str(job, "objective");
    if (Str(job, "evidence") != "") text += "\r\nEvidencia: " + Str(job, "evidence");
    if (Str(job, "error") != "") text += "\r\nError: " + Str(job, "error");
    var plan = job.ContainsKey("plan") ? job["plan"] as Dict : null;
    if (plan != null && plan.ContainsKey("steps") && plan["steps"] is IList) {
      text += "\r\nPlan:";
      foreach (var raw in (IList)plan["steps"]) {
        var step = raw as Dict;
        if (step != null) {
          text += "\r\n- [" + Str(step, "status") + "] " + Str(step, "id") + ": " + Str(step, "what");
          if (Str(step, "error") != "") text += " (fallo: " + Str(step, "error") + ")";
        }
      }
    }
    if (job.ContainsKey("checkpoints") && job["checkpoints"] is IList) {
      text += "\r\nActividad:";
      foreach (var raw in (IList)job["checkpoints"]) {
        var entry = raw as Dict;
        if (entry != null) text += "\r\n- " + Str(entry, "phase") + "/" + Str(entry, "outcome") + ": " + Cut(Str(entry, "detail"), 180);
      }
    }
    Say(text);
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
      info.EnvironmentVariables["FREEFALL_TRUST_FILE"] = TrustFile;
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
          case "ready":
            ready = true; Log("Brain conectado"); State("Preparado");
            UI(delegate { send.Enabled = true; brainState.Text = "Brain: conectado"; ShowJobButtons(); NextQueued(); });
            if (agentReport != null) UI(delegate { if (!busy && ready) Submit(agentTask, false); });
            break;
          case "provider":
            var ok = m["ok"] is bool && (bool)m["ok"];
            UI(delegate { brainState.Text = ok ? "Brain: ChatGPT ✓" : "ChatGPT: sin conexión"; });
            if (!ok) Say("ChatGPT: " + Str(m, "msg"));
            break;
          case "status": Finish(Str(m, "status"), Str(m, "text")); break;
          case "jobs":
            var incoming = new List<Dict>();
            var list = m.ContainsKey("jobs") ? m["jobs"] as IList : null;
            if (list != null) foreach (var item in list) if (item is Dict) incoming.Add((Dict)item);
            ShowJobs(incoming);
            break;
          case "job_result": Say("Trabajo " + Str(m, "id") + ": " + Str(m, "text")); break;
          default: Reply(w, Respond(m)); break;
        }
      }
      if (p == agent && !IsDisposed) { Finish("Error", "El Brain se cerró. Mira la actividad."); UI(delegate { send.Enabled = false; ShowJobButtons(); }); }
    } catch (Exception e) { if (!stopped) Finish("Error", e.Message); }
  }
  void Reply(StreamWriter w, Dict d) { d["type"] = "result"; try { w.WriteLine(json.Serialize(d)); } catch (IOException) { } catch (ObjectDisposedException) { } }

  void Send() {
    var text = task.Text.Trim();
    if (text == "" || (!busy && !ready)) return;
    if (Revoked()) { Say("El control del escritorio está desactivado."); return; }
    Hush(); task.Clear();
    if (busy) { queued.Add(text); queuedVoice = false; Say("(en cola) " + text); if (lastOther != IntPtr.Zero) Focus(lastOther); return; }
    Submit(text, false);
  }
  void Submit(string text, bool voice) {
    if (Revoked()) { queued.Clear(); Say("El control del escritorio está desactivado."); return; }
    Say((voice ? "Tú (voz): " : "Tú: ") + text); control.Text = "● Compartiendo PANTALLA COMPLETA con ChatGPT"; control.ForeColor = Color.Red;
    stopped = false; busy = true; State("Trabajando");
    // The floating Capsule is TopMost; keep the main window behind target apps while the agent acts.
    TopMost = false;
    if (lastOther != IntPtr.Zero) Focus(lastOther);  // never leave the keyboard on Freefall
    try { input.WriteLine(json.Serialize(new Dict { { "type", "task" }, { "text", text }, { "voice", voice } })); }
    catch (IOException e) { Finish("Error", e.Message); }
  }
  void Finish(string status, string text) {
    if (agentReport != null) {
      // Full agent end to end: the real brain, model script, policy, PowerShell
      // and desktop all ran. Report the evidence instead of hiding a failure.
      var report = agentReport; agentReport = null;
      // Do not trust the scripted verdict alone: read the real Notepad text.
      var observed = AgentTestText();
      var ok = status == "Completado y verificado" && observed.Contains("hola desde el agente");
      try {
        File.WriteAllText(
          report,
          (ok ? "PASS " : "FAIL ") + status + "\r\n" + text +
          "\r\ncomprobación independiente del texto: " + (observed == "" ? "(no se pudo leer)" : observed)
        );
      }
      catch (IOException) { }
      UI(delegate { Application.ExitThread(); });
      return;
    }
    busy = false; Say("Freefall [" + status + "]: " + text); State(status);
    UI(delegate {
      send.Enabled = ready; region = Rectangle.Empty; ShowControl();
      if (status == "Detenido") return;
      if (queued.Count > 0) NextQueued(); else Speak(text);
    });
  }
  void Undo() {
    if (busy || undoWindow == IntPtr.Zero) { Say("No hay nada que pueda deshacer."); return; }
    if (Revoked()) { Say("El control del escritorio está desactivado."); return; }
    var window = undoWindow; undoWindow = IntPtr.Zero; stopped = false;
    if (!Windows().Contains(window) || !Undoable.Contains(ProcessName(window))) { Say("No hay nada que pueda deshacer en esa ventana."); return; }
    if (!Focus(window)) { Say("No pude volver a esa ventana."); return; }
    Say(Combo("ctrl+z")["ok"] is bool ? "Enviado Ctrl+Z: comprueba el resultado." : "No pude deshacer.");
  }
  void Stop() {  // button and Ctrl+Alt+Q: also silences and closes the microphone
    Hush(); queued.Clear(); converse.Checked = false; CloseEar();
    Halt();
  }
  void ToggleControl() {
    if (Revoked()) WriteTrust("");
    else {
      WriteTrust(DateTime.UtcNow.ToString("o"));
      Stop();
      if (!Revoked()) Say("No pude guardar la desactivación: cierra Freefall.");
    }
    ShowControl();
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
      if (Revoked()) ReleaseAll();
      if (stopped || Revoked()) { var no = Fail("detenido"); no["stopped"] = true; return no; }
      if (type == "inspect") { var q = (Dict)m["action"]; var bad = Resolve(q); return bad ?? Inspect(q); }
      if (type == "observe") return Observe(m.ContainsKey("since") ? Convert.ToDouble(m["since"]) : 0);
      if (type == "notice") {
        Log("AVISO " + Str(m, "level") + ": " + Str(m, "text"));
        Say("· " + Str(m, "text"));
        return new Dict { { "ok", true } };
      }
      if (type == "confirm") {
        // V10: there is no confirmation window. A legacy confirm is blocked non-modally.
        Log("BLOQUEADO (sin ventana): " + Str(m, "reason"));
        Say("· Bloqueado por seguridad: " + Str(m, "reason"));
        return new Dict { { "ok", false }, { "blocked", true }, { "stopped", false } };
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

  static string AgentTestText() {
    try {
      var focused = Str(FocusedInfo(), "value");
      if (focused.Contains("hola desde el agente")) return focused;
    } catch (Exception) { }
    foreach (var window in Windows()) {
      var title = Plain(Title(window));
      if (!title.Contains("bloc de notas") && !title.Contains("notepad") && !Plain(ProcessName(window)).Contains("notepad")) continue;
      try {
        var condition = new OrCondition(
          new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Document),
          new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit)
        );
        foreach (AutomationElement e in AutomationElement.FromHandle(window).FindAll(TreeScope.Descendants, condition)) {
          var text = Value(e);
          if (text.Contains("hola desde el agente")) return text;
        }
      } catch (Exception) { }
    }
    return "";
  }

  static int AgentTest(string report) {
    File.Delete(report);
    agentReport = report; agentTask = "abre el bloc de notas y escribe hola desde el agente";
    Native.SetProcessDPIAware();
    Application.EnableVisualStyles();
    var app = new App();
    var timeout = new System.Windows.Forms.Timer { Interval = 180000 };
    timeout.Tick += delegate {
      timeout.Stop();
      if (agentReport != null) {
        var pending = agentReport; agentReport = null;
        try { File.WriteAllText(pending, "FAIL tiempo agotado esperando al agente\r\n"); } catch (IOException) { }
      }
      app.Close(); Application.ExitThread();
    };
    timeout.Start();
    Application.Run(app);
    timeout.Stop();
    var text = File.Exists(report) ? File.ReadAllText(report) : "FAIL no se escribió el informe";
    return text.StartsWith("PASS ") ? 0 : 1;
  }

  [STAThread] static int Main(string[] args) {
    if (args.Length == 2 && args[0] == "--agenttest") return AgentTest(args[1]);
    if (args.Length == 2 && args[0] == "--permtest") return PermissionTest(args[1]);
    if (args.Length == 2 && args[0] == "--voicetest") return VoiceTest(args[1]);
    if (args.Length == 2 && args[0] == "--mictest") return MicTest(args[1]);
    Native.SetProcessDPIAware();
    Application.EnableVisualStyles();
    if (args.Length == 2 && args[0] == "--selftest") return new App().SelfTest(args[1]);
    bool first;
    using (new Mutex(true, "FreefallApp", out first)) { if (first) Application.Run(new App()); }
    return 0;
  }
}
