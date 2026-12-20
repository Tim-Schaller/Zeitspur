using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Dispatching;

namespace Zeitspur.UI;

/// <summary>
/// Verbindung zu Zeitspur (zeitspur/winnative.py): eine JSON-Nachricht je Zeile über stdin/stdout.
/// Aufträge tragen eine id, die Antwort kommt mit derselben id zurück. Ohne id sind es Ereignisse von Zeitspur
/// (show, hide, state_changed, quit). Endet stdin, ist Zeitspur weg - dann beendet sich auch die Oberfläche.
/// </summary>
public sealed class Backend
{
    private readonly ConcurrentDictionary<long, TaskCompletionSource<JsonElement>> _pending = new();
    private readonly Stream _out;
    private readonly SemaphoreSlim _writeLock = new(1, 1);
    private readonly DispatcherQueue _ui;
    private long _nextId;

    public event Action<string>? EventReceived;

    public Backend(DispatcherQueue ui)
    {
        _ui = ui;
        _out = Console.OpenStandardOutput();
        var reader = new Thread(ReadLoop) { IsBackground = true, Name = "Zeitspur lesen" };
        reader.Start();
    }

    public async Task<JsonElement> Call(string method, params object?[] args)
    {
        var id = Interlocked.Increment(ref _nextId);
        var tcs = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pending[id] = tcs;
        var message = new JsonObject
        {
            ["id"] = id,
            ["method"] = method,
            ["args"] = JsonSerializer.SerializeToNode(args),
        };
        await Send(message);
        return await tcs.Task;
    }

    public Task Notify(string uiEvent) => Call("ui_event", uiEvent);

    private async Task Send(JsonObject message)
    {
        var bytes = Encoding.UTF8.GetBytes(message.ToJsonString() + "\n");
        await _writeLock.WaitAsync();
        try
        {
            await _out.WriteAsync(bytes);
            await _out.FlushAsync();
        }
        finally
        {
            _writeLock.Release();
        }
    }

    private void ReadLoop()
    {
        using var input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        string? line;
        while ((line = input.ReadLine()) != null)
        {
            JsonElement root;
            try
            {
                root = JsonDocument.Parse(line).RootElement.Clone();
            }
            catch (JsonException)
            {
                continue;
            }
            if (root.TryGetProperty("id", out var idEl) && idEl.ValueKind == JsonValueKind.Number
                && _pending.TryRemove(idEl.GetInt64(), out var tcs))
            {
                if (root.TryGetProperty("error", out var err))
                    tcs.SetException(new BackendException(err.GetString() ?? "Fehler"));
                else
                    tcs.SetResult(root.TryGetProperty("result", out var res) ? res : default);
            }
            else if (root.TryGetProperty("event", out var ev) && ev.GetString() is { } name)
            {
                _ui.TryEnqueue(() => EventReceived?.Invoke(name));
            }
        }
        _ui.TryEnqueue(() => EventReceived?.Invoke("quit"));
    }
}

public sealed class BackendException(string message) : Exception(message);
