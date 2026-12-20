# Bedient die native Windows-Oberfläche (ZeitspurUI.exe) über UI Automation - für Tests in der Entwicklungs-VM.
# Läuft in der angemeldeten Sitzung, z. B.:
#   prlctl exec "<VM>" --current-user powershell -File C:\dev\Zeitspur\tools\win_ui_steuern.ps1 liste
#   ... suchen "Serverumzug" | klicken NextEntry | treffer 1 | text DetailApp
param([Parameter(Mandatory)][string]$Aktion, [string]$Ziel, [string]$Wert)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
$A = [Windows.Automation.AutomationElement]
$proc = Get-Process ZeitspurUI | Select-Object -First 1
# Alle Fenster der Oberfläche (Hauptfenster, Einstellungen)
$wins = $A::RootElement.FindAll('Children', (New-Object Windows.Automation.PropertyCondition($A::ProcessIdProperty, $proc.Id)))
if ($wins.Count -eq 0) { throw 'Fenster von ZeitspurUI nicht gefunden' }

function Vorn {   # Tasten gehen ans vorderste Fenster - also ZeitspurUI nach vorn holen
    $null = (New-Object -ComObject WScript.Shell).AppActivate($proc.Id)
    Start-Sleep -Milliseconds 300
}

function Element([string]$id, $property = $A::AutomationIdProperty) {
    foreach ($win in $wins) {
        $e = $win.FindFirst('Descendants', (New-Object Windows.Automation.PropertyCondition($property, $id)))
        if ($e) { return $e }
    }
    throw "Element $id nicht gefunden"
}

switch ($Aktion) {
    'liste' {   # alle Elemente mit AutomationId, je Fenster
        foreach ($win in $wins) { "== $($win.Current.Name)"; $win.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) |
            Where-Object { $_.Current.AutomationId } |
            ForEach-Object { '{0,-28} {1,-16} {2}' -f $_.Current.AutomationId, $_.Current.ControlType.ProgrammaticName.Split('.')[-1], $_.Current.Name } }
    }
    'setzen' {  # Wert eines Text- oder Zahlenfelds setzen
        $e = Element $Ziel
        $pattern = $null
        if (-not $e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
            # Zahlenfeld (NumberBox): der Wert steckt im inneren Eingabefeld
            $e = $e.FindFirst('Descendants', (New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, [Windows.Automation.ControlType]::Edit)))
            $pattern = $e.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
        }
        $pattern.SetValue($Wert)
        if ($Ziel -notlike '*regex*' -and $Ziel -ne 'f_known_places') {
            Vorn   # Zahlenfelder übernehmen den Wert erst mit Eingabe oder beim Verlassen
            $e.SetFocus()
            [System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
        }
    }
    'wert' { (Element $Ziel).GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value }
    'knopf' {   # Knopf nach seiner Beschriftung auslösen (etwa in Dialogen ohne AutomationId)
        $cond = New-Object Windows.Automation.AndCondition(
            (New-Object Windows.Automation.PropertyCondition($A::NameProperty, $Ziel)),
            (New-Object Windows.Automation.PropertyCondition($A::ControlTypeProperty, [Windows.Automation.ControlType]::Button)))
        $hits = foreach ($win in $wins) { $win.FindAll('Descendants', $cond) }
        @($hits)[-1].GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()   # der zuletzt gezeichnete (Dialog)
    }
    'aufklappen' { (Element $Ziel).GetCurrentPattern([Windows.Automation.ExpandCollapsePattern]::Pattern).Expand() }
    'umschalten' { (Element $Ziel).GetCurrentPattern([Windows.Automation.TogglePattern]::Pattern).Toggle() }
    'schalter' { (Element $Ziel).GetCurrentPattern([Windows.Automation.TogglePattern]::Pattern).Current.ToggleState }
    'seite' {   # Seite der Einstellungen nach Namen wählen
        (Element $Ziel $A::NameProperty).GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
    }
    'klicken' { (Element $Ziel).GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke() }
    'text' { (Element $Ziel).Current.Name }
    'suchen' {  # Suchbegriff eintippen und abschicken
        Vorn
        (Element 'TextBox').SetFocus()
        Start-Sleep -Milliseconds 300
        [System.Windows.Forms.SendKeys]::SendWait($Wert + '{ENTER}')
    }
    'treffer' { # n-ten Suchtreffer (ab 1, ohne Tagesüberschriften) öffnen
        $items = (Element 'SearchResults').FindAll('Children', (New-Object Windows.Automation.PropertyCondition($A::IsEnabledProperty, $true)))
        $items[[int]$Ziel - 1].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern).Select()
    }
    'taste' {   # Taste an das Fenster, z. B. {RIGHT}
        Vorn
        (Element 'TimelineScroll').SetFocus()
        Start-Sleep -Milliseconds 200
        [System.Windows.Forms.SendKeys]::SendWait($Ziel)
    }
    default { throw "Unbekannte Aktion: $Aktion" }
}
