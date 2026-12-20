using System.Globalization;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text.Json;
using Microsoft.UI;
using Microsoft.UI.Input;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Shapes;
using Windows.Storage.Streams;
using Windows.System;
using Windows.UI;

namespace Zeitspur.UI;

/// <summary>
/// Hauptfenster: ein Tag als Zeitstrahl. Oben die Ereignisse (Termine, Gespräche ...), darunter je Monitor eine
/// Spur mit den Programmblöcken. Blöcke sind flach wie Termine im Kalender, Farbe steht nur für Daten.
/// Rechts die Details zum gewählten Eintrag, oben in der Titelleiste die Suche über alle Tage.
/// </summary>
public sealed partial class MainWindow : Window
{
    private const double LabelWidth = 96;
    private const double AxisHeight = 28;
    private const double LaneHeight = 56;
    private const double LaneGap = 10;
    private const double Pad = 16;
    private const int ThumbWidth = 720;

    // wie plugins.LANES in Zeitspur
    private static readonly string[] LaneOrder = ["Termine", "Gespräche", "Mails", "Mitteilungen", "Web", "Entwicklung", "PC", "Orte"];

    private static readonly CultureInfo German = CultureInfo.GetCultureInfo("de-DE");

    private readonly Backend _backend;
    private readonly Action _openSettings;
    private readonly Action _openPlugins;
    private DateOnly _day = DateOnly.FromDateTime(DateTime.Now);
    private JsonElement? _dayData;
    private bool _paused;

    // Gewählter Eintrag und die Blöcke, in denen Einträge liegen (Eintrags-id -> Block)
    private long? _entryId;
    private long? _prevId, _nextId;
    private readonly Dictionary<long, Border> _blockOfEntry = new();
    private readonly List<long> _firstEntries = new();   // erster Eintrag je Block, nach Zeit - Einstieg per Tastatur
    private Border? _selected;
    private int _loadToken;

    public MainWindow(Backend backend, Action openSettings, Action openPlugins)
    {
        _backend = backend;
        _openSettings = openSettings;
        _openPlugins = openPlugins;
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1440, 900));
        // Schließen versteckt nur - die Aufnahme läuft in Zeitspur weiter.
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            HideWindow();
        };
        NoticeBar.Closed += (_, _) => _dismissedNotice = NoticeBar.Message;   // weggeklickt: bis sich etwas ändert
        // Regelmäßig nachsehen, nur solange das Fenster offen ist: vorn alle 5 s, im Hintergrund jede Minute
        _poll = DispatcherQueue.CreateTimer();
        _poll.Interval = TimeSpan.FromSeconds(5);
        _poll.Tick += (_, _) => OnPoll();
        Activated += (_, e) =>
        {
            _foreground = e.WindowActivationState != WindowActivationState.Deactivated;
            if (_foreground) OnPoll();
        };
        // Das Suchfeld liegt in der Titelleiste - dort muss es Klicks bekommen, statt das Fenster zu ziehen.
        // Pfeiltasten auch dann, wenn ein Element sie schon verarbeitet hat (ScrollViewer, Knöpfe)
        Root.AddHandler(UIElement.KeyDownEvent, new KeyEventHandler(OnRootKeyDown), true);
        SearchBox.SizeChanged += (_, _) => UpdateTitleBarRegions();
        TitleBar.SizeChanged += (_, _) => UpdateTitleBarRegions();
    }

    private readonly Microsoft.UI.Dispatching.DispatcherQueueTimer _poll;
    private bool _foreground = true;
    private int _ticks;
    private DateTime _lastBackground;

    /// <summary>Zustand alle 5 s (Update-Fortschritt, Pause), den heutigen Tag jede Minute - nur bei offenem Fenster.</summary>
    private void OnPoll()
    {
        if (!_foreground)
        {
            if (DateTime.UtcNow - _lastBackground < TimeSpan.FromSeconds(55)) return;
            _lastBackground = DateTime.UtcNow;
        }
        RefreshState();
        if (++_ticks % 12 == 0 || !_foreground) _ = RefreshTodayIfChanged();
    }

    private async Task RefreshTodayIfChanged()
    {
        if (_day != DateOnly.FromDateTime(DateTime.Now) || _dayData is not { } old || SearchPanel.Visibility == Visibility.Visible) return;
        try
        {
            var fresh = await _backend.Call("get_day", _day.ToString("yyyy-MM-dd"));
            static string Fingerprint(JsonElement d) =>
                $"{d.GetProperty("total_entries")}|{d.GetProperty("last_ms")}|{d.GetProperty("events").GetArrayLength()}|" +
                (d.TryGetProperty("location_strip", out var st) ? st.GetArrayLength() : 0);
            if (Fingerprint(fresh) == Fingerprint(old)) return;   // nichts Neues: nicht neu zeichnen
            _dayData = fresh;
            Render();
        }
        catch (BackendException)
        {
        }
    }

    public void ShowAndActivate()
    {
        AppWindow.Show();
        Activate();
        _poll.Start();
        _ = RefreshPluginProblems();
        TimelineScroll.Focus(FocusState.Programmatic);   // nicht das Suchfeld - sonst landen die Pfeiltasten dort
        _ = _backend.Notify("shown");
        _ = LoadDay();
        RefreshState();
    }

    public void HideWindow()
    {
        _poll.Stop();
        AppWindow.Hide();
        _ = _backend.Notify("hidden");
    }

    private void UpdateTitleBarRegions()
    {
        if (SearchBox.XamlRoot is null) return;
        double scale = SearchBox.XamlRoot.RasterizationScale;
        var origin = SearchBox.TransformToVisual(null).TransformPoint(new Windows.Foundation.Point(0, 0));
        var rect = new Windows.Graphics.RectInt32(
            (int)(origin.X * scale), (int)(origin.Y * scale),
            (int)(SearchBox.ActualWidth * scale), (int)(SearchBox.ActualHeight * scale));
        InputNonClientPointerSource.GetForWindowId(AppWindow.Id)
            .SetRegionRects(NonClientRegionKind.Passthrough, [rect]);
    }

    // ------------------------------------------------------------------ Zustand der Aufnahme
    public async void RefreshState()
    {
        try
        {
            var info = await _backend.Call("get_state");
            _state = info;
            UpdateMapButton();
            _paused = info.GetProperty("paused").GetBoolean();
            var state = info.GetProperty("capture_state").GetString() ?? "";
            StateText.Text = info.GetProperty("capture_label").GetString() ?? "";
            StateDot.Fill = new SolidColorBrush(state switch
            {
                "recording" => Color.FromArgb(255, 0x2E, 0xA0, 0x43),
                "error" or "no_disk" => Color.FromArgb(255, 0xC4, 0x2B, 0x1C),
                _ => Color.FromArgb(255, 0x8A, 0x8A, 0x8A),
            });
            PauseButton.Content = _paused ? "Fortsetzen" : "Pause";
            PauseButton.IsEnabled = info.GetProperty("ready").GetBoolean();
            ShowUpdate(info.TryGetProperty("update", out var u) ? u : default);
            ShowNotice(info, state);
        }
        catch (BackendException)
        {
            StateText.Text = "Zustand unbekannt";
        }
    }

    private void OnSettings(object sender, RoutedEventArgs e) => _openSettings();
    private void OnPlugins(object sender, RoutedEventArgs e) => _openPlugins();

    /// <summary>Tag neu laden, z. B. nachdem sich die Plugins geändert haben.</summary>
    public void Reload()
    {
        _ = LoadDay();
        _ = RefreshPluginProblems();
    }

    // ------------------------------------------------------------------ Karte
    private JsonElement? _state;
    private MapWindow? _map;

    private bool MapAllowed => _state is { } st && st.TryGetProperty("map_enabled", out var m) && m.ValueKind == JsonValueKind.True;

    private List<JsonElement> Strip => _dayData is { } d && d.TryGetProperty("location_strip", out var st) && st.ValueKind == JsonValueKind.Array
        ? st.EnumerateArray().ToList() : new List<JsonElement>();

    /// <summary>Die Karte gibt es nur, wenn sie erlaubt ist und der Tag Orte mit Koordinaten hat.</summary>
    private void UpdateMapButton() =>
        MapButton.Visibility = MapAllowed && Strip.Any(s => s.TryGetProperty("lat", out _) || s.TryGetProperty("path", out _))
            ? Visibility.Visible : Visibility.Collapsed;

    private void OnMap(object sender, RoutedEventArgs e)
    {
        if (_state is not { } st || _dayData is not { } day) return;
        _map ??= new MapWindow(st.GetProperty("data_dir").GetString()!, st.GetProperty("version").GetString() ?? "");
        int? selected = null;
        if (_place is { } place)
        {
            var strip = Strip;
            var index = strip.FindIndex(s => s.GetProperty("ts_start").GetInt64() == place.GetProperty("ts_start").GetInt64());
            if (index >= 0) selected = index;
        }
        _map.ShowDay(st, day, selected);
    }

    // ------------------------------------------------------------------ Update und Hinweise
    private void ShowUpdate(JsonElement u)
    {
        // Wie die Webseite: angeboten, lädt, bereit, installiert, gescheitert. Eine Prüfung ohne Netz bleibt still.
        var status = u.ValueKind == JsonValueKind.Object ? Str(u, "status") : "";
        var version = u.ValueKind == JsonValueKind.Object ? Str(u, "version") : "";
        bool active = status is "available" or "downloading" or "ready" or "installing" || (status == "error" && version.Length > 0);
        UpdateBar.IsOpen = active;
        if (!active) return;
        bool auto = u.TryGetProperty("auto", out var a) && a.ValueKind == JsonValueKind.True;
        string text, button = "";
        switch (status)
        {
            case "available":
                text = auto ? $"Zeitspur {version} ist verfügbar und wird im Hintergrund geladen." : $"Zeitspur {version} ist verfügbar.";
                if (Str(u, "error") is { Length: > 0 } err) text += " Laden fehlgeschlagen: " + err;
                button = "Jetzt aktualisieren";
                break;
            case "downloading":
                var progress = u.TryGetProperty("progress", out var pr) && pr.ValueKind == JsonValueKind.Number ? pr.GetDouble() : 0;
                text = $"Zeitspur {version} wird geladen … {Math.Round(progress * 100)} %";
                break;
            case "ready":
                var idle = u.TryGetProperty("idle_s", out var i) && i.ValueKind == JsonValueKind.Number ? i.GetDouble() : 300;
                var idleText = idle < 60 ? $"{Math.Round(idle)} Sekunden" : Math.Round(idle / 60) == 1 ? "1 Minute" : $"{Math.Round(idle / 60)} Minuten";
                text = auto ? $"Zeitspur {version} ist geladen und geprüft. Es wird installiert, sobald der PC {idleText} nicht benutzt wird."
                            : $"Zeitspur {version} ist geladen und geprüft.";
                button = "Jetzt installieren";
                break;
            case "installing":
                text = $"Zeitspur {version} wird installiert – das Fenster schließt sich, Zeitspur startet gleich wieder.";
                break;
            default:
                text = $"Das Update auf {version} ist fehlgeschlagen: {(Str(u, "error") is { Length: > 0 } e ? e : "siehe Protokoll")}";
                button = "Erneut versuchen";
                break;
        }
        UpdateBar.Message = text;
        UpdateButton.Content = button;
        UpdateButton.Visibility = button.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        // Kurzer Changelog der angebotenen Version (Punkte aus CHANGELOG.md)
        var items = (Str(u, "notes")).Split('\n').Select(l => l.Trim()).Where(l => l.Length > 0)
            .Select(l => l.TrimStart('-', '*', '•', ' ')).ToList();
        UpdateNews.Visibility = items.Count > 0 || Str(u, "release_url").Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        UpdateNewsTitle.Text = $"Neu in Zeitspur {version}";
        UpdateNewsText.Text = string.Join("\n", items.Take(6).Select(t => "• " + t)) + (items.Count > 6 ? $"\n… und {items.Count - 6} weitere" : "");
        UpdateLink.Visibility = Str(u, "release_url").Length > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    private async void OnUpdate(object sender, RoutedEventArgs e)
    {
        UpdateButton.IsEnabled = false;
        try { ShowUpdate(await _backend.Call("update_now")); }
        catch (BackendException ex) { UpdateBar.Message = ex.Message; }
        finally { UpdateButton.IsEnabled = true; }
    }

    private void OnReleasePage(object sender, RoutedEventArgs e) => _ = _backend.Call("open_release_page");

    private Action? _noticeAction;
    private string? _dismissedNotice;

    private void ShowNotice(JsonElement info, string state)
    {
        string? text = null;
        var severity = InfoBarSeverity.Error;
        Action? action = null;
        string actionLabel = "";
        bool firstRun = info.TryGetProperty("first_run", out var fr) && fr.ValueKind == JsonValueKind.True;
        if (firstRun) { NoticeBar.IsOpen = false; return; }
        if (info.TryGetProperty("tesseract_available", out var t) && t.ValueKind == JsonValueKind.False)
            text = "Texterkennung nicht verfügbar: tesseract.exe wurde nicht gefunden. Bildschirmfotos werden gespeichert, aber die Volltextsuche bleibt leer.";
        else if (state == "no_disk")
            text = "Zu wenig freier Speicherplatz – die Aufnahme ist pausiert.";
        else if (state == "error")
            text = "Aufnahmefehler: " + (Str(info, "capture_detail") is { Length: > 0 } d ? d : "siehe Protokoll");
        else if (_pluginProblem is { } problem)
        {
            text = problem;
            severity = InfoBarSeverity.Warning;
            action = _openPlugins;
            actionLabel = "Jetzt einrichten";
        }
        if (text is null || text == _dismissedNotice) { NoticeBar.IsOpen = false; return; }
        NoticeBar.Severity = severity;
        NoticeBar.Message = text;
        _noticeAction = action;
        NoticeButton.Content = actionLabel;
        NoticeButton.Visibility = action is null ? Visibility.Collapsed : Visibility.Visible;
        NoticeBar.IsOpen = true;
    }

    private void OnNoticeAction(object sender, RoutedEventArgs e) => _noticeAction?.Invoke();

    private string? _pluginProblem;

    /// <summary>Hinzugefügte Plugins, denen noch Zugangsdaten oder Einstellungen fehlen.</summary>
    public async Task RefreshPluginProblems()
    {
        try
        {
            var list = await _backend.Call("list_plugins");
            var open = list.EnumerateArray()
                .Where(p => p.GetProperty("installed").GetBoolean() && p.GetProperty("available").GetBoolean()
                            && p.GetProperty("problem").ValueKind == JsonValueKind.String)
                .Select(p => p.GetProperty("name").GetString()).ToList();
            _pluginProblem = open.Count == 0 ? null
                : $"{(open.Count == 1 ? "Ein Plugin braucht" : open.Count + " Plugins brauchen")} noch Zugangsdaten oder Einstellungen: {string.Join(", ", open)}.";
        }
        catch (BackendException)
        {
            _pluginProblem = null;
        }
        RefreshState();
    }

    private async void OnPause(object sender, RoutedEventArgs e)
    {
        await _backend.Call("set_paused", !_paused);
        RefreshState();
    }

    // ------------------------------------------------------------------ Tag wechseln
    private void OnPrevDay(object sender, RoutedEventArgs e) { _day = _day.AddDays(-1); _ = LoadDay(); }
    private void OnNextDay(object sender, RoutedEventArgs e) { _day = _day.AddDays(1); _ = LoadDay(); }
    private void OnToday(object sender, RoutedEventArgs e) { _day = DateOnly.FromDateTime(DateTime.Now); _ = LoadDay(); }

    private async Task LoadDay()
    {
        int token = ++_loadToken;
        var today = DateOnly.FromDateTime(DateTime.Now);
        NextDay.IsEnabled = _day < today;
        DayTitle.Text = _day == today ? "Heute, " + _day.ToString("d. MMMM yyyy", German)
                                      : _day.ToString("dddd, d. MMMM yyyy", German);
        JsonElement? data;
        try
        {
            data = await _backend.Call("get_day", _day.ToString("yyyy-MM-dd"));
        }
        catch (BackendException ex)
        {
            DaySummary.Text = "Fehler: " + ex.Message;
            data = null;
        }
        if (token != _loadToken) return;   // inzwischen wurde ein anderer Tag gewählt
        _dayData = data;
        Render();
    }

    private void OnTimelineSizeChanged(object sender, SizeChangedEventArgs e) => Render();

    // ------------------------------------------------------------------ Zeitstrahl zeichnen
    private void Render()
    {
        Timeline.Children.Clear();
        _blockOfEntry.Clear();
        _firstEntries.Clear();
        _selected = null;
        if (_dayData is not { } day) return;

        var lanes = day.GetProperty("lanes");
        var events = day.GetProperty("events");
        long total = day.GetProperty("total_entries").GetInt64();
        long active = day.GetProperty("active_ms").GetInt64();
        int monitors = lanes.GetArrayLength();
        DaySummary.Text = total == 0 ? "Keine Aufnahmen"
            : $"{FormatDuration(active)} aktiv · {total} Einträge · {monitors} Monitor{(monitors == 1 ? "" : "e")}";
        EmptyText.Visibility = total == 0 && events.GetArrayLength() == 0 ? Visibility.Visible : Visibility.Collapsed;
        if (EmptyText.Visibility == Visibility.Visible) return;

        // Sichtbarer Bereich: von der ersten bis zur letzten vollen Stunde mit Daten, mindestens 8 Stunden.
        long dayStart = day.GetProperty("start_ms").GetInt64();
        long first = day.GetProperty("first_ms").ValueKind == JsonValueKind.Number ? day.GetProperty("first_ms").GetInt64() : dayStart + 8 * 3_600_000;
        long last = day.GetProperty("last_ms").ValueKind == JsonValueKind.Number ? day.GetProperty("last_ms").GetInt64() : dayStart + 17 * 3_600_000;
        foreach (var ev in events.EnumerateArray())
        {
            first = Math.Min(first, ev.GetProperty("ts_start").GetInt64());
            last = Math.Max(last, ev.GetProperty("ts_end").GetInt64());
        }
        const long hour = 3_600_000;
        long from = Math.Max(dayStart, dayStart + (first - dayStart) / hour * hour);
        long to = Math.Min(dayStart + 24 * hour, dayStart + ((last - dayStart) + hour - 1) / hour * hour);
        if (to - from < 8 * hour) to = Math.Min(dayStart + 24 * hour, from + 8 * hour);

        double width = TimelineHost.ActualWidth - LabelWidth - 2 * Pad - 12;
        if (width < 100) return;
        double X(long ms) => LabelWidth + Pad + (ms - from) * width / (to - from);

        var secondary = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"];
        var divider = (Brush)Application.Current.Resources["DividerStrokeColorDefaultBrush"];
        var laneFill = (Brush)Application.Current.Resources["SubtleFillColorSecondaryBrush"];

        // Ereignisse in eigenen Zeilen je Art (Termine, Gespräche, Mails, PC ...), Reihenfolge wie plugins.LANES
        var eventLanes = events.EnumerateArray()
            .GroupBy(ev => ev.TryGetProperty("lane", out var l) && l.GetString() is { Length: > 0 } name ? name : "Termine")
            .OrderBy(g => Array.IndexOf(LaneOrder, g.Key) is var i && i >= 0 ? i : LaneOrder.Length)
            .ToList();

        var strip = day.TryGetProperty("location_strip", out var st) && st.ValueKind == JsonValueKind.Array
            ? st.EnumerateArray().ToList() : new List<JsonElement>();

        double y = Pad;
        int laneCount = monitors + eventLanes.Count + (strip.Count > 0 ? 1 : 0);
        double bottom = y + AxisHeight + laneCount * (LaneHeight + LaneGap);
        Timeline.Height = bottom + Pad;
        int step = (to - from) / hour > 12 ? 2 : 1;
        for (long t = from; t <= to; t += step * hour)
        {
            double x = X(t);
            Timeline.Children.Add(Positioned(new Line { X1 = 0, Y1 = 0, X2 = 0, Y2 = bottom - y - AxisHeight + 4, Stroke = divider, StrokeThickness = 1 }, x, y + AxisHeight - 4));
            var label = new TextBlock { Text = DateTimeOffset.FromUnixTimeMilliseconds(t).ToLocalTime().ToString("HH:mm"), FontSize = 11, Foreground = secondary };
            Timeline.Children.Add(Positioned(label, x - 14, y));
        }
        y += AxisHeight;

        foreach (var group in eventLanes)
        {
            AddLane(group.Key, y, width, secondary, laneFill);
            foreach (var ev in group)
            {
                long s = ev.GetProperty("ts_start").GetInt64(), e = ev.GetProperty("ts_end").GetInt64();
                var color = ParseColor(ev.GetProperty("color").GetString(), Color.FromArgb(255, 0x5B, 0x6C, 0xB5));
                var subject = ev.GetProperty("subject").GetString() ?? "";
                var block = MakeBlock(X(s), X(Math.Max(e, s + 60_000)), y + 6, LaneHeight - 12, color, subject, Colors.White);
                ToolTipService.SetToolTip(block, $"{ev.GetProperty("source_label").GetString()}: {subject}\n{ev.GetProperty("start_label").GetString()} – {ev.GetProperty("end_label").GetString()}");
            }
            y += LaneHeight + LaneGap;
        }

        if (strip.Count > 0)
        {
            AddLane("Orte", y, width, secondary, laneFill);
            foreach (var seg in strip)
            {
                long s = Math.Max(seg.GetProperty("ts_start").GetInt64(), from), e = Math.Min(seg.GetProperty("ts_end").GetInt64(), to);
                if (e <= s) continue;
                var kind = seg.GetProperty("kind").GetString();
                var color = kind switch
                {
                    "stay" => PlaceColor(seg.GetProperty("name").GetString()),
                    "trip" => Color.FromArgb(255, 0xE8, 0x89, 0x0C),
                    _ => Color.FromArgb(255, 0xC8, 0xCC, 0xD2),
                };
                var x1 = X(s);
                var block = MakeBlock(x1, X(e), y + 6, LaneHeight - 12, color, SegmentLabel(seg, X(e) - x1),
                                      kind == "unknown" ? Color.FromArgb(255, 0x44, 0x44, 0x44) : Colors.White);
                if (seg.GetProperty("fully_inferred").GetBoolean()) block.Opacity = 0.55;   // erschlossen, nicht gemessen
                ToolTipService.SetToolTip(block, SegmentTooltip(seg));
                var copy = seg;
                block.Tapped += (_, _) => ShowPlace(copy, block);
            }
            y += LaneHeight + LaneGap;
        }

        var starts = new List<(long Start, long Id)>();
        foreach (var lane in lanes.EnumerateArray())
        {
            AddLane($"Monitor {lane.GetProperty("monitor_id").GetInt32()}", y, width, secondary, laneFill);
            foreach (var b in lane.GetProperty("blocks").EnumerateArray())
            {
                long s = b.GetProperty("ts_start").GetInt64(), e = b.GetProperty("ts_end").GetInt64();
                var app = b.GetProperty("process_name").GetString();
                if (string.IsNullOrEmpty(app)) app = "Unbekannt";
                var block = MakeBlock(X(s), X(e), y + 4, LaneHeight - 8,
                                      ParseColor(b.GetProperty("color").GetString(), Colors.Gray), app,
                                      ParseColor(b.GetProperty("text_color").GetString(), Colors.White));
                var title = b.GetProperty("window_title").GetString() ?? "";
                ToolTipService.SetToolTip(block, $"{app}\n{title}\n{Time(s)} – {Time(e)}");
                long firstId = b.GetProperty("id").GetInt64();
                foreach (var id in b.GetProperty("ids").EnumerateArray()) _blockOfEntry[id.GetInt64()] = block;
                starts.Add((s, firstId));
                block.Tapped += (_, _) => _ = ShowEntry(firstId);
            }
            y += LaneHeight + LaneGap;
        }
        _firstEntries.AddRange(starts.OrderBy(x => x.Start).Select(x => x.Id));

        // Jetzt-Linie
        long now = DateTimeOffset.Now.ToUnixTimeMilliseconds();
        if (now > from && now < to)
        {
            var accent = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"];
            Timeline.Children.Add(Positioned(new Rectangle { Width = 2, Height = bottom - Pad - AxisHeight + 4, Fill = accent }, X(now) - 1, Pad + AxisHeight - 4));
        }
        if (_entryId is { } current) Highlight(current);
        UpdateMapButton();
    }

    private void AddLane(string text, double y, double width, Brush labelBrush, Brush fill)
    {
        var label = new TextBlock { Text = text, FontSize = 12, Foreground = labelBrush, Width = LabelWidth, TextTrimming = TextTrimming.CharacterEllipsis };
        Timeline.Children.Add(Positioned(label, Pad, y + LaneHeight / 2 - 9));
        Timeline.Children.Add(Positioned(new Border { Width = width, Height = LaneHeight, CornerRadius = new CornerRadius(6), Background = fill }, LabelWidth + Pad, y));
    }

    private Border MakeBlock(double x1, double x2, double y, double height, Color color, string text, Color textColor)
    {
        double w = Math.Max(2, x2 - x1 - 1);
        var block = new Border
        {
            Width = w,
            Height = height,
            CornerRadius = new CornerRadius(w > 8 ? 4 : 1),
            Background = new SolidColorBrush(color),
            BorderThickness = new Thickness(0),
        };
        if (w > 40)
        {
            block.Child = new TextBlock
            {
                Text = text,
                FontSize = 12,
                Margin = new Thickness(6, 0, 4, 0),
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Foreground = new SolidColorBrush(textColor),
            };
        }
        Timeline.Children.Add(Positioned(block, x1, y));
        return block;
    }

    private void Highlight(long entryId)
    {
        if (_selected is not null) _selected.BorderThickness = new Thickness(0);
        _selected = _blockOfEntry.GetValueOrDefault(entryId);
        if (_selected is null) return;
        _selected.BorderBrush = (Brush)Application.Current.Resources["TextFillColorPrimaryBrush"];
        _selected.BorderThickness = new Thickness(2);
    }

    // ------------------------------------------------------------------ Details
    private async Task ShowEntry(long entryId)
    {
        _entryId = entryId;
        Highlight(entryId);
        JsonElement entry;
        try
        {
            entry = await _backend.Call("get_entry", entryId);
        }
        catch (BackendException)
        {
            return;
        }
        if (_entryId != entryId || entry.ValueKind != JsonValueKind.Object) return;

        // Blättern über die Tagesgrenze hinaus: dann wechselt auch der Zeitstrahl den Tag.
        var date = DateOnly.ParseExact(entry.GetProperty("date").GetString()!, "yyyy-MM-dd");
        if (date != _day)
        {
            _day = date;
            await LoadDay();
        }

        _prevId = OptionalId(entry, "prev_id");
        _nextId = OptionalId(entry, "next_id");
        PrevEntry.IsEnabled = _prevId is not null;
        NextEntry.IsEnabled = _nextId is not null;

        var app = entry.GetProperty("process_name").GetString();
        DetailApp.Text = string.IsNullOrEmpty(app) ? "Unbekannt" : app;
        DetailTitle.Text = entry.GetProperty("window_title").GetString() ?? "";
        DetailTime.Text = $"{entry.GetProperty("start_label").GetString()} – {entry.GetProperty("end_label").GetString()} · {entry.GetProperty("duration_label").GetString()}";
        DetailMeta.Text = $"Monitor {entry.GetProperty("monitor_id").GetInt32()} · {entry.GetProperty("ocr_status_label").GetString()}";
        var text = entry.TryGetProperty("ocr_text", out var t) ? t.GetString() : null;
        DetailText.Text = string.IsNullOrWhiteSpace(text) ? "–" : text.Trim();
        DetailHint.Visibility = Visibility.Collapsed;
        DetailPanel.Visibility = Visibility.Visible;
        SetDetailMode(place: false);

        try
        {
            var thumb = await _backend.Call("get_thumbnail", entryId, ThumbWidth);
            if (_entryId != entryId) return;
            if (thumb.ValueKind != JsonValueKind.Object) { ThumbFrame.Visibility = Visibility.Collapsed; return; }
            var uri = thumb.GetProperty("data_uri").GetString() ?? "";
            var bytes = Convert.FromBase64String(uri[(uri.IndexOf(',') + 1)..]);
            using var stream = new InMemoryRandomAccessStream();
            await stream.WriteAsync(bytes.AsBuffer());
            stream.Seek(0);
            var image = new BitmapImage();
            await image.SetSourceAsync(stream);
            if (_entryId != entryId) return;
            Thumb.Source = image;
            ThumbFrame.Visibility = Visibility.Visible;
        }
        catch (Exception)
        {
            ThumbFrame.Visibility = Visibility.Collapsed;
        }
    }

    // ------------------------------------------------------------------ Orte
    private JsonElement? _place;

    private static readonly Color[] PlaceColors =
    [
        Color.FromArgb(255, 0x0F, 0x8A, 0x6A), Color.FromArgb(255, 0x2F, 0x6F, 0xED), Color.FromArgb(255, 0x7B, 0x3F, 0xF2),
        Color.FromArgb(255, 0xC2, 0x25, 0x5C), Color.FromArgb(255, 0x0B, 0x72, 0x85), Color.FromArgb(255, 0x5C, 0x94, 0x0D),
        Color.FromArgb(255, 0x9C, 0x36, 0xB5), Color.FromArgb(255, 0x18, 0x64, 0xAB),
    ];

    /// <summary>Feste Farbe je Ortsname - dieselbe Rechnung wie in der Webseite (placeColor).</summary>
    private static Color PlaceColor(string? name)
    {
        if (string.IsNullOrEmpty(name)) return Color.FromArgb(255, 0x7C, 0x87, 0x98);
        uint h = 0;
        foreach (var rune in name.ToLowerInvariant().EnumerateRunes()) h = unchecked(h * 31 + (uint)rune.Value);
        return PlaceColors[h % (uint)PlaceColors.Length];
    }

    private static readonly Dictionary<string, string> ModeIcons = new()
    {
        ["car"] = "🚗", ["bike"] = "🚲", ["walk"] = "🚶", ["train"] = "🚆", ["flight"] = "✈", ["boat"] = "⛴",
    };

    private static string Str(JsonElement seg, string name) =>
        seg.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";

    private static string SegmentLabel(JsonElement seg, double width)
    {
        string[] candidates;
        var dur = FormatDuration(seg.GetProperty("real_end").GetInt64() - seg.GetProperty("real_start").GetInt64());
        switch (seg.GetProperty("kind").GetString())
        {
            case "stay":
                var span = seg.GetProperty("starts_before").GetBoolean() && seg.GetProperty("ends_after").GetBoolean() ? "ganztags"
                    : seg.GetProperty("starts_before").GetBoolean() ? $"bis {Str(seg, "end_label")}"
                    : seg.GetProperty("ends_after").GetBoolean() ? $"ab {Str(seg, "start_label")}"
                    : $"{Str(seg, "start_label")}–{Str(seg, "end_label")}";
                candidates = [$"{span} {Str(seg, "label")}", Str(seg, "label")];
                break;
            case "trip":
                var icon = ModeIcons.TryGetValue(Str(seg, "mode"), out var i) ? i + " " : "";
                var to = Str(seg, "to");
                candidates = [to.Length > 0 ? $"{icon}{dur} → {to}" : "", $"{icon}{dur}", dur];
                break;
            default:
                candidates = ["Ort unbekannt", "?"];
                break;
        }
        return candidates.FirstOrDefault(c => c.Length > 0 && c.Length * 6.4 + 12 <= width) ?? "";
    }

    private static string SegmentSpan(JsonElement seg) =>
        $"{(seg.GetProperty("starts_before").GetBoolean() ? "(Vortag) " : "")}{Str(seg, "start_label")}–{Str(seg, "end_label")}{(seg.GetProperty("ends_after").GetBoolean() ? " (Folgetag)" : "")}";

    private static List<string> SegmentLines(JsonElement seg)
    {
        var lines = new List<string>();
        var kind = seg.GetProperty("kind").GetString();
        lines.Add($"{SegmentSpan(seg)} · {Str(seg, "duration_label")}");
        if (Str(seg, "distance_label") is { Length: > 0 } km) lines.Add("Strecke: " + km);
        var sources = seg.GetProperty("sources").EnumerateArray().Select(x => x.GetString()).ToList();
        if (sources.Count > 0) lines.Add("Belege: " + string.Join(", ", sources));
        if (seg.GetProperty("fully_inferred").GetBoolean())
            lines.Add(kind == "trip" ? "Fahrt nicht aufgezeichnet – erschlossen aus den Orten davor und danach"
                                     : "Ohne Messung – erschlossen aus den Belegen davor und danach");
        else if (seg.GetProperty("inferred_ms").GetInt64() > 0)
            lines.Add($"Davon {Str(seg, "inferred_label")} ohne Messung (erschlossen)");
        if (seg.TryGetProperty("addresses", out var addr))
            lines.Add("Laut Dawarich: " + string.Join("; ", addr.EnumerateArray().Select(a => a.GetString())));
        if (kind == "stay" && Str(seg, "coords_label") is { Length: > 0 } coords) lines.Add("Koordinaten: " + coords);
        if (Str(seg, "ssid") is { Length: > 0 } ssid) lines.Add("WLAN: " + ssid);
        return lines;
    }

    private static string SegmentTitle(JsonElement seg) => seg.GetProperty("kind").GetString() switch
    {
        "stay" => Str(seg, "label"),
        "trip" => (Str(seg, "label") + " " + Str(seg, "route")).Trim(),
        _ => "Ort unbekannt – keine Standortdaten",
    };

    private static string SegmentTooltip(JsonElement seg) =>
        string.Join("\n", new[] { SegmentTitle(seg) }.Concat(SegmentLines(seg)));

    private void ShowPlace(JsonElement seg, Border block)
    {
        _entryId = null;
        _place = seg;
        if (_selected is not null) _selected.BorderThickness = new Thickness(0);
        _selected = block;
        block.BorderBrush = (Brush)Application.Current.Resources["TextFillColorPrimaryBrush"];
        block.BorderThickness = new Thickness(2);
        DetailHint.Visibility = Visibility.Collapsed;
        DetailPanel.Visibility = Visibility.Visible;
        SetDetailMode(place: true);
        DetailApp.Text = SegmentTitle(seg);
        var lines = SegmentLines(seg);
        DetailTime.Text = lines[0];
        DetailTitle.Text = string.Join("\n", lines.Skip(1));
        DetailMeta.Text = "";
        // Benennen geht für Aufenthalte mit Koordinaten oder WLAN-Namen
        bool nameable = seg.GetProperty("kind").GetString() == "stay"
                        && (seg.TryGetProperty("lat", out _) || Str(seg, "ssid").Length > 0);
        PlaceNaming.Visibility = nameable ? Visibility.Visible : Visibility.Collapsed;
        PlaceName.Text = Str(seg, "name");
    }

    private void SetDetailMode(bool place)
    {
        var entryOnly = place ? Visibility.Collapsed : Visibility.Visible;
        PrevEntry.Visibility = NextEntry.Visibility = DeleteEntry.Visibility = entryOnly;
        DetailTextLabel.Visibility = DetailText.Visibility = entryOnly;
        if (place) ThumbFrame.Visibility = Visibility.Collapsed;
        if (!place) PlaceNaming.Visibility = Visibility.Collapsed;
    }

    private async void OnNamePlace(object sender, RoutedEventArgs e)
    {
        if (_place is not { } seg) return;
        var name = PlaceName.Text.Trim();
        object? lat = seg.TryGetProperty("lat", out var la) ? la.GetDouble() : null;
        object? lon = seg.TryGetProperty("lon", out var lo) ? lo.GetDouble() : null;
        var old = Str(seg, "name");
        var ssid = Str(seg, "ssid");
        try
        {
            await _backend.Call("name_place", name, lat, lon, old.Length > 0 ? old : null, ssid.Length > 0 ? ssid : null);
            DetailMeta.Text = $"Benannt als „{name}“.";
            await LoadDay();
        }
        catch (BackendException ex)
        {
            DetailMeta.Text = ex.Message;
        }
    }

    // ------------------------------------------------------------------ Export und Löschen
    private async void OnExport(object sender, RoutedEventArgs e)
    {
        var tag = (string)((MenuFlyoutItem)sender).Tag;
        try
        {
            var result = await _backend.Call("export_day", _day.ToString("yyyy-MM-dd"), tag.EndsWith("+text"), tag.StartsWith("file") ? "file" : "clipboard");
            if (result.TryGetProperty("cancelled", out _)) return;
            var kb = result.TryGetProperty("bytes", out var b) ? Math.Max(1, b.GetInt64() / 1024) : 0;
            Notice(result.TryGetProperty("path", out var path)
                ? $"Gespeichert: {path.GetString()} ({kb} KB)"
                : $"Der Tag liegt als Markdown in der Zwischenablage ({kb} KB) – zum Einfügen etwa in Claude.", InfoBarSeverity.Success);
        }
        catch (BackendException ex)
        {
            Notice("Export fehlgeschlagen: " + ex.Message, InfoBarSeverity.Error);
        }
    }

    private void Notice(string text, InfoBarSeverity severity)
    {
        NoticeBar.Severity = severity;
        NoticeBar.Message = text;
        NoticeButton.Visibility = Visibility.Collapsed;
        _noticeAction = null;
        NoticeBar.IsOpen = true;
    }

    private async void OnDeleteEntry(object sender, RoutedEventArgs e)
    {
        if (_entryId is not { } id) return;
        var dialog = new ContentDialog
        {
            XamlRoot = Content.XamlRoot,
            Title = "Eintrag löschen?",
            Content = "Bildschirmfoto und erkannter Text dieses Eintrags werden endgültig gelöscht.",
            PrimaryButtonText = "Löschen",
            CloseButtonText = "Abbrechen",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return;
        var next = _nextId ?? _prevId;
        try
        {
            await _backend.Call("delete_entry", id);
        }
        catch (BackendException ex)
        {
            Notice("Löschen fehlgeschlagen: " + ex.Message, InfoBarSeverity.Error);
            return;
        }
        _entryId = null;
        await LoadDay();
        if (next is { } n) await ShowEntry(n);
        else { DetailPanel.Visibility = Visibility.Collapsed; DetailHint.Visibility = Visibility.Visible; }
    }

    private void OnPrevEntry(object sender, RoutedEventArgs e) => Step(-1);
    private void OnNextEntry(object sender, RoutedEventArgs e) => Step(1);

    private void Step(int direction)
    {
        if (_entryId is null)
        {
            // Noch nichts gewählt: → beginnt beim ersten, ← beim letzten Eintrag des Tages
            if (_firstEntries.Count == 0) return;
            _ = ShowEntry(direction > 0 ? _firstEntries[0] : _firstEntries[^1]);
            return;
        }
        if ((direction > 0 ? _nextId : _prevId) is { } target) _ = ShowEntry(target);
    }

    private void OnRootKeyDown(object sender, KeyRoutedEventArgs e)
    {
        // Pfeiltasten blättern nur, wenn kein Eingabefeld sie braucht
        if (FocusManager.GetFocusedElement(Content.XamlRoot) is TextBox or ListViewItem or ListView) return;
        if (e.Key == VirtualKey.Right) { Step(1); e.Handled = true; }
        else if (e.Key == VirtualKey.Left) { Step(-1); e.Handled = true; }
        else if (e.Key == VirtualKey.Escape && SearchPanel.Visibility == Visibility.Visible) { CloseSearch(); e.Handled = true; }
    }

    // ------------------------------------------------------------------ Suche
    private void OnFocusSearch(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        SearchBox.Focus(FocusState.Keyboard);
        args.Handled = true;
    }

    private async void OnSearch(AutoSuggestBox sender, AutoSuggestBoxQuerySubmittedEventArgs args)
    {
        var query = args.QueryText.Trim();
        if (query.Length == 0) { CloseSearch(); return; }
        SearchPanel.Visibility = Visibility.Visible;
        TimelineHost.Visibility = Visibility.Collapsed;
        SearchTitle.Text = $"Suche nach „{query}“ …";
        SearchResults.Items.Clear();
        JsonElement hits;
        try
        {
            hits = await _backend.Call("search", query, null, null, 200);
        }
        catch (BackendException ex)
        {
            SearchTitle.Text = "Suche fehlgeschlagen: " + ex.Message;
            return;
        }
        int count = hits.GetArrayLength();
        SearchTitle.Text = count switch
        {
            0 => $"Keine Treffer für „{query}“",
            1 => $"Ein Treffer für „{query}“",
            _ => $"{count} Treffer für „{query}“" + (count >= 200 ? " (die besten 200)" : ""),
        };
        string? lastDate = null;
        foreach (var hit in hits.EnumerateArray().OrderByDescending(h => h.GetProperty("ts_start").GetInt64()))
        {
            var date = hit.GetProperty("date").GetString()!;
            if (date != lastDate)
            {
                lastDate = date;
                var d = DateOnly.ParseExact(date, "yyyy-MM-dd");
                SearchResults.Items.Add(new ListViewItem
                {
                    Content = new TextBlock { Text = d.ToString("dddd, d. MMMM yyyy", German), Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"] },
                    IsEnabled = false,
                    Margin = new Thickness(0, 8, 0, 0),
                });
            }
            SearchResults.Items.Add(new ListViewItem { Content = HitView(hit), Tag = hit.GetProperty("id").GetInt64() });
        }
    }

    private static FrameworkElement HitView(JsonElement hit)
    {
        var app = hit.GetProperty("process_name").GetString();
        var head = new TextBlock { TextTrimming = TextTrimming.CharacterEllipsis };
        head.Inlines.Add(new Run { Text = hit.GetProperty("time_label").GetString() + "  ", FontWeight = FontWeights.SemiBold });
        head.Inlines.Add(new Run { Text = (string.IsNullOrEmpty(app) ? "Unbekannt" : app) + " – " + hit.GetProperty("window_title").GetString() });
        var snippet = new TextBlock { TextWrapping = TextWrapping.Wrap, MaxLines = 2, FontSize = 12, Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"] };
        // Fundstellen markiert Zeitspur mit den Steuerzeichen 2 (Anfang) und 3 (Ende)
        bool mark = false;
        foreach (var part in (hit.GetProperty("snippet").GetString() ?? "").Split('\u0002', '\u0003'))
        {
            if (part.Length > 0)
            {
                var run = new Run { Text = part };
                if (mark)
                {
                    run.FontWeight = FontWeights.Bold;
                    run.Foreground = (Brush)Application.Current.Resources["TextFillColorPrimaryBrush"];
                }
                snippet.Inlines.Add(run);
            }
            mark = !mark;
        }
        var panel = new StackPanel { Spacing = 2, Padding = new Thickness(0, 4, 0, 4) };
        panel.Children.Add(head);
        if (snippet.Inlines.Count > 0) panel.Children.Add(snippet);
        return panel;
    }

    // Ein Treffer öffnet sich per Klick, mit der Eingabetaste oder per Bedienungshilfe (Auswahl)
    private async void OnSearchResultSelected(object sender, SelectionChangedEventArgs e)
    {
        if (SearchResults.SelectedItem is not ListViewItem { Tag: long entryId }) return;
        CloseSearch();
        _entryId = null;
        await ShowEntry(entryId);
    }

    private void OnCloseSearch(object sender, RoutedEventArgs e) => CloseSearch();

    private void CloseSearch()
    {
        SearchPanel.Visibility = Visibility.Collapsed;
        TimelineHost.Visibility = Visibility.Visible;
        Render();
    }

    // ------------------------------------------------------------------ Hilfen
    private static long? OptionalId(JsonElement obj, string name) =>
        obj.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt64() : null;

    private static FrameworkElement Positioned(FrameworkElement element, double x, double y)
    {
        Canvas.SetLeft(element, x);
        Canvas.SetTop(element, y);
        return element;
    }

    private static string Time(long ms) => DateTimeOffset.FromUnixTimeMilliseconds(ms).ToLocalTime().ToString("HH:mm");

    private static string FormatDuration(long ms)
    {
        var t = TimeSpan.FromMilliseconds(Math.Max(0, ms));
        if (t.TotalHours >= 1) return $"{(int)t.TotalHours} h {t.Minutes} min";
        if (t.TotalMinutes >= 1) return $"{(int)t.TotalMinutes} min";
        return $"{t.Seconds} s";
    }

    private static Color ParseColor(string? hex, Color fallback)
    {
        if (string.IsNullOrEmpty(hex) || hex[0] != '#' || hex.Length != 7) return fallback;
        try
        {
            return Color.FromArgb(255, Convert.ToByte(hex[1..3], 16), Convert.ToByte(hex[3..5], 16), Convert.ToByte(hex[5..7], 16));
        }
        catch (FormatException)
        {
            return fallback;
        }
    }
}
