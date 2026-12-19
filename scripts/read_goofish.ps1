param([switch]$Batch,[switch]$Send,[switch]$History)
# Only inspect top-level Edge documents. Never return URLs or browser chrome.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$document = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Document)
$scope = [System.Windows.Automation.TreeScope]::Descendants
function Get-DocumentAddress($element) {
    $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
}
$matchesFound = @(foreach ($window in [System.Windows.Automation.AutomationElement]::RootElement.FindAll(
    [System.Windows.Automation.TreeScope]::Children,
    [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ClassNameProperty, 'Chrome_WidgetWin_1'))) {
    try {
        if ((Get-Process -Id $window.Current.ProcessId).ProcessName -ne 'msedge') { continue }
        $page = $window.FindFirst($scope, $document)
        if (!$page -or $page.Current.IsOffscreen) { continue }
        $address = Get-DocumentAddress $page
        if ($address -match '^https://(www\.)?goofish\.com/') {
            @{ Page = $page; Address = $address }
        }
    } catch { continue }
})
if ($Send) {
    $payload = [Console]::In.ReadToEnd() | ConvertFrom-Json
    $ims = @($matchesFound | Where-Object { ([uri]$_.Address).AbsolutePath.TrimEnd('/') -eq '/im' })
    if ($ims.Count -ne 1) { exit 4 }
    $entry = $ims[0]
    function Get-Chat {
        if ((Get-DocumentAddress $entry.Page) -cne $entry.Address) { exit 4 }
        $all = $entry.Page.FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)
        $active = @($all | Where-Object { $_.Current.ClassName -match 'conversation-item-active--' })
        $main = @($all | Where-Object { $_.Current.ClassName -match 'chat-main--' })
        if ($active.Count -ne 1 -or $main.Count -ne 1) { exit 4 }
        $names = @($active[0].FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition) |
            Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' })
        if (!$names.Count -or $names[0].Current.Name -cne $payload.buyer) { exit 4 }
        $parts = $main[0].FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)
        $labels = @($parts | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' } | ForEach-Object {$_.Current.Name})
        if ($payload.reference -and $labels -cnotcontains $payload.reference) { exit 4 }
        if ($payload.trigger) {
            $items = @($parts | Where-Object { $_.Current.ClassName -match '(^| )ant-list-item( |$)' })
            if (!$items.Count) { exit 6 }
            $last = $items[-1].FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)
            $avatar = $false
            $incoming = $false
            foreach ($child in $last) {
                if ($child.Current.ClassName -match '^avatar--') { $avatar = $true }
                if ($child.Current.ClassName -match 'message-content--') { $incoming = $avatar }
            }
            $body = @($last | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' })
            if (!$incoming -or $body.Count -ne 1 -or $body[0].Current.Name -cne $payload.trigger) { exit 6 }
        }
        $inputs = @($parts | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Edit' -and !$_.Current.IsOffscreen })
        if ($inputs.Count -ne 1) { exit 4 }
        $buttons = @($parts | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Button' -and $_.Current.Name -ceq ([string][char]0x53d1+[char]0x9001) -and !$_.Current.IsOffscreen })
        if ($buttons.Count -ne 1) { exit 4 }
        return @{ edit=$inputs[0].GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern);button=$buttons[0];labels=$labels }
    }
    $chat = Get-Chat
    if ($chat.edit.Current.Value -or $chat.edit.Current.IsReadOnly -or $chat.labels -ccontains $payload.text) { exit 4 }
    $chat.edit.SetValue($payload.text)
    Start-Sleep -Milliseconds 350
    $payload.trigger = ""
    $verified = Get-Chat
    if ($verified.edit.Current.Value -cne $payload.text -or !$verified.button.Current.IsEnabled) { exit 4 }
    $verified.button.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Start-Sleep -Milliseconds 1200
    try {
        $parts = $entry.Page.FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)
        $echo = @($parts | Where-Object { $_.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' -and $_.Current.Name -ceq $payload.text })
        if ($echo.Count -and !$verified.edit.Current.Value) { exit 0 }
    } catch {}
    exit 5
}
if ($History) {
    $ims = @($matchesFound | Where-Object { ([uri]$_.Address).AbsolutePath.TrimEnd('/') -eq '/im' })
    if ($ims.Count -ne 1) { exit 2 }
    $entry = $ims[0]
    $peer = $null
    $atTop = $false
    for ($step=0; $step -lt 30; $step++) {
        $all = $entry.Page.FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)
        $active = @($all | Where-Object { $_.Current.ClassName -match 'conversation-item-active--' })
        $main = @($all | Where-Object { $_.Current.ClassName -match 'chat-main--' })
        if ($active.Count -ne 1 -or $main.Count -ne 1 -or (Get-DocumentAddress $entry.Page) -cne $entry.Address) { exit 2 }
        $key = ($active[0].GetRuntimeId() -join '.')
        if ($peer -and $peer -ne $key) { exit 2 }
        $peer = $key
        $scrolls = @(foreach ($part in $main[0].FindAll($scope,[System.Windows.Automation.Condition]::TrueCondition)) {
            $pattern = $null
            if ($part.TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern,[ref]$pattern) -and $pattern.Current.VerticallyScrollable) { $pattern }
        })
        if ($scrolls.Count -ne 1) { break }
        if ($scrolls[0].Current.VerticalScrollPercent -eq 0) {
            if ($atTop) { break }
            $atTop = $true
        } else {
            $atTop = $false
            $scrolls[0].SetScrollPercent(-1,0)
        }
        Start-Sleep -Milliseconds 650
    }
    $matchesFound = @($entry)
    $Batch = $true
}
if ($Batch) {
    $pages = @(foreach ($entry in $matchesFound) {
        $uri = [uri]$entry.Address
        $path = $uri.AbsolutePath.TrimEnd('/')
        if ($path -notin '/personal','/published','/im') { continue }
        if ($path -eq '/personal' -and $uri.Query -match 'userId=') { continue }
        $nodes = $entry.Page.FindAll($scope, [System.Windows.Automation.Condition]::TrueCondition)
        if ($nodes.Count -gt 5000) { continue }
        $rows = @(foreach ($node in $nodes) {
            $type = $node.Current.ControlType.ProgrammaticName.Substring(12)
            if ($type -notin 'Text','Button','Hyperlink','ListItem','Image','Group') { continue }
            $class = $node.Current.ClassName
            $name = $node.Current.Name
            $link = ''
            $key = ''
            if ($type -eq 'Hyperlink') {
                try {
                    $target = [uri](Get-DocumentAddress $node)
                    if ($target.Host -in 'www.goofish.com','goofish.com') {
                        $link = $target.AbsolutePath
                        if ($target.Query -match '(?:\?|&)(?:orderId|id|itemId)=([0-9]+)') { $key = $Matches[1] }
                    }
                } catch {}
            }
            if ($name.Length -le 2000) { @{t=$type;v=$name;l=$link;k=$key;c=$class} }
        })
        if ((Get-DocumentAddress $entry.Page) -ceq $entry.Address) {
            @{path=$path;rows=$rows}
        }
    })
    ConvertTo-Json -InputObject $pages -Depth 6 -Compress
    exit 0
}
if ($matchesFound.Count -ne 1) { exit 2 }
$selected = $matchesFound[0]
$text = [System.Windows.Automation.PropertyCondition]::new(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Text)
$nodes = $selected.Page.FindAll($scope, $text)
if ($nodes.Count -gt 4000) { exit 3 }
$lines = @(foreach ($node in $nodes) {
    if (!$node.Current.IsOffscreen) { $node.Current.Name }
})
if ((Get-DocumentAddress $selected.Page) -cne $selected.Address) { exit 3 }
ConvertTo-Json -InputObject $lines -Compress
