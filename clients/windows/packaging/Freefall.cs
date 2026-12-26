// Small window over freefall-windows.exe. C# 5: built by the .NET Framework csc.
using System; using System.Diagnostics; using System.Drawing; using System.IO; using System.Linq;
using System.Security.Cryptography; using System.Text; using System.Threading; using System.Windows.Forms;

class App : Form {
  static string Here = AppDomain.CurrentDomain.BaseDirectory;
  static string LogFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Freefall", "app.log");
  Label state = new Label(), brainState = new Label();
  ComboBox apps = new ComboBox(); TextBox task = new TextBox(), log = new TextBox();
  Button send = new Button(), stop = new Button(), open = new Button();
  Process brain, client; bool stopped;

  [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);

  App() {
    Text = "Freefall"; ClientSize = new Size(420, 440); Font = new Font("Segoe UI", 9);
    FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
    Add(state, 12, 10, 240, 20); Add(brainState, 260, 10, 148, 20);
    Add(apps, 12, 36, 396, 24); apps.DropDownStyle = ComboBoxStyle.DropDownList;
    apps.DropDown += delegate { ListApps(); };
    Add(task, 12, 68, 396, 70); task.Multiline = true;
    Add(send, 12, 146, 130, 30); send.Text = "Enviar"; send.Enabled = false; send.Click += delegate { Send(); };
    Add(stop, 148, 146, 130, 30); stop.Text = "Detener"; stop.Click += delegate { stopped = true; Kill(client); };
    Add(open, 284, 146, 124, 30); open.Text = "Abrir registro"; open.Click += delegate { Process.Start("notepad.exe", "\"" + LogFile + "\""); };
    Add(log, 12, 184, 396, 244); log.Multiline = true; log.ReadOnly = true; log.ScrollBars = ScrollBars.Vertical;
    Directory.CreateDirectory(Path.GetDirectoryName(LogFile));
    ListApps();
    Shown += delegate { new Thread(StartBrain) { IsBackground = true }.Start(); };
    FormClosing += delegate { Kill(client); Kill(brain); };
  }
  void Add(Control c, int x, int y, int w, int h) { c.SetBounds(x, y, w, h); Controls.Add(c); }
  void UI(Action a) { if (!IsDisposed && IsHandleCreated) BeginInvoke(a); }
  void Say(string s) { try { File.AppendAllText(LogFile, DateTime.Now.ToString("s") + " " + s + "\r\n"); } catch (IOException) { } UI(delegate { log.AppendText(s + "\r\n"); }); }
  void State(string s) { UI(delegate { state.Text = "Estado: " + s; }); }

  void ListApps() {
    var names = Process.GetProcesses().Where(p => p.MainWindowHandle != IntPtr.Zero && p.MainWindowTitle != "" && p.Id != Process.GetCurrentProcess().Id)
      .Select(p => p.ProcessName.ToLowerInvariant()).Distinct().OrderBy(n => n).ToArray();
    var old = apps.SelectedItem; apps.Items.Clear(); apps.Items.AddRange(names);
    if (old != null) apps.SelectedItem = old;
  }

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

  void Send() {
    var text = task.Text.Replace("\r\n", " ").Trim();
    if (text == "" || apps.SelectedItem == null) { Say("Elige una aplicación abierta y escribe la instrucción."); return; }
    send.Enabled = false; stopped = false; State("Trabajando");
    // Bring the chosen app forward: keys are refused unless it is in front.
    var target = Process.GetProcessesByName((string)apps.SelectedItem).FirstOrDefault(p => p.MainWindowHandle != IntPtr.Zero);
    if (target != null) SetForegroundWindow(target.MainWindowHandle);
    try { client = Start(Info(Client, "--mode drive --private " + Quote((string)apps.SelectedItem) + " --seconds 600 --text " + Quote(text))); }
    catch (Exception e) { State("Error"); Say(e.Message); send.Enabled = true; return; }
    var run = client;
    new Thread(delegate() {
      run.WaitForExit(); var code = run.ExitCode;
      State(stopped ? "Detenido" : code == 0 ? "Terminado, sin verificar (comprueba el resultado)" : "Error (mira la actividad)");
      UI(delegate { send.Enabled = true; });
    }) { IsBackground = true }.Start();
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
