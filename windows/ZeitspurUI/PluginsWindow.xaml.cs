using System.Text.Json;
using Microsoft.UI;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.UI;

namespace Zeitspur.UI;

/// <summary>
/// Plugins: links die Liste (hinzugefügt, dann verfügbar), rechts die Details. Name, Beschreibung, Felder und
/// Hinweise kommen aus plugins.py (list_plugins) - die Oberfläche kennt kein Plugin beim Namen.
/// </summary>
public sealed partial class PluginsWindow : Window
{
    private readonly Backend _backend;
    private readonly Action? _onChange;
    private List<JsonElement> _plugins = new();
    private string? _selectedId;
    private bool _busy;

    // Eingaben im Detailbereich, nach Feldschlüssel
    private readonly Dictionary<string, Func<object?>> _credentialInputs = new();
    private readonly Dictionary<string, Func<object?>> _settingInputs = new();

    public PluginsWindow(Backend backend, Action? onChange = null)
    {
        _backend = backend;
        _onChange = onChange;
        InitializeComponent();
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBar);
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1240, 860));
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            AppWindow.Hide();
        };
    }

    public async Task ShowAndLoad(string? select = null)
    {
        AppWindow.Show();
        Activate();
        MessageBar.IsOpen = false;
        if (select is not null) _selectedId = select;
        await Reload();
    }

    private async Task Reload()
    {
        try
        {
            var list = await _backend.Call("list_plugins");
            _plugins = list.EnumerateArray().Select(p => p.Clone()).ToList();
        }
        catch (BackendException ex)
        {
            ShowMessage(ex.Message, InfoBarSeverity.Error);
            return;
        }
        BuildList();
    }

    // ------------------------------------------------------------------ Liste
    private void BuildList()
    {
        PluginList.SelectionChanged -= OnPluginSelected;
        PluginList.Items.Clear();
        ListViewItem? toSelect = null;
        foreach (var (title, installed) in new[] { ("Hinzugefügt", true), ("Verfügbar", false) })
        {
            var group = _plugins.Where(p => p.GetProperty("installed").GetBoolean() == installed).ToList();
            if (group.Count == 0) continue;
            PluginList.Items.Add(new ListViewItem
            {
                Content = new TextBlock { Text = title, Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"] },
                IsEnabled = false,
                Margin = new Thickness(0, 8, 0, 0),
            });
            foreach (var p in group)
            {
                var id = p.GetProperty("id").GetString()!;
                var item = new ListViewItem { Content = ListRow(p), Tag = id };
                AutomationName(item, p.GetProperty("name").GetString() ?? id);
                PluginList.Items.Add(item);
                if (id == _selectedId) toSelect = item;
            }
        }
        toSelect ??= PluginList.Items.OfType<ListViewItem>().FirstOrDefault(i => i.Tag is string);
        PluginList.SelectedItem = toSelect;
        PluginList.SelectionChanged += OnPluginSelected;
        if (toSelect?.Tag is string sel)
        {
            _selectedId = sel;
            BuildDetail();
        }
    }

    private static void AutomationName(DependencyObject element, string name) =>
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(element, name);

    private static FrameworkElement ListRow(JsonElement p)
    {
        var grid = new Grid { ColumnSpacing = 12, Padding = new Thickness(0, 6, 0, 6) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.Children.Add(Icon(p, 32));
        var text = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
        text.Children.Add(new TextBlock { Text = p.GetProperty("name").GetString(), TextTrimming = TextTrimming.CharacterEllipsis });
        var problem = p.GetProperty("problem");
        var sub = problem.ValueKind == JsonValueKind.String ? "⚠ " + problem.GetString()
            : !p.GetProperty("available").GetBoolean() ? "Nicht verfügbar"
            : p.GetProperty("summary").GetString();
        text.Children.Add(new TextBlock
        {
            Text = sub,
            TextTrimming = TextTrimming.CharacterEllipsis,
            Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
            Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
        });
        Grid.SetColumn(text, 1);
        grid.Children.Add(text);
        return grid;
    }

    /// <summary>Symbol des Plugins auf einem zarten Hintergrund in seiner Farbe.</summary>
    private static Border Icon(JsonElement p, double size)
    {
        var color = ParseColor(p.GetProperty("color").GetString());
        return new Border
        {
            Width = size,
            Height = size,
            CornerRadius = new CornerRadius(size / 4),
            Background = new SolidColorBrush(Color.FromArgb(0x2B, color.R, color.G, color.B)),
            Child = new TextBlock
            {
                Text = p.GetProperty("icon").GetString() ?? "•",
                FontSize = size * 0.5,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            },
        };
    }

    private void OnPluginSelected(object sender, SelectionChangedEventArgs e)
    {
        if (PluginList.SelectedItem is not ListViewItem { Tag: string id }) return;
        _selectedId = id;
        MessageBar.IsOpen = false;
        BuildDetail();
    }

    // ------------------------------------------------------------------ Details
    private JsonElement? Selected => _plugins.FirstOrDefault(p => p.GetProperty("id").GetString() == _selectedId) is { ValueKind: JsonValueKind.Object } p ? p : null;

    private void BuildDetail()
    {
        Detail.Children.Clear();
        _credentialInputs.Clear();
        _settingInputs.Clear();
        if (Selected is not { } p) return;
        var id = p.GetProperty("id").GetString()!;
        bool installed = p.GetProperty("installed").GetBoolean();
        bool available = p.GetProperty("available").GetBoolean();

        // Kopf: Symbol, Name, Merkmale, Hinzufügen/Entfernen
        var head = new Grid { ColumnSpacing = 16, Margin = new Thickness(0, 4, 0, 8) };
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        head.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        head.Children.Add(Icon(p, 56));
        var title = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Spacing = 6 };
        title.Children.Add(new TextBlock { Text = p.GetProperty("name").GetString(), Style = (Style)Application.Current.Resources["SubtitleTextBlockStyle"] });
        var badges = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6 };
        badges.Children.Add(Badge(p.GetProperty("network").GetString() == "online" ? "online" : "lokal"));
        badges.Children.Add(Badge(p.GetProperty("account").GetString() switch
        {
            "token" => "Zugangsdaten nötig",
            "app" => "App-Registrierung (Admin)",
            _ => "ohne Konto",
        }));
        if (p.GetProperty("observes").GetBoolean()) badges.Children.Add(Badge("ab Hinzufügen"));
        if (p.GetProperty("privacy").GetString() is { Length: > 0 }) badges.Children.Add(Badge("sensibel"));
        title.Children.Add(badges);
        Grid.SetColumn(title, 1);
        head.Children.Add(title);
        var action = installed
            ? new Button { Content = "Entfernen …", Name = "RemovePlugin" }
            : new Button { Content = "Hinzufügen", Name = "AddPlugin", Style = (Style)Application.Current.Resources["AccentButtonStyle"], IsEnabled = available };
        action.Click += installed ? (_, _) => ConfirmRemove(id, p.GetProperty("name").GetString() ?? id)
                                  : (_, _) => _ = Run("add_plugin", "Hinzugefügt.", id);
        action.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(action, 2);
        head.Children.Add(action);
        Detail.Children.Add(head);

        // Was fehlt noch? (nur bei hinzugefügten Plugins)
        if (!available)
            Detail.Children.Add(new InfoBar { IsOpen = true, IsClosable = false, Severity = InfoBarSeverity.Informational, Title = "Nicht verfügbar", Message = p.GetProperty("unavailable_reason").GetString() });
        else if (p.GetProperty("problem").ValueKind == JsonValueKind.String)
            Detail.Children.Add(new InfoBar { IsOpen = true, IsClosable = false, Severity = InfoBarSeverity.Warning, Title = "Noch nicht bereit", Message = p.GetProperty("problem").GetString() });
        if (p.TryGetProperty("live_status", out var live) && live.ValueKind == JsonValueKind.String)
            Detail.Children.Add(new InfoBar { IsOpen = true, IsClosable = false, Severity = InfoBarSeverity.Informational, Message = live.GetString() });

        Section("Was es tut");
        Paragraph(p.GetProperty("description").GetString());
        if (p.GetProperty("records").GetString() is { Length: > 0 } records) Labeled("Erfasst", records);
        if (p.GetProperty("privacy").GetString() is { Length: > 0 } privacy) Labeled("Datenschutz", privacy);

        var steps = p.GetProperty("setup_steps").EnumerateArray().Select(s => s.GetString()).ToList();
        if (steps.Count > 0)
        {
            Section("Einrichtung");
            for (int i = 0; i < steps.Count; i++) Paragraph($"{i + 1}. {steps[i]}");
        }

        if (installed && p.GetProperty("credential_fields").GetArrayLength() > 0) CredentialSection(p, id);
        if (installed && p.GetProperty("setting_fields").GetArrayLength() > 0) SettingsSection(p, id);
        else if (installed && p.GetProperty("credential_fields").GetArrayLength() == 0) TestButtonRow(id);
    }

    private void CredentialSection(JsonElement p, string id)
    {
        Section("Zugangsdaten");
        foreach (var f in p.GetProperty("credential_fields").EnumerateArray())
        {
            var key = f.GetProperty("key").GetString()!;
            var kind = f.GetProperty("kind").GetString();
            FrameworkElement control;
            if (kind == "secret")
            {
                var box = new PasswordBox { PlaceholderText = Placeholder(f), Name = "c_" + key };
                _credentialInputs[key] = () => box.Password;
                control = box;
            }
            else
            {
                var multi = kind is "list" or "secretlist";
                var box = new TextBox { PlaceholderText = Placeholder(f), AcceptsReturn = multi, MinHeight = multi ? 90 : 0, Name = "c_" + key };
                _credentialInputs[key] = () => box.Text.Replace("\r", "\n");
                control = box;
            }
            Field(f, control);
        }
        bool has = p.GetProperty("has_credentials").GetBoolean();
        Paragraph(has ? "Gespeichert – verschlüsselt und an dein Windows-Konto gebunden. Neue Werte ersetzen die alten."
                      : "Werden verschlüsselt gespeichert und an dein Windows-Konto gebunden.", secondary: true);
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8, Margin = new Thickness(0, 4, 0, 0) };
        var save = new Button { Content = "Sichern und testen", Style = (Style)Application.Current.Resources["AccentButtonStyle"], Name = "SaveCredentials" };
        save.Click += (_, _) =>
        {
            var values = _credentialInputs.ToDictionary(kv => kv.Key, kv => kv.Value())
                                          .Where(kv => kv.Value is string s && s.Length > 0)
                                          .ToDictionary(kv => kv.Key, kv => kv.Value);
            if (values.Count == 0) { ShowMessage("Trag zuerst etwas ein.", InfoBarSeverity.Warning); return; }
            _ = Run("save_plugin_credentials", null, id, values);
        };
        row.Children.Add(save);
        if (has)
        {
            var reveal = new Button { Content = "Anzeigen …", Name = "RevealCredentials" };
            reveal.Click += (_, _) => _ = Reveal(id);
            var clear = new Button { Content = "Löschen", Name = "ClearCredentials" };
            clear.Click += (_, _) => _ = Run("clear_plugin_credentials", "Zugangsdaten gelöscht.", id);
            row.Children.Add(reveal);
            row.Children.Add(clear);
            if (p.GetProperty("setting_fields").GetArrayLength() == 0) row.Children.Add(TestButton(id));
        }
        Detail.Children.Add(row);
    }

    private void SettingsSection(JsonElement p, string id)
    {
        Section("Einstellungen");
        var current = p.GetProperty("settings");
        foreach (var f in p.GetProperty("setting_fields").EnumerateArray())
        {
            var key = f.GetProperty("key").GetString()!;
            var value = current.TryGetProperty(key, out var v) ? v : f.GetProperty("default");
            switch (f.GetProperty("kind").GetString())
            {
                case "bool":
                {
                    var toggle = new ToggleSwitch { IsOn = value.ValueKind == JsonValueKind.True, OnContent = "Ein", OffContent = "Aus", Name = "s_" + key };
                    _settingInputs[key] = () => toggle.IsOn;
                    Field(f, toggle);
                    break;
                }
                case "select":
                {
                    var combo = new ComboBox { MinWidth = 260, Name = "s_" + key };
                    foreach (var o in f.GetProperty("options").EnumerateArray())
                    {
                        var opt = o.EnumerateArray().Select(x => x.ToString()).ToList();
                        combo.Items.Add(new ComboBoxItem { Content = opt.Last(), Tag = opt.First() });
                        if (opt.First() == value.ToString()) combo.SelectedIndex = combo.Items.Count - 1;
                    }
                    _settingInputs[key] = () => (combo.SelectedItem as ComboBoxItem)?.Tag;
                    Field(f, combo);
                    break;
                }
                case "folders":
                {
                    var box = new TextBox { Text = Lines(value), AcceptsReturn = true, MinHeight = 90, Name = "s_" + key, PlaceholderText = Placeholder(f) };
                    _settingInputs[key] = () => box.Text.Replace("\r", "\n");
                    var add = new Button { Content = "Ordner hinzufügen …" };
                    add.Click += async (_, _) =>
                    {
                        var picker = new Windows.Storage.Pickers.FolderPicker();
                        picker.FileTypeFilter.Add("*");
                        WinRT.Interop.InitializeWithWindow.Initialize(picker, WinRT.Interop.WindowNative.GetWindowHandle(this));
                        var folder = await picker.PickSingleFolderAsync();
                        if (folder is not null) box.Text = (box.Text.TrimEnd() + "\n" + folder.Path).Trim();
                    };
                    var panel = new StackPanel { Spacing = 6 };
                    panel.Children.Add(box);
                    panel.Children.Add(add);
                    Field(f, panel);
                    break;
                }
                default:
                {
                    var multi = f.GetProperty("kind").GetString() is "list" or "secretlist";
                    var box = new TextBox { Text = multi ? Lines(value) : value.ValueKind is JsonValueKind.Null or JsonValueKind.Undefined ? "" : value.ToString(),
                                            AcceptsReturn = multi, MinHeight = multi ? 90 : 0, PlaceholderText = Placeholder(f), Name = "s_" + key };
                    _settingInputs[key] = () => box.Text.Replace("\r", "\n");
                    Field(f, box);
                    break;
                }
            }
        }
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8, Margin = new Thickness(0, 4, 0, 0) };
        var save = new Button { Content = "Einstellungen sichern", Style = (Style)Application.Current.Resources["AccentButtonStyle"], Name = "SaveSettings" };
        save.Click += (_, _) => _ = Run("save_plugin_settings", "Gesichert.", id, _settingInputs.ToDictionary(kv => kv.Key, kv => kv.Value()));
        row.Children.Add(save);
        row.Children.Add(TestButton(id));
        Detail.Children.Add(row);
    }

    private void TestButtonRow(string id)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 12, 0, 0) };
        row.Children.Add(TestButton(id));
        Detail.Children.Add(row);
    }

    private Button TestButton(string id)
    {
        var test = new Button { Content = "Verbindung testen", Name = "TestPlugin" };
        test.Click += (_, _) => _ = Run("test_plugin", null, id);
        return test;
    }

    // ------------------------------------------------------------------ Aktionen
    /// <summary>Eine Bridge-Aktion: Meldung zeigen (message aus der Antwort oder success), Liste neu laden.</summary>
    private async Task Run(string method, string? success, params object?[] args)
    {
        if (_busy) return;
        _busy = true;
        try
        {
            var result = await _backend.Call(method, args);
            // Ergebnisse von Tests sind reiner Text aus plugins.py: "Fehlgeschlagen: ..." oder ein Befund
            var report = result.ValueKind == JsonValueKind.Object && result.TryGetProperty("message", out var m) && m.GetString() is { Length: > 0 } msg ? msg : null;
            await Reload();
            if (report is not null)
                ShowMessage(report, report.StartsWith("Fehlgeschlagen") ? InfoBarSeverity.Error : InfoBarSeverity.Informational);
            else if (success is not null)
                ShowMessage(success, InfoBarSeverity.Success);
            _onChange?.Invoke();
        }
        catch (BackendException ex)
        {
            ShowMessage(ex.Message, InfoBarSeverity.Error);
        }
        finally
        {
            _busy = false;
        }
    }

    private async void ConfirmRemove(string id, string name)
    {
        var dialog = new ContentDialog
        {
            XamlRoot = Content.XamlRoot,
            Title = $"„{name}“ entfernen?",
            Content = "Die schon erfassten Ereignisse bleiben im Zeitstrahl. Gespeicherte Zugangsdaten werden gelöscht.",
            PrimaryButtonText = "Entfernen",
            CloseButtonText = "Abbrechen",
            DefaultButton = ContentDialogButton.Close,
        };
        if (await dialog.ShowAsync() == ContentDialogResult.Primary) await Run("remove_plugin", "Entfernt.", id);
    }

    /// <summary>Gespeicherte Zugangsdaten anzeigen - nur auf ausdrücklichen Klick.</summary>
    private async Task Reveal(string id)
    {
        JsonElement values;
        try
        {
            values = await _backend.Call("reveal_plugin_credentials", id);
        }
        catch (BackendException ex)
        {
            ShowMessage(ex.Message, InfoBarSeverity.Error);
            return;
        }
        var panel = new StackPanel { Spacing = 8 };
        foreach (var kv in values.EnumerateObject())
        {
            var text = kv.Value.ValueKind == JsonValueKind.Array ? Lines(kv.Value) : kv.Value.ToString();
            var label = Selected?.GetProperty("credential_fields").EnumerateArray()
                .FirstOrDefault(f => f.GetProperty("key").GetString() == kv.Name) is { ValueKind: JsonValueKind.Object } field
                ? field.GetProperty("label").GetString() : kv.Name;
            panel.Children.Add(new TextBlock { Text = label, Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"] });
            panel.Children.Add(new TextBlock { Text = text, IsTextSelectionEnabled = true, TextWrapping = TextWrapping.Wrap, FontFamily = new FontFamily("Cascadia Mono, Consolas") });
        }
        var dialog = new ContentDialog { XamlRoot = Content.XamlRoot, Title = "Gespeicherte Zugangsdaten", Content = panel, CloseButtonText = "Fertig" };
        await dialog.ShowAsync();
    }

    // ------------------------------------------------------------------ Bausteine
    private void Section(string title) => Detail.Children.Add(new TextBlock
    {
        Text = title,
        Style = (Style)Application.Current.Resources["BodyStrongTextBlockStyle"],
        Margin = new Thickness(0, 16, 0, 2),
    });

    private void Paragraph(string? text, bool secondary = false)
    {
        if (string.IsNullOrEmpty(text)) return;
        var block = new TextBlock { Text = text, TextWrapping = TextWrapping.WrapWholeWords, IsTextSelectionEnabled = true };
        if (secondary)
        {
            block.Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"];
            block.Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"];
        }
        Detail.Children.Add(block);
    }

    private void Labeled(string label, string text)
    {
        var block = new TextBlock { TextWrapping = TextWrapping.WrapWholeWords, IsTextSelectionEnabled = true };
        block.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = label + ": ", FontWeight = FontWeights.SemiBold });
        block.Inlines.Add(new Microsoft.UI.Xaml.Documents.Run { Text = text });
        Detail.Children.Add(block);
    }

    private void Field(JsonElement f, FrameworkElement control)
    {
        var panel = new StackPanel { Spacing = 4, Margin = new Thickness(0, 6, 0, 0) };
        var optional = f.GetProperty("optional").GetBoolean();
        if (control is not ToggleSwitch)
            panel.Children.Add(new TextBlock { Text = f.GetProperty("label").GetString() + (optional ? "" : " *") });
        else
            ((ToggleSwitch)control).Header = f.GetProperty("label").GetString();
        AutomationName(control, f.GetProperty("label").GetString() ?? "");
        panel.Children.Add(control);
        if (f.GetProperty("help").GetString() is { Length: > 0 } help)
            panel.Children.Add(new TextBlock
            {
                Text = help,
                TextWrapping = TextWrapping.WrapWholeWords,
                Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"],
                Foreground = (Brush)Application.Current.Resources["TextFillColorSecondaryBrush"],
            });
        Detail.Children.Add(panel);
    }

    private static Border Badge(string text) => new()
    {
        CornerRadius = new CornerRadius(10),
        Padding = new Thickness(8, 2, 8, 2),
        Background = (Brush)Application.Current.Resources["SubtleFillColorSecondaryBrush"],
        Child = new TextBlock { Text = text, Style = (Style)Application.Current.Resources["CaptionTextBlockStyle"] },
    };

    private static string Placeholder(JsonElement f) => f.GetProperty("placeholder").GetString() ?? "";

    private static string Lines(JsonElement value) => value.ValueKind == JsonValueKind.Array
        ? string.Join("\n", value.EnumerateArray().Select(x => x.ToString()))
        : value.ValueKind == JsonValueKind.String ? value.GetString() ?? "" : "";

    private void ShowMessage(string text, InfoBarSeverity severity)
    {
        MessageBar.Severity = severity;
        MessageBar.Message = text;
        MessageBar.Title = "";
        MessageBar.IsOpen = true;
    }

    private static Color ParseColor(string? hex)
    {
        if (string.IsNullOrEmpty(hex) || hex.Length != 7 || hex[0] != '#') return Colors.Gray;
        try
        {
            return Color.FromArgb(255, Convert.ToByte(hex[1..3], 16), Convert.ToByte(hex[3..5], 16), Convert.ToByte(hex[5..7], 16));
        }
        catch (FormatException)
        {
            return Colors.Gray;
        }
    }
}
