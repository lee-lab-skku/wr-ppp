#Requires -Version 5.1
param(
    [Parameter(Mandatory=$true)][string]$SourceRoot,
    [Parameter(Mandatory=$true)][string]$ResourceRoot
)
$ErrorActionPreference = 'Stop'
foreach ($relative in @('LICENSE.txt', 'NOTICE.txt', 'report_editor/assets/editor.html')) {
    $expected = Get-FileHash -LiteralPath (Join-Path $SourceRoot $relative) -Algorithm SHA256
    $actual = Get-FileHash -LiteralPath (Join-Path $ResourceRoot $relative) -Algorithm SHA256
    if ($actual.Hash -ne $expected.Hash) {
        throw "Packaged resource differs from the selected source: $relative"
    }
}
foreach ($relative in @('skills/admin-wr', 'scripts/notify-held', 'scripts/notify-issues')) {
    if (Test-Path -LiteralPath (Join-Path $ResourceRoot $relative)) {
        throw "Unexpected administrator resource: $relative"
    }
}
Write-Host 'Editor template and project notices match the selected source: OK'
