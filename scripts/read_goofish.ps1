param([switch]$Batch)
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
