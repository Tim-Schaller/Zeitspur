using System.Globalization;
using System.Text.Json;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.Globalization.NumberFormatting;

namespace Zeitspur.UI;

/// <summary>
/// Einstellungen als eigenes Fenster im Stil der Windows-Einstellungen. Jede Änderung geht kurz danach einzeln
/// an save_config - wie am Mac, ohne Speichern-Knopf. Fehler (etwa ein Wert außerhalb der Grenzen) zeigt die rote
/// Leiste oben; der Wert in Zeitspur bleibt dann der alte.
/// </summary>
public sealed partial class SettingsWindow : Window
{
    private static readonly TimeSpan TypingDelay = TimeSpan.FromMilliseconds(700);

    private readonly Backend _backend;
    private readonly DispatcherQueue _ui;
    private readonly Dictionary<string, DispatcherQueueTimer> _pending = new();
    private readonly Dictionary<string, object?> _latest = new();
    private Dictionary<string, JsonElement> _values = new();
    private Dictionary<string, bool> _features = new();
    private string _version = "";
    private bool _building;

    public SettingsWindow(Backend backend)
    {
        _backend = backend;
        _ui = DispatcherQueue.GetForCurrentThread();
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1180, 820));
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            AppWindow.Hide();
        };
    }

    public async Task ShowAndLoad(string? page = null)
    {
        AppWindow.Show();
        Activate();
        ErrorBar.IsOpen = false;
        try
        {
            var config = await _backend.Call("get_config");
            _values = config.EnumerateObject().ToDictionary(p => p.Name, p => p.Value.Clone());
            var state = await _backend.Call("get_state");
            _version = state.GetProperty("version").GetString() ?? "";
            _features = state.GetProperty("features").EnumerateObject().ToDictionary(p => p.Name, p => p.Value.ValueKind == JsonValueKind.True);
        }
        catch (BackendException ex)
        {
            ShowError("Einstellungen konnten nicht gelesen werden: " + ex.Message);
            return;
        }
        Nav.MenuItems.Clear();
        foreach (var p in SettingsCatalog.Pages.Where(p => p.Feature is null || _features.GetValueOrDefault(p.Feature)))
            Nav.MenuItems.Add(new NavigationViewItem { Content = p.Title, Icon = new FontIcon { Glyph = p.Glyph }, Tag = p.Title });
        var first = Nav.MenuItems.OfType<NavigationViewItem>().FirstOrDefault(i => (string)i.Tag == page)
                    ?? Nav.MenuItems.OfType<NavigationViewItem>().First();
        Nav.SelectedItem = null;
        Nav.SelectedItem = first;
    }

    private void OnPageSelected(NavigationView sender, NavigationViewSelectionChangedEventArgs args)
    {
        if (args.SelectedItem is not NavigationViewItem { Tag: string title }) return;
        var page = SettingsCatalog.Pages.First(p => p.Title == title);
        PageTitle.Text = page.Title;
        _building = true;
        PageContent.Children.Clear();
        foreach (var section in page.Sections) AddSection(section);
        if (page.Actions) AddActions();
        _building = false;
    }

    // ------------------------------------------------------------------ Aufbau
    private void AddSection(SettingSection section)
    {
        PageContent.Children.Add(new TextBlock
        {
            Text = section.Title,
            Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"],
            Margin = new Thickness(0, 20, 0, 6),
        });
        foreach (var field in section.Fields) PageContent.Children.Add(FieldCard(field));
        if (section.Footer.Length > 0)
        {
            PageContent.Children.Add(new TextBlock
            {
                Text = section.Footer,
                TextWrapping = TextWrapping.WrapWholeWords,
                Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
                Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
                Margin = new Thickness(2, 4, 0, 0),
            });
        }
    }

    /// <summary>Eine Karte wie in den Windows-Einstellungen: Text links, Bedienelement rechts (Listen darunter).</summary>
    private static Border Card(string label, string help, FrameworkElement control, bool below = false)
    {
        var text = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Spacing = 2 };
        text.Children.Add(new TextBlock { Text = label, TextWrapping = TextWrapping.WrapWholeWords });
        if (help.Length > 0)
        {
            text.Children.Add(new TextBlock
            {
                Text = help,
                TextWrapping = TextWrapping.WrapWholeWords,
                Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
                Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
            });
        }
        var grid = new Grid { ColumnSpacing = 24, RowSpacing = 10 };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        grid.Children.Add(text);
        if (below)
        {
            Grid.SetRow(control, 1);
            Grid.SetColumnSpan(control, 2);
        }
        else
        {
            Grid.SetColumn(control, 1);
            control.VerticalAlignment = VerticalAlignment.Center;
        }
        grid.Children.Add(control);
        return new Border
        {
            Child = grid,
            Padding = new Thickness(16, 12, 16, 12),
            MinHeight = 68,
            CornerRadius = new CornerRadius(4),
            BorderThickness = new Thickness(1),
            Background = (Brush)Application.Current.Resources["CardBackgroundFillColorDefaultBrush"],
            BorderBrush = (Brush)Application.Current.Resources["CardStrokeColorDefaultBrush"],
        };
    }

    private Border FieldCard(SettingField f)
    {
        var value = _values.GetValueOrDefault(f.Key);
        FrameworkElement control;
        bool below = false;
        switch (f.Kind)
        {
            case FieldKind.Bool:
            {
                var toggle = new ToggleSwitch { OnContent = "Ein", OffContent = "Aus", IsOn = value.ValueKind == JsonValueKind.True, MinWidth = 0 };
                toggle.Toggled += (_, _) => Queue(f.Key, toggle.IsOn, TimeSpan.Zero);
                control = toggle;
                break;
            }
            case FieldKind.Integer or FieldKind.Number or FieldKind.OptionalNumber:
            {
                var box = new NumberBox
                {
                    Minimum = f.Min,
                    Maximum = f.Max,
                    SmallChange = f.Step,
                    LargeChange = f.Step * 10,
                    SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact,
                    ValidationMode = NumberBoxValidationMode.InvalidInputOverwritten,
                    Width = 180,
                    NumberFormatter = Formatter(f),
                    Value = value.ValueKind == JsonValueKind.Number ? value.GetDouble() : double.NaN,
                };
                box.ValueChanged += (_, e) =>
                {
                    if (double.IsNaN(e.NewValue))
                    {
                        if (f.Kind == FieldKind.OptionalNumber) Queue(f.Key, "", TypingDelay);
                        else if (!double.IsNaN(e.OldValue)) box.Value = e.OldValue;   // Pflichtfeld: leer gilt nicht
                        return;
                    }
                    Queue(f.Key, f.Kind == FieldKind.Integer ? (object)(long)Math.Round(e.NewValue) : e.NewValue, TypingDelay);
                };
                control = box;
                break;
            }
            case FieldKind.Choice:
            {
                var combo = new ComboBox { MinWidth = 220 };
                var current = value.ValueKind switch
                {
                    JsonValueKind.Number => value.GetRawText(),
                    JsonValueKind.String => value.GetString(),
                    _ => null,
                };
                foreach (var (v, label) in f.Options!)
                {
                    combo.Items.Add(new ComboBoxItem { Content = label, Tag = v });
                    if (v == current) combo.SelectedIndex = combo.Items.Count - 1;
                }
                combo.SelectionChanged += (_, _) =>
                {
                    if (combo.SelectedItem is ComboBoxItem { Tag: string v }) Queue(f.Key, v, TimeSpan.Zero);
                };
                control = combo;
                break;
            }
            case FieldKind.Lines:
            {
                var lines = value.ValueKind == JsonValueKind.Array
                    ? string.Join("\n", value.EnumerateArray().Select(x => x.GetString()))
                    : value.ValueKind == JsonValueKind.String ? value.GetString() ?? "" : "";
                var box = new TextBox
                {
                    Text = lines,
                    AcceptsReturn = true,
                    TextWrapping = TextWrapping.NoWrap,
                    PlaceholderText = f.Placeholder,
                    MinHeight = 120,
                    FontFamily = new FontFamily("Cascadia Mono, Consolas"),
                };
                ScrollViewer.SetHorizontalScrollBarVisibility(box, ScrollBarVisibility.Auto);
                box.TextChanged += (_, _) => Queue(f.Key, box.Text.Replace("\r", "\n"), TypingDelay);
                control = box;
                below = true;
                break;
            }
            case FieldKind.DatabasePath:
            {
                var box = new TextBox { Text = value.ValueKind == JsonValueKind.String ? value.GetString() : "", Width = 420 };
                box.TextChanged += (_, _) => Queue(f.Key, box.Text, TypingDelay);
                var choose = new Button { Content = "Ordner wählen …" };
                choose.Click += async (_, _) =>
                {
                    var picker = new Windows.Storage.Pickers.FolderPicker();
                    picker.FileTypeFilter.Add("*");
                    WinRT.Interop.InitializeWithWindow.Initialize(picker, WinRT.Interop.WindowNative.GetWindowHandle(this));
                    var folder = await picker.PickSingleFolderAsync();
                    if (folder is not null) box.Text = System.IO.Path.Combine(folder.Path, "zeitspur.db");
                };
                var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
                row.Children.Add(box);
                row.Children.Add(choose);
                control = row;
                break;
            }
            default:
            {
                var box = new TextBox { Text = value.ValueKind == JsonValueKind.String ? value.GetString() : "", PlaceholderText = f.Placeholder, Width = 360 };
                box.TextChanged += (_, _) => Queue(f.Key, box.Text, TypingDelay);
                control = box;
                break;
            }
        }
        control.Name = "f_" + f.Key;   // AutomationId für Tests (tools/win_ui_steuern.ps1)
        return Card(f.Label, f.Help, control, below);
    }

    private static INumberFormatter2 Formatter(SettingField f)
    {
        int digits = f.Kind == FieldKind.Integer ? 0 : Math.Max(1, (int)Math.Ceiling(-Math.Log10(f.Step)));
        return new DecimalFormatter(["de-DE"], "DE")
        {
            FractionDigits = 0,
            IsGrouped = false,
            NumberRounder = new IncrementNumberRounder { Increment = Math.Pow(10, -digits), RoundingAlgorithm = RoundingAlgorithm.RoundHalfUp },
        };
    }

    private void AddActions()
    {
        PageContent.Children.Add(new TextBlock
        {
            Text = "Daten",
            Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"],
            Margin = new Thickness(0, 20, 0, 6),
        });
        PageContent.Children.Add(Card("Datenordner", "Konfiguration, Schlüsseldatei und Sicherungen.", ActionButton("Öffnen", "open_data_dir", "OpenDataDir")));
        PageContent.Children.Add(Card("Protokolle", "Hilfreich, wenn etwas nicht funktioniert.", ActionButton("Öffnen", "open_logs", "OpenLogs")));
        PageContent.Children.Add(Card("Datenbank verdichten", "Gibt den Platz gelöschter Einträge an Windows zurück. Kann bei großen Datenbanken einige Minuten dauern.",
                                      ActionButton("Verdichten", "compact_database", "CompactDatabase")));
        PageContent.Children.Add(new TextBlock
        {
            Text = $"Zeitspur {_version}",
            Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
            Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
            Margin = new Thickness(2, 16, 0, 0),
        });
    }

    private Button ActionButton(string text, string method, string name)
    {
        var button = new Button { Content = text, MinWidth = 120, Name = name };
        button.Click += async (_, _) =>
        {
            button.IsEnabled = false;
            try
            {
                var result = await _backend.Call(method);
                if (result.ValueKind == JsonValueKind.Object && result.TryGetProperty("message", out var m))
                    ShowSaved(m.GetString() ?? "");
            }
            catch (BackendException ex)
            {
                ShowError(ex.Message);
            }
            finally
            {
                button.IsEnabled = true;
            }
        };
        return button;
    }

    // ------------------------------------------------------------------ Speichern
    /// <summary>Wert vormerken und nach kurzer Pause speichern - Tippen soll nicht bei jedem Zeichen speichern.</summary>
    private void Queue(string key, object? value, TimeSpan delay)
    {
        if (_building) return;
        _latest[key] = value;
        if (!_pending.TryGetValue(key, out var timer))
        {
            timer = _ui.CreateTimer();
            timer.IsRepeating = false;
            timer.Tick += (_, _) => _ = Save(key, _latest[key]);
            _pending[key] = timer;
        }
        timer.Stop();
        timer.Interval = delay == TimeSpan.Zero ? TimeSpan.FromMilliseconds(1) : delay;
        timer.Start();
    }

    private async Task Save(string key, object? value)
    {
        try
        {
            var result = await _backend.Call("save_config", new Dictionary<string, object?> { [key] = value });
            _values[key] = JsonSerializer.SerializeToElement(value);   // beim nächsten Seitenwechsel der neue Wert
            ErrorBar.IsOpen = false;
            if (result.TryGetProperty("restart_required", out var r) && r.ValueKind == JsonValueKind.True)
                RestartBar.IsOpen = true;
            ShowSaved("Gespeichert");
        }
        catch (BackendException ex)
        {
            // Zeitspur meldet den Schlüssel aus config.yaml ("map_tile_url muss ...") - hier steht die Feldbezeichnung
            var field = SettingsCatalog.Pages.SelectMany(p => p.Sections).SelectMany(s => s.Fields).FirstOrDefault(f => f.Key == key);
            var message = ex.Message;
            if (field is not null && message.StartsWith(key)) message = $"„{field.Label}“{message[key.Length..]}";
            ShowError(message);
        }
    }

    private void ShowError(string message)
    {
        ErrorBar.Message = message;
        ErrorBar.IsOpen = true;
    }

    private async void ShowSaved(string text)
    {
        SavedNote.Text = text;
        await Task.Delay(2500);
        if (SavedNote.Text == text) SavedNote.Text = "";
    }
}
