// Premium Windows desktop shell and safe desktop overlays.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Soft, restrained surfaces used by the desktop shell.
class SurfacePanel : Panel {
  readonly Color fill;
  readonly Color edge;
  readonly int radius;
  public SurfacePanel(Color background, Color border, int cornerRadius) {
    fill = background; edge = border; radius = cornerRadius;
    SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true);
    BackColor = background;
  }
  protected override void OnPaintBackground(PaintEventArgs e) {
    e.Graphics.Clear(Parent == null ? fill : Parent.BackColor);
  }
  protected override void OnPaint(PaintEventArgs e) {
    base.OnPaint(e);
    if (Width < 2 || Height < 2) return;
    e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
    var r = new Rectangle(0, 0, Width - 1, Height - 1);
    using (var path = Rounded(r, radius))
    using (var brush = new LinearGradientBrush(r, fill, ControlPaint.Dark(fill, 0.08f), 90f))
    using (var pen = new Pen(edge, 1f)) {
      e.Graphics.FillPath(brush, path);
      e.Graphics.DrawPath(pen, path);
    }
  }
  static GraphicsPath Rounded(Rectangle r, int d) {
    var p = new GraphicsPath();
    int n = Math.Max(2, Math.Min(d, Math.Min(r.Width, r.Height)));
    p.AddArc(r.X, r.Y, n, n, 180, 90); p.AddArc(r.Right - n, r.Y, n, n, 270, 90);
    p.AddArc(r.Right - n, r.Bottom - n, n, n, 0, 90); p.AddArc(r.X, r.Bottom - n, n, n, 90, 90);
    p.CloseFigure(); return p;
  }
}

class OrbGlyph : Control {
  readonly Color color;
  public OrbGlyph(Color c) { color = c; SetStyle(ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer, true); }
  protected override void OnPaint(PaintEventArgs e) {
    e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
    float r = Math.Min(Width, Height) * 0.34f, x = Width / 2f, y = Height / 2f;
    for (int i = 3; i > 0; i--) using (var g = new SolidBrush(Color.FromArgb(22 + i * 6, color))) e.Graphics.FillEllipse(g, x - r - i * 3, y - r - i * 3, 2 * (r + i * 3), 2 * (r + i * 3));
    using (var p = new GraphicsPath()) {
      p.AddEllipse(x - r, y - r, 2 * r, 2 * r);
      using (var b = new PathGradientBrush(p)) { b.CenterColor = Color.White; b.SurroundColors = new[] { color }; e.Graphics.FillPath(b, p); }
    }
  }
}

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
    e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
    using (var pen = new Pen(Color.FromArgb(72, 214, 255), 3)) e.Graphics.DrawEllipse(pen, 3, 3, Width - 7, Height - 7);
    int x = Width / 2, y = Height / 2;
    var arrow = new[] { new Point(x, y), new Point(x, y + 20), new Point(x + 5, y + 15), new Point(x + 14, y + 14) };
    e.Graphics.FillPolygon(Brushes.DeepSkyBlue, arrow); e.Graphics.DrawPolygon(Pens.White, arrow);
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
  static readonly Color Back = Color.FromArgb(10, 14, 23), Card = Color.FromArgb(19, 27, 41), Raised = Color.FromArgb(27, 38, 56);
  static readonly Color Ink = Color.FromArgb(235, 241, 251), Muted = Color.FromArgb(137, 153, 177), Accent = Color.FromArgb(85, 193, 255);
  readonly Panel dot = new Panel();
  Rectangle region; bool expanded;

  void Put(Control c, int x, int y, int w, int h) { if (c.Parent == null) Controls.Add(c); c.SetBounds(x, y, w, h); }
  Control ByText(string text) { return Controls.Cast<Control>().First(c => c.Text == text); }
  static Label TextLabel(string text, float size, Color color, bool bold) {
    return new Label { Text = text, AutoSize = false, Font = new Font(bold ? "Segoe UI Semibold" : "Segoe UI", size), ForeColor = color, BackColor = Color.Transparent, TextAlign = ContentAlignment.MiddleLeft };
  }
  static void PutIn(Control parent, Control c, int x, int y, int w, int h) {
    if (c.Parent != parent) parent.Controls.Add(c);
    c.SetBounds(x, y, w, h);
  }
  static void StyleButton(Control c, bool primary, bool danger) {
    var b = c as ButtonBase;
    if (b == null) return;
    b.FlatStyle = FlatStyle.Flat;
    b.FlatAppearance.BorderSize = 0;
    b.FlatAppearance.MouseOverBackColor = danger ? Color.FromArgb(190, 65, 78) : primary ? Color.FromArgb(85, 166, 220) : Color.FromArgb(43, 58, 82);
    b.FlatAppearance.MouseDownBackColor = primary ? Color.FromArgb(56, 136, 194) : Color.FromArgb(35, 48, 69);
    b.BackColor = danger ? Color.FromArgb(124, 48, 61) : primary ? Color.FromArgb(42, 133, 190) : Raised;
    b.ForeColor = Color.FromArgb(242, 247, 255);
    b.Font = new Font("Segoe UI Semibold", 9f);
    b.Cursor = Cursors.Hand;
  }
  static void Heading(Control parent, string text, int x, int y, int w) {
    var l = TextLabel(text, 8.5f, Muted, true); l.SetBounds(x, y, w, 18); parent.Controls.Add(l);
  }

  void LayoutBar() {
    var undo = ByText("Deshacer última acción (Ctrl+Z)");
    Button fresh = (Button)ByText("Nueva conversación"), past = (Button)ByText("Historial"), activity = (Button)ByText("Actividad");

    Controls.Clear();
    BackColor = Back; ForeColor = Ink; Font = new Font("Segoe UI", 9f);
    ClientSize = new Size(1120, 720); FormBorderStyle = FormBorderStyle.FixedSingle; MaximizeBox = false;
    StartPosition = FormStartPosition.CenterScreen; Text = "Freefall"; TopMost = false;

    var root = new Panel { Dock = DockStyle.Fill, BackColor = Back };
    Controls.Add(root);
    var sidebar = new Panel { Bounds = new Rectangle(0, 0, 218, 720), BackColor = Color.FromArgb(13, 19, 30), Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left };
    var main = new Panel { Bounds = new Rectangle(218, 0, 902, 720), BackColor = Back };
    root.Controls.Add(main); root.Controls.Add(sidebar);

    // Sidebar identity and navigation.
    var logo = new SurfacePanel(Color.FromArgb(25, 47, 70), Color.FromArgb(63, 117, 158), 15);
    logo.SetBounds(22, 24, 46, 46); sidebar.Controls.Add(logo);
    var orb = new OrbGlyph(Accent); orb.SetBounds(3, 3, 40, 40); logo.Controls.Add(orb);
    var brand = TextLabel("FREEFALL", 15f, Ink, true); brand.SetBounds(78, 24, 124, 24); sidebar.Controls.Add(brand);
    var subtitle = TextLabel("DESKTOP INTELLIGENCE", 7.5f, Muted, true); subtitle.SetBounds(79, 48, 125, 17); sidebar.Controls.Add(subtitle);
    Heading(sidebar, "WORKSPACE", 24, 112, 160);

    fresh.Text = "+   Nueva conversación";
    past.Text = "◷   Historial";
    activity.Text = "≋   Actividad";
    PutIn(sidebar, fresh, 16, 142, 186, 42);
    PutIn(sidebar, past, 16, 194, 186, 42);
    PutIn(sidebar, activity, 16, 246, 186, 42);
    StyleButton(fresh, true, false); StyleButton(past, false, false); StyleButton(activity, false, false);
    fresh.TextAlign = ContentAlignment.MiddleLeft; past.TextAlign = ContentAlignment.MiddleLeft; activity.TextAlign = ContentAlignment.MiddleLeft;
    fresh.Padding = new Padding(12, 0, 0, 0); past.Padding = new Padding(12, 0, 0, 0); activity.Padding = new Padding(12, 0, 0, 0);

    var shortcuts = new SurfacePanel(Color.FromArgb(18, 27, 41), Color.FromArgb(35, 49, 69), 15);
    shortcuts.SetBounds(14, 552, 190, 142); sidebar.Controls.Add(shortcuts);
    Heading(shortcuts, "ATAJOS", 14, 12, 150);
    var f9 = TextLabel("F9", 10f, Accent, true); f9.SetBounds(14, 42, 38, 22); shortcuts.Controls.Add(f9);
    var f9Text = TextLabel("Mantén para hablar", 8.5f, Ink, false); f9Text.SetBounds(53, 42, 125, 22); shortcuts.Controls.Add(f9Text);
    var quit = TextLabel("CTRL + ALT + Q", 8.5f, Accent, true); quit.SetBounds(14, 77, 100, 20); shortcuts.Controls.Add(quit);
    var quitText = TextLabel("Detener Freefall", 8.5f, Ink, false); quitText.SetBounds(14, 99, 150, 20); shortcuts.Controls.Add(quitText);
    var version = TextLabel("FREEFALL  ·  WINDOWS", 7.5f, Color.FromArgb(84, 101, 125), true); version.SetBounds(22, 700, 180, 16); sidebar.Controls.Add(version);

    // Top area.
    var title = TextLabel("Tu espacio de trabajo", 19f, Ink, true); title.SetBounds(26, 22, 500, 32); main.Controls.Add(title);
    var tagline = TextLabel("Una instrucción. Freefall se encarga del resto.", 9.5f, Muted, false); tagline.SetBounds(27, 55, 520, 20); main.Controls.Add(tagline);
    var topDivider = new Panel { BackColor = Color.FromArgb(31, 43, 61), Bounds = new Rectangle(24, 91, 854, 1) }; main.Controls.Add(topDivider);

    // Conversation card.
    var conversation = new SurfacePanel(Card, Color.FromArgb(36, 51, 72), 18);
    conversation.SetBounds(24, 112, 560, 354); main.Controls.Add(conversation);
    Heading(conversation, "CONVERSATION", 18, 13, 200);
    var live = TextLabel("SESSION", 8f, Color.FromArgb(112, 224, 185), true); live.TextAlign = ContentAlignment.MiddleRight; live.SetBounds(490, 12, 50, 20); conversation.Controls.Add(live);
    chat.Multiline = true; chat.ReadOnly = true; chat.ScrollBars = ScrollBars.Vertical; chat.BorderStyle = BorderStyle.None;
    chat.BackColor = Color.FromArgb(14, 21, 33); chat.ForeColor = Color.FromArgb(207, 219, 237); chat.Font = new Font("Segoe UI", 9.5f);
    chat.Padding = new Padding(10); chat.HideSelection = false;
    PutIn(conversation, chat, 16, 42, 528, 294);

    // Composer card.
    var composer = new SurfacePanel(Color.FromArgb(17, 26, 40), Color.FromArgb(43, 62, 86), 18);
    composer.SetBounds(24, 480, 560, 210); main.Controls.Add(composer);
    Heading(composer, "YOUR INSTRUCTION", 18, 12, 210);
    task.Multiline = true; task.BorderStyle = BorderStyle.None; task.BackColor = Color.FromArgb(11, 18, 29); task.ForeColor = Ink;
    task.Font = new Font("Segoe UI", 9.5f); task.ScrollBars = ScrollBars.Vertical;
    PutIn(composer, task, 17, 40, 312, 60);
    send.Text = "Enviar  →"; stop.Text = "■  Detener";
    PutIn(composer, send, 340, 48, 94, 42); PutIn(composer, stop, 443, 48, 99, 42);
    StyleButton(send, true, false); StyleButton(stop, false, true);
    PutIn(composer, talk, 17, 116, 128, 34); talk.Text = "F9  ·  Hablar"; StyleButton(talk, false, false);
    PutIn(composer, converse, 153, 116, 128, 34); converse.Text = "Conversación"; StyleButton(converse, false, false);
    converse.FlatAppearance.CheckedBackColor = Color.FromArgb(47, 91, 128);
    PutIn(composer, speakBox, 290, 116, 145, 34); speakBox.Text = "Respuesta hablada"; speakBox.ForeColor = Ink; speakBox.BackColor = Raised; speakBox.Font = new Font("Segoe UI", 8.5f);
    speakBox.FlatStyle = FlatStyle.Flat; speakBox.FlatAppearance.BorderSize = 0; speakBox.Cursor = Cursors.Hand;
    var zone = new Button { Text = "Señalar zona" };
    PutIn(composer, zone, 443, 116, 99, 34); StyleButton(zone, false, false);
    zone.Click += delegate {
      Hide();
      using (var picker = new Picker()) {
        if (picker.ShowDialog() == DialogResult.OK && picker.Picked.Width > 5 && picker.Picked.Height > 5)
          region = picker.Picked;
      }
      Show();
      if (!region.IsEmpty) Say("Zona señalada: se usará en tu próxima instrucción.");
    };
    micState.AutoSize = false; micState.SetBounds(17, 160, 525, 26); micState.Font = new Font("Segoe UI", 8.5f); micState.ForeColor = Muted;
    PutIn(composer, micState, 17, 160, 525, 26);

    // System status card.
    var system = new SurfacePanel(Color.FromArgb(17, 27, 42), Color.FromArgb(38, 55, 77), 18);
    system.SetBounds(604, 112, 274, 214); main.Controls.Add(system);
    Heading(system, "SYSTEM STATUS", 18, 14, 220);
    dot.BackColor = Color.FromArgb(95, 209, 165); dot.SetBounds(18, 50, 9, 9); dot.Region = new Region(new Rectangle(0, 0, 9, 9)); system.Controls.Add(dot);
    state.Font = new Font("Segoe UI Semibold", 10f); state.ForeColor = Ink; state.AutoEllipsis = true;
    PutIn(system, state, 36, 43, 218, 24);
    brainState.Font = new Font("Segoe UI", 8.5f); brainState.ForeColor = Muted;
    PutIn(system, brainState, 18, 80, 238, 22);
    var sep = new Panel { BackColor = Color.FromArgb(37, 52, 72), Bounds = new Rectangle(18, 112, 238, 1) }; system.Controls.Add(sep);
    control.Font = new Font("Segoe UI", 8f); control.ForeColor = Muted; control.AutoEllipsis = false;
    PutIn(system, control, 18, 126, 238, 72);

    // Operational controls card.
    var tools = new SurfacePanel(Color.FromArgb(17, 27, 42), Color.FromArgb(38, 55, 77), 18);
    tools.SetBounds(604, 344, 274, 346); main.Controls.Add(tools);
    Heading(tools, "QUICK ACTIONS", 18, 14, 220);
    undo.Text = "↶   Deshacer última acción";
    PutIn(tools, undo, 17, 50, 240, 40); StyleButton(undo, false, false);
    killSwitch.Text = "Desactivar control";
    PutIn(tools, killSwitch, 17, 103, 240, 40); StyleButton(killSwitch, false, true);
    var noteTitle = TextLabel("CONTROL LOCAL", 8.5f, Accent, true); noteTitle.SetBounds(18, 171, 220, 20); tools.Controls.Add(noteTitle);
    var note = TextLabel("Las tareas normales se ejecutan sin ventanas de confirmación. Las operaciones críticas se bloquean por seguridad.", 8.5f, Muted, false);
    note.SetBounds(18, 197, 236, 76); note.TextAlign = ContentAlignment.TopLeft; tools.Controls.Add(note);
    var divider = new Panel { BackColor = Color.FromArgb(37, 52, 72), Bounds = new Rectangle(18, 286, 238, 1) }; tools.Controls.Add(divider);
    var footer = TextLabel("F9  ·  Pulsar para hablar\r\nCtrl + Alt + Q  ·  Detención inmediata", 8f, Muted, false);
    footer.SetBounds(18, 298, 238, 38); tools.Controls.Add(footer);

    // Status dot pulse follows the same real busy/ready flags as the agent.
    var pulse = new Timer { Interval = 520 }; var on = false;
    pulse.Tick += delegate {
      on = !on;
      dot.BackColor = busy ? (on ? Accent : Color.FromArgb(34, 49, 69)) : ready ? Color.FromArgb(95, 209, 165) : Color.FromArgb(115, 129, 151);
    };
    pulse.Start();
    FormClosing += delegate { pulse.Stop(); pulse.Dispose(); };

    // Keep the compact shell keyboard-friendly and movable using the header.
    MouseEventHandler drag = (s, e) => { if (e.Button == MouseButtons.Left) { ReleaseCapture(); SendMessage(Handle, 0xA1, (IntPtr)2, IntPtr.Zero); } };
    main.MouseDown += drag; title.MouseDown += drag; tagline.MouseDown += drag;
  }

  void Expand(bool open) {
    expanded = open;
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
    } catch (Exception) { }
  }
  bool UserMoved(Point expected) { var p = Cursor.Position; return Math.Abs(p.X - expected.X) > 25 || Math.Abs(p.Y - expected.Y) > 25; }
}
