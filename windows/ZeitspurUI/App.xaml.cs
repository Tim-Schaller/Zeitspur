using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Zeitspur.UI;

public partial class App : Application
{
    private MainWindow? _window;
    private Backend? _backend;

    public App() => InitializeComponent();

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        _backend = new Backend(DispatcherQueue.GetForCurrentThread());
        _window = new MainWindow(_backend);
        _backend.EventReceived += OnEvent;
        // Das Fenster erscheint erst auf "show" von Zeitspur - so startet die Oberfläche auch unsichtbar.
    }

    private void OnEvent(string name)
    {
        switch (name)
        {
            case "show":
                _window?.ShowAndActivate();
                break;
            case "hide":
                _window?.HideWindow();
                break;
            case "state_changed":
                _window?.RefreshState();
                break;
            case "quit":
                Exit();
                break;
        }
    }
}
