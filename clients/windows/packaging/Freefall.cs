// Small window over freefall-windows.exe. C# 5: built by the .NET Framework csc.
using System; using System.Collections.Generic; using System.Globalization; using System.Text.RegularExpressions; using System.Windows.Automation; using System.Diagnostics; using System.Drawing; using System.IO; using System.Linq;
using System.Security.Cryptography; using System.Text; using System.Threading; using System.Windows.Forms;

class App : Form {
  static string Here = AppDomain.CurrentDomain.BaseDirectory;
  static string LogFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Freefall", "app.log");
  Label state = new Label(), brainState = new Label();
  IntPtr target; TextBox task = new TextBox(), log = new TextBox();
  Button send = new Button(), stop = new Button(), open = new Button();
  Process brain, client; bool stopped;

  [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);

  App() {
    Text = "Freefall"; ClientSize = new Size(420, 440); Font = new Font("Segoe UI", 9);
    FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
    Add(state, 12, 10, 240, 20); Add(brainState, 260, 10, 148, 20);
    Add(task, 12, 368, 396, 60); task.Multiline = true;
    task.KeyDown += (s, e) => { if (e.KeyCode == Keys.Enter && !e.Shift) { e.SuppressKeyPress = true; if (send.Enabled) Send(); } };
    Add(send, 12, 330, 130, 30); send.Text = "Enviar"; send.Enabled = false; send.Click += delegate { Send(); };
    Add(stop, 148, 330, 130, 30); stop.Text = "Detener"; stop.Click += delegate { stopped = true; Kill(client); };
    Add(open, 284, 330, 124, 30); open.Text = "Abrir registro"; open.Click += delegate { Process.Start("notepad.exe", "\"" + LogFile + "\""); };
    Add(log, 12, 36, 396, 286); log.Multiline = true; log.ReadOnly = true; log.ScrollBars = ScrollBars.Vertical;
    Directory.CreateDirectory(Path.GetDirectoryName(LogFile));
    Shown += delegate { new Thread(StartBrain) { IsBackground = true }.Start(); };
    FormClosing += delegate { Kill(client); Kill(brain); };
  }
  void Add(Control c, int x, int y, int w, int h) { c.SetBounds(x, y, w, h); Controls.Add(c); }
  void UI(Action a) { if (!IsDisposed && IsHandleCreated) BeginInvoke(a); }
  void Say(string s) { try { File.AppendAllText(LogFile, DateTime.Now.ToString("s") + " " + s + "\r\n"); } catch (IOException) { } UI(delegate { log.AppendText(s + "\r\n"); }); }
  void State(string s) { UI(delegate { state.Text = "Estado: " + s; }); }

  static ProcessStartInfo Info(string exe, string args) {
    var i = new ProcessStartInfo(exe, args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
      RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
    i.EnvironmentVariables["FREEFALL_UI"] = "1";
    return i;
  }
  static string Client { get { return Path.Combine(Here, @"bin\freefall-windows.exe"); } }
  static int Probe() { using (var p = Process.Start(Info(Client, "--fake"))) { p.OutputDataReceived += delegate { }; p.ErrorDataReceived += delegate { }; p.BeginOutputReadLine(); p.BeginErrorReadLine(); p.WaitForExit(); return p.ExitCode; } }

  void StartBrain() {
    try {
      State("Iniciando"); 
      var first = Probe();
      if (first != 1) throw new Exception(first == 0 || first == 3 ? "Ya hay un Brain abierto. Ciérralo y vuelve a abrir Freefall." : "El cliente falló (código " + first + ").");
      var bytes = new byte[32]; using (var r = RandomNumberGenerator.Create()) r.GetBytes(bytes);
      // Inherited by the brain and by every client this window starts.
      Environment.SetEnvironmentVariable("FREEFALL_OWNER_TOKEN", BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant());
      Environment.SetEnvironmentVariable("FREEFALL_OWNER_BRAIN", "ws://127.0.0.1:8765/v1/session");
      Environment.SetEnvironmentVariable("FREEFALL_PROVIDER", "chatgpt:default");
      Environment.SetEnvironmentVariable("FREEFALL_DECIDER", "local");
      brain = Start(Info("cmd.exe", "/d /s /c \"\"" + Path.Combine(Here, "freefall-brain.cmd") + "\" --only-named-hosted\""));
      for (int n = 0; n < 60 && !brain.HasExited; n++) {
        Thread.Sleep(1000);
        if (Probe() == 0) { Say("Brain conectado"); State("Preparado"); UI(delegate { brainState.Text = "Brain: conectado"; send.Enabled = true; }); return; }
      }
      throw new Exception("El Brain no arrancó. Mira el registro.");
    } catch (Exception e) { State("Error"); Say(e.Message); }
  }

  Process Start(ProcessStartInfo info) {
    var p = new Process { StartInfo = info };
    DataReceivedEventHandler line = (s, e) => {
      if (e.Data == null) return;
      if (e.Data.StartsWith("@@ASK@@ ")) { UI(delegate { Ask(p, e.Data.Substring(8).Replace('\u001f', '\n')); }); return; }
      Say(e.Data);
    };
    p.OutputDataReceived += line; p.ErrorDataReceived += line;
    p.Start(); p.BeginOutputReadLine(); p.BeginErrorReadLine();
    return p;
  }

  // The client's own consent question; what the user types goes back unchanged.
  void Ask(Process p, string question) {
    using (var d = new Form { Text = "Freefall pide permiso", ClientSize = new Size(440, 260), StartPosition = FormStartPosition.CenterParent, TopMost = true }) {
      var q = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Text = question.Replace("\n", "\r\n") };
      var a = new TextBox(); var ok = new Button { Text = "Responder", DialogResult = DialogResult.OK };
      q.SetBounds(10, 10, 420, 170); a.SetBounds(10, 190, 420, 24); ok.SetBounds(300, 222, 130, 28);
      d.Controls.AddRange(new Control[] { q, a, ok }); d.ActiveControl = a;
      var answer = d.ShowDialog(this) == DialogResult.OK ? a.Text : "";
      SetForegroundWindow(target);
      try { p.StandardInput.WriteLine(answer); p.StandardInput.Flush(); } catch (IOException) { }
    }
  }

  static string Quote(string s) {  // Windows argv rules
    var b = new StringBuilder("\""); int slashes = 0;
    foreach (var c in s) {
      if (c == '\\') { slashes++; continue; }
      b.Append('\\', c == '"' ? slashes * 2 + 1 : slashes).Append(c); slashes = 0;
    }
    return b.Append('\\', slashes * 2).Append('"').ToString();
  }

  // Never opened or driven: shells and system editors would widen the scope.
  static readonly string[] Blocked = { "powershell", "pwsh", "cmd", "terminal", "windowsterminal", "simbolo del sistema", "command prompt",
    "regedit", "registro", "registry", "uninstall", "desinstalar", "freefall" };

  static string Plain(string s) {  // lower case, no accents
    return new string(s.Normalize(NormalizationForm.FormD).Where(c => CharUnicodeInfo.GetUnicodeCategory(c) != UnicodeCategory.NonSpacingMark).ToArray()).ToLowerInvariant();
  }
  static bool Has(string text, string word) { return Regex.IsMatch(text, @"(?<!\w)" + Regex.Escape(word) + @"(?!\w)"); }

  static string DefaultBrowser() {
    var id = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice", "ProgId", null) as string;
    var command = id == null ? null : Microsoft.Win32.Registry.GetValue(@"HKEY_CLASSES_ROOT\" + id + @"\shell\open\command", "", null) as string;
    var m = Regex.Match(command ?? "", "^\"?(.+?\\.exe)", RegexOptions.IgnoreCase);
    return m.Success ? m.Groups[1].Value : null;
  }

  // The app named first in the text: {what to start, name to recognise its window}. Null if none.
  static string[] FindApp(string text) {
    var t = Plain(text); var found = new List<Tuple<int, int, string[]>>();
    Action<string, string, string> add = (word, path, name) => {
      if (path != null && Has(t, word) && !Blocked.Any(b => Has(Plain(word), b))) found.Add(Tuple.Create(t.IndexOf(word), -word.Length, new[] { path, name }));
    };
    var system = Environment.SystemDirectory;
    add("bloc de notas", Path.Combine(system, "notepad.exe"), "notepad");
    add("notepad", Path.Combine(system, "notepad.exe"), "notepad");
    add("paint", Path.Combine(system, "mspaint.exe"), "mspaint");
    var browser = DefaultBrowser();
    if (browser != null) add("navegador", browser, Path.GetFileNameWithoutExtension(browser).ToLowerInvariant());
    foreach (var folder in new[] { Environment.SpecialFolder.CommonPrograms, Environment.SpecialFolder.Programs })
      try {
        foreach (var link in Directory.GetFiles(Environment.GetFolderPath(folder), "*.lnk", SearchOption.AllDirectories)) {
          var name = Plain(Path.GetFileNameWithoutExtension(link));
          if (name.Length > 2) add(name, link, name);
        }
      } catch (Exception e) { if (!(e is IOException || e is UnauthorizedAccessException)) throw; }
    return found.OrderBy(f => f.Item1).ThenBy(f => f.Item2).Select(f => f.Item3).FirstOrDefault();
  }

  static Process[] Windows() {
    return Process.GetProcesses().Where(p => p.MainWindowHandle != IntPtr.Zero && p.MainWindowTitle != "" && p.Id != Process.GetCurrentProcess().Id).ToArray();
  }

  Process Open(string[] app) {
    Func<Process, bool> match = p => { var n = Plain(p.ProcessName); return n == app[1] || Has(app[1], n) || Has(Plain(p.MainWindowTitle), app[1]); };
    var before = Windows(); var window = before.FirstOrDefault(match);
    if (window == null) {
      Say("Abriendo " + app[1] + "…");
      Process.Start(app[0]);
      var old = new HashSet<IntPtr>(before.Select(p => p.MainWindowHandle));
      for (int n = 0; n < 60 && window == null && !stopped; n++) {
        Thread.Sleep(250);
        var now = Windows();
        // A new window counts only if it is the app's: never adopt an unrelated one.
        window = now.FirstOrDefault(p => !old.Contains(p.MainWindowHandle) && match(p));
      }
    }
    if (window == null || Blocked.Contains(Plain(window.ProcessName))) return null;
    Thread.Sleep(700);
    target = window.MainWindowHandle; SetForegroundWindow(target);
    return window;
  }

  // How often `wanted` shows in the window's text fields (UI Automation).
  static int Count(IntPtr window, string wanted) {
    try {
      var fields = AutomationElement.FromHandle(window).FindAll(TreeScope.Descendants, new OrCondition(
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Document),
        new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit)));
      int total = 0;
      foreach (AutomationElement field in fields) {
        if (field.Current.IsPassword) continue;
        object pattern; var text = "";
        if (field.TryGetCurrentPattern(TextPattern.Pattern, out pattern)) text = ((TextPattern)pattern).DocumentRange.GetText(100000);
        else if (field.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)) text = ((ValuePattern)pattern).Current.Value;
        total += Regex.Matches(text, Regex.Escape(wanted)).Count;
      }
      return total;
    } catch (Exception) { return -1; }  // unreadable: never counts as verified
  }

  // "luego"/"después" starts a new step only when what follows names another app.
  static List<Tuple<string, string[]>> Plan(string text) {
    var steps = new List<Tuple<string, string[]>>();
    foreach (var part in Regex.Split(text, @"(?=\b(?:luego|despu[eé]s)\b)", RegexOptions.IgnoreCase).Where(p => p.Trim() != "")) {
      var app = FindApp(part);
      if (app == null && steps.Count > 0) steps[steps.Count - 1] = Tuple.Create(steps[steps.Count - 1].Item1 + part, steps[steps.Count - 1].Item2);
      else steps.Add(Tuple.Create(part.Trim(), app));
    }
    return steps;
  }

  void Send() {
    var text = task.Text.Replace("\r\n", " ").Trim();
    if (text == "") return;
    task.Clear(); Say("Tú: " + text);
    send.Enabled = false; stopped = false; State("Trabajando");
    new Thread(delegate() {
      var result = "Error (mira la actividad)";
      try { result = Run(text); } catch (Exception e) { Say(e.Message); }
      State(stopped ? "Detenido" : result); UI(delegate { send.Enabled = true; });
    }) { IsBackground = true }.Start();
  }

  string Run(string text) {
    var steps = Plan(text); bool verified = true;
    if (steps.Count == 0 || steps.Any(s => s.Item2 == null)) { Say("Dime en qué aplicación, por ejemplo: «abre el Bloc de notas y escribe hola»."); return "Preparado"; }
    foreach (var step in steps) {
      if (stopped) return "Detenido";
      var window = Open(step.Item2);
      if (window == null) { Say("No pude abrir o reconocer la ventana de " + step.Item2[1] + "."); return "Error"; }
      var m = Regex.Match(step.Item1, "\\bescribe\\s+[«\"“]?(.+?)[»\"”]?(?:\\s+en\\s+(?:el\\s+|la\\s+)?(?:bloc de notas|notepad|navegador))?[.\\s]*$", RegexOptions.IgnoreCase);
      var wanted = m.Success ? m.Groups[1].Value : null;
      int before = wanted == null ? -1 : Count(target, wanted);
      if (stopped) return "Detenido";
      client = Start(Info(Client, "--mode drive --private " + Quote(window.ProcessName.ToLowerInvariant()) + " --seconds 600 --text " + Quote(step.Item1)));
      client.WaitForExit();
      if (client.ExitCode != 0) return "Error (mira la actividad)";
      bool ok = before >= 0 && Count(target, wanted) > before;
      Say(ok ? "Verificado: el texto aparece en la ventana." : "Sin verificar: comprueba el resultado.");
      verified &= ok;
    }
    return verified ? "Completado (texto verificado)" : "Terminado, sin verificar";
  }

  static void Kill(Process p) {
    if (p == null || p.HasExited) return;
    using (var k = Process.Start(new ProcessStartInfo("taskkill.exe", "/T /F /PID " + p.Id) { UseShellExecute = false, CreateNoWindow = true })) k.WaitForExit();
  }

  [STAThread] static void Main() {
    bool first; using (new Mutex(true, "FreefallApp", out first)) {
      if (!first) return;
      Application.EnableVisualStyles(); Application.Run(new App());
    }
  }
}
