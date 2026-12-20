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
        // Das Suchfeld liegt in der Titelleiste - dort muss es Klicks bekommen, statt das Fenster zu ziehen.
        // Pfeiltasten auch dann, wenn ein Element sie schon verarbeitet hat (ScrollViewer, Knöpfe)
        Root.AddHandler(UIElement.KeyDownEvent, new KeyEventHandler(OnRootKeyDown), true);
        SearchBox.SizeChanged += (_, _) => UpdateTitleBarRegions();
        TitleBar.SizeChanged += (_, _) => UpdateTitleBarRegions();
    }

    public void ShowAndActivate()
    {
        AppWindow.Show();
        Activate();
        TimelineScroll.Focus(FocusState.Programmatic);   // nicht das Suchfeld - sonst landen die Pfeiltasten dort
        _ = _backend.Notify("shown");
        _ = LoadDay();
        RefreshState();
    }

    public void HideWindow()
    {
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
        }
        catch (BackendException)
        {
            StateText.Text = "Zustand unbekannt";
        }
    }

    private void OnSettings(object sender, RoutedEventArgs e) => _openSettings();
    private void OnPlugins(object sender, RoutedEventArgs e) => _openPlugins();

    /// <summary>Tag neu laden, z. B. nachdem sich die Plugins geändert haben.</summary>
    public void Reload() => _ = LoadDay();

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

        double y = Pad;
        int laneCount = monitors + eventLanes.Count;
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
