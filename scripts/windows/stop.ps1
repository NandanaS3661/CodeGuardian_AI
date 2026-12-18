<#
.SYNOPSIS  Stop everything (data volumes are kept).  -Down removes containers too (volumes still kept).
#>
param([switch]$Down)
. "$PSScriptRoot\common.ps1"
Assert-InsideProject
if ($Down) { Invoke-Compose down } else { Invoke-Compose stop }
Write-Ok "Stopped. Start again with start.ps1 -NoBuild"
