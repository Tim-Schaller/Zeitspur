using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.Web.WebView2.Core;

namespace Zeitspur.UI;

/// <summary>
/// Karte der Orte eines Tages: Map/map.html mit der mitgelieferten Leaflet-Bibliothek in WebView2. Nur zu sehen,
/// wenn die Karte in den Einstellungen eingeschaltet ist - erst dann lädt sie Kacheln aus dem Netz, und nur von
/// der eingestellten Kachel-Adresse. Die Seite darf nirgendwohin navigieren und keine Fenster öffnen.
/// </summary>
public sealed class MapWindow : Window
{
    private const string Host = "karte.zeitspur.invalid";
    private readonly WebView2 _web = new();
    private readonly string _dataDir;
    private readonly string _userAgent;
    private JsonObject? _pending;
    private bool _ready;

    public MapWindow(string dataDir, string version)
    {
        _dataDir = dataDir;
        _userAgent = "Zeitspur/" + version;   // OpenStreetMap verlangt eine eigene Kennung, sonst 403
        Title = "Zeitspur – Karte";
        SystemBackdrop = new Microsoft.UI.Xaml.Media.MicaBackdrop();
        Content = _web;
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1100, 800));
        AppWindow.Closing += (_, e) =>
        {
            e.Cancel = true;
            AppWindow.Hide();
        };
        _ = InitAsync();
    }

    private async Task InitAsync()
    {
        // Eigener Datenordner für WebView2 im Zeitspur-Datenordner (die Deinstallation räumt ihn mit weg)
        var env = await CoreWebView2Environment.CreateWithOptionsAsync(null, Path.Combine(_dataDir, "webview-karte"),
                                                                     new CoreWebView2EnvironmentOptions());
        await _web.EnsureCoreWebView2Async(env);
        var core = _web.CoreWebView2;
        core.Settings.AreDevToolsEnabled = false;
        core.Settings.AreDefaultContextMenusEnabled = false;
        core.Settings.AreDefaultScriptDialogsEnabled = false;
        core.Settings.IsStatusBarEnabled = false;
        core.Settings.IsPasswordAutosaveEnabled = false;
        core.Settings.IsGeneralAutofillEnabled = false;
        core.Settings.UserAgent = _userAgent;
        core.SetVirtualHostNameToFolderMapping(Host, Path.Combine(AppContext.BaseDirectory, "Map"),
                                               CoreWebView2HostResourceAccessKind.DenyCors);
        core.NavigationStarting += (_, e) =>
        {
            if (!e.Uri.StartsWith($"https://{Host}/", StringComparison.Ordinal)) e.Cancel = true;
        };
        core.NewWindowRequested += (_, e) => e.Handled = true;
        core.WebMessageReceived += (_, e) =>
        {
            _ready = true;
            if (_pending is not null) core.PostWebMessageAsJson(_pending.ToJsonString());
        };
        core.Navigate($"https://{Host}/map.html");
    }

    /// <summary>Den Tag zeigen. state: get_state (Kachel-Adresse, Startpunkt), day: get_day.</summary>
    public void ShowDay(JsonElement state, JsonElement day, int? selected)
    {
        var home = state.GetProperty("map_home");
        _pending = new JsonObject
        {
            ["tiles"] = state.GetProperty("map_tile_url").GetString(),
            ["home"] = JsonNode.Parse(home.GetRawText()),
            ["strip"] = day.TryGetProperty("location_strip", out var strip) ? JsonNode.Parse(strip.GetRawText()) : new JsonArray(),
            ["selected"] = selected,
        };
        if (_ready) _web.CoreWebView2.PostWebMessageAsJson(_pending.ToJsonString());
        Title = "Zeitspur – Karte, " + DateOnly.ParseExact(day.GetProperty("date").GetString()!, "yyyy-MM-dd")
            .ToString("dddd, d. MMMM yyyy", System.Globalization.CultureInfo.GetCultureInfo("de-DE"));
        AppWindow.Show();
        Activate();
    }
}
