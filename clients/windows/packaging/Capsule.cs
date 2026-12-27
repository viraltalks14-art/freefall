// Freefall's floating companion: compact, draggable, state-aware and excluded from captures.
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;

class Capsule : Form {
  readonly TextBox box = new TextBox();
  readonly Label status = new Label(), message = new Label();
  readonly Timer tick = new Timer { Interval = 33 };
  readonly ToolTip tips = new ToolTip();
  float phase;
  Color tone = Color.FromArgb(110, 125, 155);
  float speed;
  Point grab;
  Size full = new Size(430, 102);

  protected override bool ShowWithoutActivation { get { return true; } }
  protected override CreateParams CreateParams {
    get { var p = base.CreateParams; p.ExStyle |= 0x80 | 0x8; return p; }
  }

  public Capsule(Action<string> send, Action stop, Action expand) {
    FormBorderStyle = FormBorderStyle.None;
    ShowInTaskbar = false;
    TopMost = true;
    DoubleBuffered = true;
    AutoScaleDimensions = new SizeF(96, 96);
    AutoScaleMode = AutoScaleMode.Dpi;
    ClientSize = full;
    BackColor = Color.FromArgb(13, 19, 31);
    ForeColor = Color.White;
    Opacity = 0.97;
    Font = new Font("Segoe UI", 9);
    var area = Screen.PrimaryScreen.WorkingArea;
    StartPosition = FormStartPosition.Manual;
    Location = new Point(Math.Max(area.Left + 12, area.Right - full.Width - 28), Math.Max(area.Top + 12, area.Bottom - full.Height - 28));

    status.SetBounds(72, 12, 244, 20);
    status.Font = new Font("Segoe UI Semibold", 9.5f);
    status.ForeColor = Color.FromArgb(239, 244, 255);
    status.Text = "Freefall · Preparado";
    message.SetBounds(72, 34, 340, 25);
    message.AutoEllipsis = true;
    message.ForeColor = Color.FromArgb(157, 172, 197);
    message.Text = "Listo para ayudarte.";

    box.SetBounds(17, 72, 292, 20);
    box.BorderStyle = BorderStyle.None;
    box.BackColor = Color.FromArgb(27, 38, 57);
    box.ForeColor = Color.White;
    box.Font = new Font("Segoe UI", 9);
    box.KeyDown += (s, e) => {
      if (e.KeyCode == Keys.Enter && box.Text.Trim() != "") {
        e.SuppressKeyPress = true;
        var t = box.Text;
        box.Clear();
        send(t);
      }
    };

    Controls.AddRange(new Control[] {
      status, message, box,
      Flat("■", 323, "Detener la tarea", stop),
      Flat("↗", 356, "Abrir el centro de control", expand),
      Flat("−", 389, "Reducir a esfera", Toggle)
    });

    foreach (Control c in new Control[] { this, status, message }) {
      c.MouseDown += (s, e) => { if (e.Button == MouseButtons.Left) grab = new Point(Cursor.Position.X - Left, Cursor.Position.Y - Top); };
      c.MouseMove += (s, e) => { if (e.Button == MouseButtons.Left) Location = new Point(Cursor.Position.X - grab.X, Cursor.Position.Y - grab.Y); };
    }
    MouseDoubleClick += (s, e) => { if (IsOrb) Toggle(); };
    tick.Tick += delegate { phase += speed; Invalidate(); };
    Shown += delegate { Native.SetWindowDisplayAffinity(Handle, 0x11); };
    Resize += delegate {
      using (var p = Round(ClientRectangle, IsOrb ? 30 : 25)) Region = new Region(p);
    };
  }

  bool IsOrb { get { return Width < Height * 2; } }

  Button Flat(string text, int x, string name, Action act) {
    var b = new Button { Text = text, FlatStyle = FlatStyle.Flat, AccessibleName = name, TabStop = true, Font = new Font("Segoe UI Semibold", 9) };
    b.FlatAppearance.BorderSize = 0;
    b.FlatAppearance.MouseOverBackColor = Color.FromArgb(47, 64, 91);
    b.BackColor = Color.FromArgb(27, 38, 57);
    b.ForeColor = Color.FromArgb(212, 225, 246);
    b.SetBounds(x, 69, 28, 26);
    b.Click += delegate { act(); };
    tips.SetToolTip(b, name);
    return b;
  }

  void Toggle() {
    bool expand = IsOrb;
    foreach (Control c in Controls) c.Visible = expand;
    ClientSize = expand ? full : new Size(66, 66);
    Invalidate();
  }

  public void SetState(string s) {
    status.Text = "Freefall  ·  " + s;
    bool working = s.StartsWith("Trabajando") || s.StartsWith("Iniciando") || s.StartsWith("Investigando") || s.StartsWith("Analizando");
    tone = s.StartsWith("Error") ? Color.FromArgb(255, 105, 121)
         : s.StartsWith("Detenido") ? Color.FromArgb(255, 177, 91)
         : working ? Color.FromArgb(83, 207, 255)
         : s.StartsWith("Preparado") ? Color.FromArgb(104, 151, 255)
         : Color.FromArgb(102, 222, 174);
    speed = working ? 0.17f : 0;
    if (working) tick.Start(); else { tick.Stop(); phase = 0; }
    Invalidate();
  }

  public void Message(string s) { message.Text = s; }

  protected override void OnPaint(PaintEventArgs e) {
    var g = e.Graphics;
    g.SmoothingMode = SmoothingMode.AntiAlias;
    g.CompositingQuality = CompositingQuality.HighQuality;
    var bounds = ClientRectangle;
    if (bounds.Width < 2 || bounds.Height < 2) return;

    using (var path = Round(new Rectangle(0, 0, bounds.Width - 1, bounds.Height - 1), IsOrb ? 30 : 25))
    using (var fill = new LinearGradientBrush(bounds, Color.FromArgb(25, 34, 51), Color.FromArgb(11, 17, 29), 22f))
    using (var edge = new Pen(Color.FromArgb(95, 116, 151, 193), 1f)) {
      g.FillPath(fill, path);
      g.DrawPath(edge, path);
    }

    if (!IsOrb) {
      using (var line = new LinearGradientBrush(new Rectangle(18, 1, Math.Max(1, Width - 36), 2), Color.FromArgb(0, tone), Color.FromArgb(150, tone), 0f))
        g.FillRectangle(line, 22, 1, Width - 44, 2);
    }

    float u = Math.Min(Width, Height) / (IsOrb ? 66f : 102f);
    float r = (14 + (workingPulse() ? 2.2f * (float)Math.Sin(phase) : 0)) * u;
    float cx = IsOrb ? Width / 2f : 43 * u;
    float cy = IsOrb ? Height / 2f : 40 * u;
    for (int i = 4; i > 0; i--) {
      using (var glow = new SolidBrush(Color.FromArgb(20 + i * 4, tone)))
        g.FillEllipse(glow, cx - r - i * 3.2f * u, cy - r - i * 3.2f * u, 2 * (r + i * 3.2f * u), 2 * (r + i * 3.2f * u));
    }
    using (var orb = new GraphicsPath()) {
      orb.AddEllipse(cx - r, cy - r, 2 * r, 2 * r);
      using (var brush = new PathGradientBrush(orb)) {
        brush.CenterColor = Color.FromArgb(255, 239, 249, 255);
        brush.SurroundColors = new[] { tone };
        g.FillPath(brush, orb);
      }
    }
    using (var shine = new SolidBrush(Color.FromArgb(175, Color.White)))
      g.FillEllipse(shine, cx - r * 0.47f, cy - r * 0.62f, r * 0.58f, r * 0.42f);
  }

  bool workingPulse() { return speed > 0; }

  static GraphicsPath Round(Rectangle a, int d) {
    var p = new GraphicsPath();
    int r = Math.Max(2, Math.Min(d, Math.Min(a.Width, a.Height)));
    p.AddArc(a.X, a.Y, r, r, 180, 90);
    p.AddArc(a.Right - r, a.Y, r, r, 270, 90);
    p.AddArc(a.Right - r, a.Bottom - r, r, r, 0, 90);
    p.AddArc(a.X, a.Bottom - r, r, r, 90, 90);
    p.CloseFigure();
    return p;
  }
}
