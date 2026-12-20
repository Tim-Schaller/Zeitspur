using System.Globalization;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text.Json;
using Microsoft.UI;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Shapes;
using Windows.Storage.Streams;
using Windows.UI;

namespace Zeitspur.UI;

/// <summary>
/// Hauptfenster: ein Tag als Zeitstrahl. Oben die Ereignisse (Termine, Gespräche ...), darunter je Monitor eine
/// Spur mit den Programmblöcken. Blöcke sind flach wie Termine im Kalender, Farbe steht nur für Daten.
/// </summary>
public sealed partial class MainWindow : Window
{
    private const double LabelWidth = 96;
    private const double AxisHeight = 28;
    private const double LaneHeight = 56;
    private const double LaneGap = 10;
    private const double Pad = 16;

    // wie plugins.LANES in Zeitspur
    private static readonly string[] LaneOrder = ["Termine", "Gespräche", "Mails", "Mitteilungen", "Web", "Entwicklung", "PC", "Orte"];

    private static readonly CultureInfo German = CultureInfo.GetCultureInfo("de-DE");

    private readonly Backend _backend;
    private DateOnly _day = DateOnly.FromDateTime(DateTime.Now);
    private JsonElement? _dayData;
    private bool _paused;
    private Border? _selected;

    public MainWindow(Backend backend)
    {
        _backend = backend;
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1400, 820));
        // Schließen versteckt nur - die Aufnahme läuft in Zeitspur weiter.
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            HideWindow();
        };
    }

    public void ShowAndActivate()
    {
        AppWindow.Show();
        Activate();
        _ = _backend.Notify("shown");
        _ = LoadDay();
        RefreshState();
    }

    public void HideWindow()
    {
        AppWindow.Hide();
        _ = _backend.Notify("hidden");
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
        var today = DateOnly.FromDateTime(DateTime.Now);
        NextDay.IsEnabled = _day < today;
        DayTitle.Text = _day == today ? "Heute, " + _day.ToString("d. MMMM yyyy", German)
                                      : _day.ToString("dddd, d. MMMM yyyy", German);
        try
        {
            _dayData = await _backend.Call("get_day", _day.ToString("yyyy-MM-dd"));
        }
        catch (BackendException ex)
        {
            DaySummary.Text = "Fehler: " + ex.Message;
            _dayData = null;
        }
        Render();
    }

    private void OnTimelineSizeChanged(object sender, SizeChangedEventArgs e) => Render();

    // ------------------------------------------------------------------ Zeitstrahl zeichnen
    private void Render()
    {
        Timeline.Children.Clear();
        _selected = null;
        if (_dayData is not { } day) return;

        var lanes = day.GetProperty("lanes");
        var events = day.GetProperty("events");
        long total = day.GetProperty("total_entries").GetInt64();
        long active = day.GetProperty("active_ms").GetInt64();
        DaySummary.Text = total == 0 ? "Keine Aufnahmen"
            : $"{FormatDuration(active)} aktiv · {total} Einträge · {lanes.GetArrayLength()} Monitor{(lanes.GetArrayLength() == 1 ? "" : "e")}";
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

        double width = TimelineHost.ActualWidth - LabelWidth - 2 * Pad;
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
        // Stundenachse mit feinen Linien über die ganze Höhe
        int laneCount = lanes.GetArrayLength() + eventLanes.Count;
        double bottom = y + AxisHeight + laneCount * (LaneHeight + LaneGap);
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
            AddLaneLabel(group.Key, y, secondary);
            Timeline.Children.Add(Positioned(new Border { Width = width, Height = LaneHeight, CornerRadius = new CornerRadius(6), Background = laneFill }, LabelWidth + Pad, y));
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

        foreach (var lane in lanes.EnumerateArray())
        {
            AddLaneLabel($"Monitor {lane.GetProperty("monitor_id").GetInt32()}", y, secondary);
            Timeline.Children.Add(Positioned(new Border { Width = width, Height = LaneHeight, CornerRadius = new CornerRadius(6), Background = laneFill }, LabelWidth + Pad, y));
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
                long entryId = b.GetProperty("id").GetInt64();
                block.Tapped += (_, _) => Select(block, entryId, app, title, s, e);
            }
            y += LaneHeight + LaneGap;
        }

        // Jetzt-Linie
        long now = DateTimeOffset.Now.ToUnixTimeMilliseconds();
        if (now > from && now < to)
        {
            var accent = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"];
            Timeline.Children.Add(Positioned(new Rectangle { Width = 2, Height = bottom - Pad - AxisHeight + 4, Fill = accent }, X(now) - 1, Pad + AxisHeight - 4));
        }
    }

    private void AddLaneLabel(string text, double y, Brush brush)
    {
        var label = new TextBlock { Text = text, FontSize = 12, Foreground = brush, Width = LabelWidth, TextTrimming = TextTrimming.CharacterEllipsis };
        Timeline.Children.Add(Positioned(label, Pad, y + LaneHeight / 2 - 9));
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

    private async void Select(Border block, long entryId, string app, string title, long start, long end)
    {
        if (_selected is not null) _selected.BorderThickness = new Thickness(0);
        _selected = block;
        block.BorderBrush = (Brush)Application.Current.Resources["TextFillColorPrimaryBrush"];
        block.BorderThickness = new Thickness(2);

        DetailHint.Visibility = Visibility.Collapsed;
        DetailApp.Text = app;
        DetailTitle.Text = title;
        DetailTime.Text = $"{Time(start)} – {Time(end)} · {FormatDuration(end - start)}";
        try
        {
            var thumb = await _backend.Call("get_thumbnail", entryId, 640);
            if (thumb.ValueKind != JsonValueKind.Object) { ThumbFrame.Visibility = Visibility.Collapsed; return; }
            var uri = thumb.GetProperty("data_uri").GetString() ?? "";
            var bytes = Convert.FromBase64String(uri[(uri.IndexOf(',') + 1)..]);
            using var stream = new InMemoryRandomAccessStream();
            await stream.WriteAsync(bytes.AsBuffer());
            stream.Seek(0);
            var image = new BitmapImage();
            await image.SetSourceAsync(stream);
            Thumb.Source = image;
            ThumbFrame.Visibility = Visibility.Visible;
        }
        catch (Exception)
        {
            ThumbFrame.Visibility = Visibility.Collapsed;
        }
    }

    // ------------------------------------------------------------------ Hilfen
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
