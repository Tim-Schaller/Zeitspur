# Bedient die native Windows-Oberfläche (ZeitspurUI.exe) über UI Automation - für Tests in der Entwicklungs-VM.
# Läuft in der angemeldeten Sitzung, z. B.:
#   prlctl exec "<VM>" --current-user powershell -File C:\dev\Zeitspur\tools\win_ui_steuern.ps1 liste
#   ... suchen "Serverumzug" | klicken NextEntry | treffer 1 | text DetailApp
param([Parameter(Mandatory)][string]$Aktion, [string]$Ziel, [string]$Wert)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
$A = [Windows.Automation.AutomationElement]
$proc = Get-Process ZeitspurUI | Select-Object -First 1
$win = $A::RootElement.FindFirst('Children', (New-Object Windows.Automation.PropertyCondition($A::ProcessIdProperty, $proc.Id)))
if (-not $win) { throw 'Fenster von ZeitspurUI nicht gefunden' }

function Vorn {   # Tasten gehen ans vorderste Fenster - also ZeitspurUI nach vorn holen
    $null = (New-Object -ComObject WScript.Shell).AppActivate($proc.Id)
    Start-Sleep -Milliseconds 300
}

function Element([string]$id) {
    $e = $win.FindFirst('Descendants', (New-Object Windows.Automation.PropertyCondition($A::AutomationIdProperty, $id)))
    if (-not $e) { throw "Element $id nicht gefunden" }
    return $e
}

switch ($Aktion) {
    'liste' {   # alle Elemente mit AutomationId
        $win.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition) |
            Where-Object { $_.Current.AutomationId } |
            ForEach-Object { '{0,-24} {1,-16} {2}' -f $_.Current.AutomationId, $_.Current.ControlType.ProgrammaticName.Split('.')[-1], $_.Current.Name }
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
