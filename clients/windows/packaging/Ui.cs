// Floating bar, on-screen highlights, region selection and safe release of injected input.
using System; using System.Collections.Generic; using System.Drawing; using System.Drawing.Drawing2D; using System.Linq;
using System.Runtime.InteropServices; using System.Windows.Forms;

// Click-through ring or box drawn over the desktop; never takes focus and stays out of screenshots.
class Mark : Form {
  readonly string label;
  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { var p = base.CreateParams; p.ExStyle |= 0x80000 | 0x20 | 0x08000000 | 0x80 | 0x8; return p; }
  }
  public Mark(Rectangle at, string text) {
    label = text; FormBorderStyle = FormBorderStyle.None; ShowInTaskbar = false; StartPosition = FormStartPosition.Manual;
    BackColor = Color.Magenta; TransparencyKey = Color.Magenta; Bounds = at;
    var life = new Timer { Interval = 1200 }; life.Tick += delegate { life.Dispose(); Close(); };
    Shown += delegate { Native.SetWindowDisplayAffinity(Handle, 0x11); life.Start(); };
  }
  protected override void OnPaint(PaintEventArgs e) {
    using (var pen = new Pen(Color.FromArgb(90, 140, 255), 4)) e.Graphics.DrawEllipse(pen, 3, 3, Width - 7, Height - 7);
    if (label != "") TextRenderer.DrawText(e.Graphics, label, Font, new Point(6, Height / 2 - 8), Color.White, Color.FromArgb(30, 32, 40));
  }
}

// Dim the desktop and let the user drag a rectangle; Esc cancels.
class Picker : Form {
  Point from; bool down; public Rectangle Picked;
  public Picker() {
    FormBorderStyle = FormBorderStyle.None; StartPosition = FormStartPosition.Manual; Bounds = SystemInformation.VirtualScreen;
    BackColor = Color.Black; Opacity = 0.35; TopMost = true; ShowInTaskbar = false; Cursor = Cursors.Cross; KeyPreview = true; DoubleBuffered = true;
    KeyDown += (s, e) => { if (e.KeyCode == Keys.Escape) Close(); };
    MouseDown += (s, e) => { from = e.Location; down = true; };
    MouseMove += (s, e) => { if (down) { Picked = Box(e.Location); Invalidate(); } };
    MouseUp += (s, e) => { down = false; Picked = Box(e.Location); Picked.Offset(Bounds.Location); DialogResult = DialogResult.OK; };
  }
  Rectangle Box(Point to) { return Rectangle.FromLTRB(Math.Min(from.X, to.X), Math.Min(from.Y, to.Y), Math.Max(from.X, to.X), Math.Max(from.Y, to.Y)); }
  protected override void OnPaint(PaintEventArgs e) { if (down) using (var pen = new Pen(Color.White, 3)) e.Graphics.DrawRectangle(pen, Picked); }
}

partial class App {
  [DllImport("user32.dll")] static extern bool ReleaseCapture();
  [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
  static readonly Color Back = Color.FromArgb(24, 25, 31), Card = Color.FromArgb(40, 42, 52), Ink = Color.FromArgb(235, 236, 242);
  readonly Panel dot = new Panel();
  Rectangle region; bool expanded;

  void Put(Control c, int x, int y, int w, int h) { if (c.Parent == null) Controls.Add(c); c.SetBounds(x, y, w, h); }
  Control ByText(string text) { return Controls.Cast<Control>().First(c => c.Text == text); }

  void LayoutBar() {
    var undo = ByText("Deshacer última acción (Ctrl+Z)");
    Control perms = ByText("Permisos"), fresh = ByText("Nueva conversación"), past = ByText("Historial"), activity = ByText("Actividad");
    var more = new Button { Text = "▾" }; var exit = new Button { Text = "✕" }; var zone = new Button { Text = "Señalar zona" };
    FormBorderStyle = FormBorderStyle.None; BackColor = Back; ForeColor = Ink; TopMost = true; StartPosition = FormStartPosition.Manual;
    Put(dot, 14, 13, 10, 10); Put(state, 30, 9, 280, 20); Put(brainState, 314, 9, 156, 20); Put(more, 480, 4, 32, 26); Put(exit, 516, 4, 32, 26);
    Put(talk, 12, 36, 44, 30); talk.Text = "\U0001F3A4"; Put(task, 62, 37, 322, 28); Put(send, 390, 36, 72, 30);
    Put(stop, 468, 36, 80, 30); stop.Text = "■ Detener"; Put(micState, 12, 72, 536, 18);
    Put(control, 12, 96, 536, 18); Put(chat, 12, 118, 536, 248);
    Put(converse, 12, 374, 120, 30); Put(speakBox, 140, 374, 146, 30); Put(zone, 290, 374, 130, 30); Put(undo, 426, 374, 122, 30); undo.Text = "Deshacer";
    Put(perms, 12, 410, 128, 30); Put(fresh, 148, 410, 128, 30); Put(past, 284, 410, 128, 30); Put(activity, 420, 410, 128, 30);
    foreach (Control c in Controls) {
      var b = c as ButtonBase;
      if (b != null) { b.FlatStyle = FlatStyle.Flat; b.FlatAppearance.BorderSize = 0; b.BackColor = Card; b.ForeColor = Ink; }
      if (c is TextBox) { c.BackColor = Card; c.ForeColor = Ink; ((TextBox)c).BorderStyle = BorderStyle.None; }
    }
    converse.FlatAppearance.CheckedBackColor = Color.FromArgb(70, 100, 190);
    stop.BackColor = Color.FromArgb(150, 45, 55);
    more.Click += delegate { Expand(!expanded); more.Text = expanded ? "▴" : "▾"; };
    exit.Click += delegate { Close(); };
    zone.Click += delegate {
      Hide();
      using (var p = new Picker()) { if (p.ShowDialog() == DialogResult.OK && p.Picked.Width > 5 && p.Picked.Height > 5) region = p.Picked; }
      Show(); if (!region.IsEmpty) Say("Zona señalada: se usará en tu próxima instrucción.");
    };
    MouseEventHandler drag = (s, e) => { if (e.Button == MouseButtons.Left) { ReleaseCapture(); SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero); } };
    MouseDown += drag; state.MouseDown += drag; brainState.MouseDown += drag; micState.MouseDown += drag;
    var pulse = new Timer { Interval = 450 }; var on = false;
    pulse.Tick += delegate { on = !on; dot.BackColor = busy ? (on ? Color.FromArgb(90, 140, 255) : Card) : ready ? Color.SeaGreen : Color.Gray; };
    pulse.Start();
    ClientSize = new Size(560, 96); Expand(false);
    var area = Screen.PrimaryScreen.WorkingArea; Location = new Point(area.Left + (area.Width - Width) / 2, area.Bottom - Height - 16);
  }
  void Expand(bool open) {
    expanded = open; ClientSize = new Size(560, open ? 450 : 96);
    var area = Screen.FromControl(this).WorkingArea;
    if (Bottom > area.Bottom) Top = area.Bottom - Height;
    using (var path = new GraphicsPath()) {
      int r = 22, w = Width - r, h = Height - r;
      path.AddArc(0, 0, r, r, 180, 90); path.AddArc(w, 0, r, r, 270, 90); path.AddArc(w, h, r, r, 0, 90); path.AddArc(0, h, r, r, 90, 90);
      path.CloseFigure(); Region = new Region(path);
    }
  }
  void Highlight(Point at, int w, int h, string label) {
    UI(delegate { new Mark(new Rectangle(at.X - w / 2, at.Y - h / 2, w, h), label).Show(); });
  }

  // Keys and buttons Freefall itself is holding down, so Detener can always let go of them.
  static readonly object HeldGate = new object();
  static readonly HashSet<ushort> down = new HashSet<ushort>();
  static uint buttons;
  static void ReleaseAll() {
    ushort[] keys; uint mouse;
    lock (HeldGate) { keys = down.ToArray(); mouse = buttons; }
    try {
      foreach (var k in keys) Key(k, 0, true);
      if ((mouse & 2) != 0) Press(4);
      if ((mouse & 8) != 0) Press(16);
    } catch (Exception) { }  // a blocked desktop (UAC) has nothing of ours to release
  }
  bool UserMoved(Point expected) { var p = Cursor.Position; return Math.Abs(p.X - expected.X) > 25 || Math.Abs(p.Y - expected.Y) > 25; }
}
