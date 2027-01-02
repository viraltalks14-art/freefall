// Voice for the desktop window: Windows' own recognizer and voices (System.Speech), on this computer.
// The microphone is open only while push-to-talk is held or conversation mode is on; audio is never stored or sent.
using System; using System.Collections.Generic; using System.Drawing; using System.IO; using System.Linq;
using System.Speech.Recognition; using System.Speech.Synthesis; using System.Windows.Forms;
using Dict = System.Collections.Generic.Dictionary<string, object>;

partial class App {
  readonly Button talk = new Button();
  readonly CheckBox converse = new CheckBox(), speakBox = new CheckBox();
  readonly Label micState = new Label();
  SpeechRecognitionEngine ear; SpeechSynthesizer mouth;
  readonly List<string> held = new List<string>(), queued = new List<string>();
  HashSet<string> spoken = new HashSet<string>(); DateTime spokenEnd = DateTime.MinValue;
  bool holding, queuedVoice = true;
  System.Windows.Forms.Timer keyWatch;

  void BuildVoice() {
    Add(talk, 12, 468, 130, 30); talk.Text = "\U0001F3A4 Mantén (F9)";
    Add(converse, 148, 468, 130, 30); converse.Appearance = Appearance.Button; converse.TextAlign = ContentAlignment.MiddleCenter; converse.Text = "Conversación";
    Add(speakBox, 288, 468, 122, 30); speakBox.Text = "Respuesta hablada"; speakBox.Checked = !Has("mute");
    Add(micState, 12, 502, 396, 30); MicState("Micrófono apagado", false);
    talk.MouseDown += (s, e) => { if (e.Button == MouseButtons.Left) Hold(); };
    talk.MouseUp += (s, e) => Release();
    KeyPreview = true;
    KeyDown += (s, e) => { if (e.KeyCode == Keys.F9) { e.SuppressKeyPress = true; Hold(); } };
    KeyUp += (s, e) => { if (e.KeyCode == Keys.F9) Release(); };
    Deactivate += delegate { Release(); };  // a lost key-up must not leave the microphone open
    converse.CheckedChanged += delegate {
      if (converse.Checked) {
        if (holding) CloseEar();
        if (!MicAllowed() || !OpenEar()) { converse.Checked = false; return; }
        talk.Enabled = false; MicState("● Escuchando (conversación)", true);
      } else { talk.Enabled = true; CloseEar(); }
    };
    speakBox.CheckedChanged += delegate { SetFlag("mute", !speakBox.Checked); if (!speakBox.Checked) Hush(); };
    FormClosing += delegate { CloseEar(); if (mouth != null) mouth.Dispose(); mouth = null; };
  }

  void MicState(string text, bool open) { micState.Text = text; micState.ForeColor = open ? Color.Red : Color.DimGray; }

  bool MicAllowed() {
    // V10: no permission dialog. The microphone is used only while Hablar is held
    // or conversation mode is on; Windows' own privacy settings still apply.
    if (!Has("mic")) { SetFlag("mic", true); Say("Micrófono listo: solo se usa mientras mantienes Hablar o activas Conversación."); }
    return true;
  }

  static RecognizerInfo Spanish() {
    var all = SpeechRecognitionEngine.InstalledRecognizers().Where(r => r.Culture.TwoLetterISOLanguageName == "es").ToList();
    return all.FirstOrDefault(r => r.Culture.Name == "es-ES") ?? all.FirstOrDefault();
  }
  static SpeechRecognitionEngine NewEngine(RecognizerInfo info) {
    var r = new SpeechRecognitionEngine(info);
    r.LoadGrammar(new DictationGrammar());  // free dictation: no predefined commands
    return r;
  }

  bool OpenEar() {
    CloseEar();
    try {
      var info = Spanish();
      if (info == null) { Say("Falta el reconocimiento de voz en español: Configuración > Hora e idioma > Voz > Agregar voces / idioma Español (con voz)."); return false; }
      var r = NewEngine(info);
      r.SetInputToDefaultAudioDevice();
      r.EndSilenceTimeout = TimeSpan.FromSeconds(1.2); r.EndSilenceTimeoutAmbiguous = TimeSpan.FromSeconds(1.8);
      r.SpeechHypothesized += (s, e) => {
        if (r != ear || Echo(e.Result.Text)) return;
        if (e.Result.Text.Contains(" ")) Hush();  // barge-in
        MicState("● " + Cut(e.Result.Text, 90), true);
      };
      r.SpeechRecognized += (s, e) => {
        if (r != ear || e.Result.Confidence < 0.2f || Echo(e.Result.Text)) return;
        if (holding) held.Add(e.Result.Text); else if (converse.Checked) Heard(e.Result.Text);
      };
      r.RecognizeCompleted += (s, e) => {
        if (r != ear) return;
        if (e.Error != null) Say("Micrófono: " + e.Error.Message);
        var text = string.Join(" ", held.ToArray()); held.Clear();
        BeginInvoke((Action)delegate {
          if (r != ear) return;
          if (converse.Checked) converse.Checked = false; else CloseEar();
          if (text != "") Heard(text);
        });
      };
      ear = r;
      r.RecognizeAsync(RecognizeMode.Multiple);
      return true;
    } catch (Exception e) { CloseEar(); Say("No pude abrir el micrófono: " + e.Message + " (revisa Configuración > Privacidad > Micrófono)."); return false; }
  }
  void CloseEar() {
    var r = ear; ear = null; holding = false; held.Clear();
    if (keyWatch != null) keyWatch.Stop();
    if (r != null) { try { r.RecognizeAsyncCancel(); } catch (InvalidOperationException) { } r.Dispose(); }
    MicState("Micrófono apagado", false);
  }

  // F9 is a system-wide hotkey, so push-to-talk works while another window has focus.
  void GlobalHold() {
    if (holding || converse.Checked || ear != null) return;
    Hold();
    if (!holding) return;
    if (keyWatch == null) {
      keyWatch = new System.Windows.Forms.Timer { Interval = 40 };
      keyWatch.Tick += delegate {
        if (!holding) { keyWatch.Stop(); return; }
        if ((Native.GetAsyncKeyState(0x78) & 0x8000) == 0) { keyWatch.Stop(); Release(); }
      };
    }
    keyWatch.Start();
  }
  // The key or button may already be released when recognition starts.
  bool Pressing() {
    return (Control.MouseButtons & MouseButtons.Left) != 0 || (Native.GetAsyncKeyState(0x78) & 0x8000) != 0;
  }

  void Hold() {
    if (holding || converse.Checked || ear != null) return;
    Hush();
    if (!MicAllowed() || !OpenEar()) return;
    holding = true; MicState("● Escuchando: suelta para enviar", true);
    if (!Pressing()) Release();  // released during the permission dialog: nothing to wait for
  }
  void Release() {
    if (!holding || ear == null) return;
    holding = false; MicState("Transcribiendo…", false);
    ear.RecognizeAsyncStop();  // finishes the phrase, then RecognizeCompleted sends it
  }

  static bool IsStop(string text) {
    var t = Plain(text).Trim('.', '!', ' ');
    return new[] { "para", "para ya", "parate", "detente", "detener", "stop", "basta", "basta ya", "callate", "cállate", "silencio", "atura", "atura't", "atura-ho", "prou", "prou ja", "deixa-ho", "cancel·la", "quiet", "quieta" }.Contains(t);
  }
  void Heard(string text) {
    if (IsStop(text)) { Hush(); queued.Clear(); Say("Tú (voz): " + text); Halt(); return; }
    Hush();
    if (busy || !ready) { queued.Add(text); queuedVoice = true; Say("(en cola) " + text); return; }
    Submit(text, true);
  }
  void NextQueued() {
    if (busy || !ready || queued.Count == 0) return;
    var text = string.Join(". ", queued.ToArray()); queued.Clear();
    Submit(text, queuedVoice);
  }

  // The speakers reach the microphone: ignore what is mostly Freefall's own words.
  static string[] Words(string s) { return Plain(s).Split(new[] { ' ', ',', '.', ':', ';', '?', '¿', '!', '¡', '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries); }
  bool Speaking() { return mouth != null && mouth.State == SynthesizerState.Speaking; }
  bool Echo(string text) {
    if (!Speaking() && (DateTime.UtcNow - spokenEnd).TotalSeconds > 1.5) return false;
    var w = Words(text);
    return w.Length == 0 || w.Count(spoken.Contains) >= w.Length * 0.6;
  }
  void Speak(string text) {
    if (!speakBox.Checked || string.IsNullOrEmpty(text)) return;
    try {
      if (mouth == null) {
        mouth = new SpeechSynthesizer();
        var v = mouth.GetInstalledVoices().FirstOrDefault(x => x.Enabled && x.VoiceInfo.Culture.TwoLetterISOLanguageName == "es");
        if (v != null) mouth.SelectVoice(v.VoiceInfo.Name);
        mouth.SpeakCompleted += delegate { spokenEnd = DateTime.UtcNow; };
      }
      Hush();
      text = Cut(text, 600); spoken = new HashSet<string>(Words(text));
      mouth.SpeakAsync(text);
    } catch (Exception e) { Log("TTS: " + e.Message); }
  }
  void Hush() { if (Speaking()) { mouth.SpeakAsyncCancelAll(); spokenEnd = DateTime.UtcNow; } }

  // Real microphone -> Windows recognizer. Needs an interactive Windows
  // session with an audio input device; returns 2 (SKIP) when it has none.
  static int MicTest(string report) {
    try {
      var info = Spanish();
      if (info == null) { File.WriteAllText(report, "SKIP sin reconocedor en español\r\n"); return 2; }
      using (var r = NewEngine(info)) {
        r.SetInputToDefaultAudioDevice();
        r.InitialSilenceTimeout = TimeSpan.FromSeconds(8);
        r.BabbleTimeout = TimeSpan.FromSeconds(5);
        r.EndSilenceTimeout = TimeSpan.FromSeconds(1.2);
        var result = r.Recognize(TimeSpan.FromSeconds(20));
        if (result == null) { File.WriteAllText(report, "SKIP no se detectó voz en el micrófono\r\n"); return 2; }
        File.WriteAllText(report, "PASS micrófono -> texto: " + result.Text + "\r\n");
        return 0;
      }
    } catch (Exception e) {
      File.WriteAllText(report, "SKIP micrófono no disponible: " + e.Message + "\r\n");
      return 2;
    }
  }

  // Synthesizes a Spanish phrase to WAV and recognizes it back; no microphone or speakers needed.
  static int VoiceTest(string report) {
    try {
      var info = Spanish();
      using (var tts = new SpeechSynthesizer()) {
        var v = tts.GetInstalledVoices().FirstOrDefault(x => x.Enabled && x.VoiceInfo.Culture.TwoLetterISOLanguageName == "es");
        if (info == null || v == null) { File.WriteAllText(report, "SKIP sin voz o reconocedor en español\r\n"); return 2; }
        using (var wav = new MemoryStream()) {
          tts.SelectVoice(v.VoiceInfo.Name); tts.SetOutputToWaveStream(wav); tts.Speak("abre el bloc de notas"); tts.SetOutputToNull();
          wav.Position = 0;
          using (var r = NewEngine(info)) {
            r.SetInputToWaveStream(wav);
            var result = r.Recognize();
            var ok = result != null && Plain(result.Text).Contains("notas");
            File.WriteAllText(report, (ok ? "PASS " : "FAIL ") + "voz -> texto: " + (result == null ? "(nada)" : result.Text) + "\r\n");
            return ok ? 0 : 1;
          }
        }
      }
    } catch (Exception e) { File.WriteAllText(report, "FAIL " + e.Message + "\r\n"); return 1; }
  }
}
