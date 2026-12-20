using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace Zeitspur.UI;

/// <summary>
/// Ersteinrichtung als Assistent wie am Mac: Willkommen, Grundeinstellungen, Plugins, Fertig. Am Ende
/// complete_setup (legt Schlüssel und verschlüsselte Datenbank an); danach erscheint der Zeitstrahl.
/// </summary>
public sealed partial class SetupWindow : Window
{
    private readonly Backend _backend;
    private readonly Action _onDone;
    private int _page;
    private Dictionary<string, JsonElement> _config = new();
    private List<JsonElement> _plugins = new();
    private readonly HashSet<string> _picks = new();

    // Gewählte Grundeinstellungen
    private double _retention = 30, _interval = 5;
    private bool _autostart = true;
    private bool _busy;
    private string? _error;

    public SetupWindow(Backend backend, Action onDone)
    {
        _backend = backend;
        _onDone = onDone;
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.Resize(new Windows.Graphics.SizeInt32(900, 760));
        // Schließen vor dem Ende: Zeitspur läuft im Infobereich weiter und fragt beim nächsten Öffnen erneut.
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            AppWindow.Hide();
        };
    }

    public async Task ShowAndLoad()
    {
        AppWindow.Show();
        Activate();
        try
        {
            var config = await _backend.Call("get_config");
            _config = config.EnumerateObject().ToDictionary(p => p.Name, p => p.Value.Clone());
            var plugins = await _backend.Call("list_plugins");
            _plugins = plugins.EnumerateArray().Select(p => p.Clone()).ToList();
        }
        catch (BackendException ex)
        {
            _error = ex.Message;
        }
        if (_config.TryGetValue("retention_days", out var r) && r.ValueKind == JsonValueKind.Number) _retention = r.GetDouble();
        if (_config.TryGetValue("capture_interval_seconds", out var i) && i.ValueKind == JsonValueKind.Number) _interval = i.GetDouble();
        if (_config.TryGetValue("autostart", out var a)) _autostart = a.ValueKind != JsonValueKind.False;
        _page = 0;
        Build();
    }

    // ------------------------------------------------------------------ Seiten
    private void Build()
    {
        Page.Children.Clear();
        Pips.SelectedPageIndex = _page;
        BackButton.Visibility = _page == 0 ? Visibility.Collapsed : Visibility.Visible;
        BackButton.IsEnabled = !_busy;
        NextButton.IsEnabled = !_busy;
        NextButton.Content = _page == 3 ? (_busy ? "Wird eingerichtet …" : "Zeitspur starten") : "Weiter";
        switch (_page)
        {
            case 0: Welcome(); break;
            case 1: Basics(); break;
            case 2: PluginPicks(); break;
            default: Ready(); break;
        }
    }

    private void Welcome()
    {
        Page.Children.Add(new FontIcon { Glyph = "\uE81C", FontSize = 64, Margin = new Thickness(0, 24, 0, 0),
                                         Foreground = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"] });
        Page.Children.Add(Center(new TextBlock { Text = "Willkommen bei Zeitspur", Style = (Style)Application.Current.Resources["TitleLargeTextBlockStyle"] }));
        Page.Children.Add(Center(Secondary("Zeitspur merkt sich, woran du am PC gearbeitet hast – damit du und Claude später nachsehen könnt, was wann war.")));
        var points = new StackPanel { Spacing = 14, Margin = new Thickness(0, 16, 0, 0), HorizontalAlignment = HorizontalAlignment.Center };
        points.Children.Add(Point("\uE722", "Bildschirmfotos mit erkanntem Text", "Nur wenn sich etwas ändert – beim Spielen und in Pausen nimmt Zeitspur nichts auf."));
        points.Children.Add(Point("\uE72E", "Verschlüsselt auf diesem PC", "Der Schlüssel ist an dein Windows-Konto gebunden, nichts verlässt den Rechner."));
        points.Children.Add(Point("\uED1A", "Ausnahmen und private Fenster", "Ausgeschlossene Programme und private Browserfenster werden geschwärzt."));
        Page.Children.Add(points);
        if (_error is not null) Page.Children.Add(new InfoBar { IsOpen = true, IsClosable = false, Severity = InfoBarSeverity.Error, Message = _error });
    }

    private void Basics()
    {
        Header("\uE9E9", "Grundeinstellungen", "Alles lässt sich später in den Einstellungen ändern.");
        Page.Children.Add(Choice("Aufbewahren", "Retention", [(7, "1 Woche"), (14, "2 Wochen"), (30, "1 Monat"), (90, "3 Monate"), (365, "1 Jahr")],
                                 _retention, v => _retention = v));
        Page.Children.Add(Choice("Aufnahme alle", "Interval", [(3, "3 Sekunden"), (5, "5 Sekunden"), (10, "10 Sekunden"), (30, "30 Sekunden")],
                                 _interval, v => _interval = v));
        var toggle = new ToggleSwitch { IsOn = _autostart, OnContent = "Ein", OffContent = "Aus", Name = "Autostart",
                                        Header = "Beim Anmelden bei Windows starten" };
        toggle.Toggled += (_, _) => _autostart = toggle.IsOn;
        Page.Children.Add(toggle);
        Page.Children.Add(Secondary("Sonst nimmt Zeitspur nach einem Neustart des PCs nichts auf, bis du es selbst öffnest."));
    }

    private void PluginPicks()
    {
        Header("\uEA86", "Plugins", "Optional: Termine, Anrufe, Commits oder Orte zusätzlich im Zeitstrahl. Zugangsdaten trägst du danach im Plugin-Fenster ein.");
        foreach (var p in _plugins)
        {
            var id = p.GetProperty("id").GetString()!;
            bool available = p.GetProperty("available").GetBoolean();
            var box = new CheckBox { IsChecked = _picks.Contains(id), IsEnabled = available, Name = "pick_" + id };
            var text = new StackPanel();
            text.Children.Add(new TextBlock { Text = $"{p.GetProperty("icon").GetString()}  {p.GetProperty("name").GetString()}",
                                              Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"] });
            text.Children.Add(Secondary(available ? p.GetProperty("summary").GetString() ?? "" : "Nicht verfügbar: " + p.GetProperty("unavailable_reason").GetString()));
            box.Content = text;
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(box, p.GetProperty("name").GetString() ?? id);
            box.Checked += (_, _) => _picks.Add(id);
            box.Unchecked += (_, _) => _picks.Remove(id);
            Page.Children.Add(new Border
            {
                Child = box,
                Padding = new Thickness(12, 8, 12, 8),
                CornerRadius = new CornerRadius(6),
                Background = (Brush)Application.Current.Resources["CardBackgroundFillColorDefaultBrush"],
                BorderBrush = (Brush)Application.Current.Resources["CardStrokeColorDefaultBrush"],
                BorderThickness = new Thickness(1),
            });
        }
    }

    private void Ready()
    {
        Page.Children.Add(new FontIcon { Glyph = "\uE930", FontSize = 64, Margin = new Thickness(0, 24, 0, 0),
                                         Foreground = new SolidColorBrush(Windows.UI.Color.FromArgb(255, 0x2E, 0xA0, 0x43)) });
        Page.Children.Add(Center(new TextBlock { Text = "Fast geschafft", Style = (Style)Application.Current.Resources["TitleLargeTextBlockStyle"] }));
        Page.Children.Add(Center(Secondary("Zeitspur erzeugt jetzt den Schlüssel, legt die verschlüsselte Datenbank an und beginnt mit der Aufnahme. Im Infobereich der Taskleiste siehst du jederzeit, ob gerade aufgenommen wird.")));
        if (_error is not null)
            Page.Children.Add(new InfoBar { IsOpen = true, IsClosable = false, Severity = InfoBarSeverity.Error, Title = "Nicht eingerichtet", Message = _error, Name = "SetupError" });
    }

    // ------------------------------------------------------------------ Blättern und Abschließen
    private void OnBack(object sender, RoutedEventArgs e)
    {
        if (_page > 0) { _page--; Build(); }
    }

    private async void OnNext(object sender, RoutedEventArgs e)
    {
        if (_page < 3) { _page++; Build(); return; }
        _busy = true;
        _error = null;
        Build();
        try
        {
            var values = new Dictionary<string, object?>
            {
                ["retention_days"] = (long)_retention,
                ["capture_interval_seconds"] = (long)_interval,
                ["autostart"] = _autostart,
                ["installed_plugins"] = _picks.ToList(),
            };
            var info = await _backend.Call("complete_setup", values);
            if (info.TryGetProperty("ok", out var ok) && ok.ValueKind == JsonValueKind.True)
            {
                AppWindow.Hide();
                _onDone();
                return;
            }
            _error = "Die Datenbank konnte nicht angelegt werden – Einzelheiten stehen im Protokoll.";
        }
        catch (BackendException ex)
        {
            _error = ex.Message;
        }
        _busy = false;
        Build();
    }

    // ------------------------------------------------------------------ Bausteine
    private static FrameworkElement Center(FrameworkElement element)
    {
        element.HorizontalAlignment = HorizontalAlignment.Center;
        if (element is TextBlock t) t.TextAlignment = TextAlignment.Center;
        return element;
    }

    private static TextBlock Secondary(string text) => new()
    {
        Text = text,
        TextWrapping = TextWrapping.WrapWholeWords,
        Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
    };

    private static FrameworkElement Point(string glyph, string title, string text)
    {
        var grid = new Grid { ColumnSpacing = 14 };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(32) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.Children.Add(new FontIcon { Glyph = glyph, FontSize = 22, VerticalAlignment = VerticalAlignment.Top,
                                         Foreground = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"] });
        var stack = new StackPanel { Spacing = 2 };
        stack.Children.Add(new TextBlock { Text = title, Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"] });
        stack.Children.Add(Secondary(text));
        Grid.SetColumn(stack, 1);
        grid.Children.Add(stack);
        grid.MaxWidth = 560;
        return grid;
    }

    private void Header(string glyph, string title, string text)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12, Margin = new Thickness(0, 16, 0, 0) };
        row.Children.Add(new FontIcon { Glyph = glyph, FontSize = 28, Foreground = (Brush)Application.Current.Resources["AccentFillColorDefaultBrush"] });
        row.Children.Add(new TextBlock { Text = title, Style = (Style)Application.Current.Resources["TitleTextBlockStyle"], VerticalAlignment = VerticalAlignment.Center });
        Page.Children.Add(row);
        Page.Children.Add(Secondary(text));
    }

    private static FrameworkElement Choice(string label, string name, (double Value, string Label)[] options, double current, Action<double> set)
    {
        var combo = new ComboBox { Header = label, MinWidth = 240, Name = name };
        foreach (var (v, text) in options)
        {
            combo.Items.Add(new ComboBoxItem { Content = text, Tag = v });
            if (Math.Abs(v - current) < 0.001) combo.SelectedIndex = combo.Items.Count - 1;
        }
        if (combo.SelectedIndex < 0)
        {
            combo.Items.Add(new ComboBoxItem { Content = $"{current:0} (bisher)", Tag = current });
            combo.SelectedIndex = combo.Items.Count - 1;
        }
        combo.SelectionChanged += (_, _) => { if (combo.SelectedItem is ComboBoxItem { Tag: double v }) set(v); };
        return combo;
    }
}
