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
