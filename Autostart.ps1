[CmdletBinding()]
param(
    [ValidateSet("Enable", "Disable", "Status", "Preview")]
    [string]$Action = "Status",
    [string]$Exe = (Join-Path $PSScriptRoot "dist\IM-CoolMind.exe"),
    [string]$Pythonw = ""
)
$ErrorActionPreference = "Stop"
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
$user = $identity.Name
$taskName = "IM-CoolMind-" + $identity.User.Value
$description = "IM-CoolMind 1 | Interactive logon | " + $identity.User.Value
if ($Action -eq "Preview" -or $Action -eq "Enable") {
    if ($Pythonw) {
        $target = Get-Item -LiteralPath $Pythonw
        if ($target.Name -ne "pythonw.exe") { throw "Expected pythonw.exe." }
        $entry = Get-Item -LiteralPath (Join-Path $PSScriptRoot "main.py")
        $run = New-ScheduledTaskAction -Execute $target.FullName -Argument ('"' + $entry.FullName + '"') -WorkingDirectory $PSScriptRoot
    } else {
        $target = Get-Item -LiteralPath $Exe
        if ($target.Name -ne "IM-CoolMind.exe") { throw "Expected IM-CoolMind.exe." }
        $run = New-ScheduledTaskAction -Execute $target.FullName -WorkingDirectory $target.DirectoryName
    }
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
    $spec = New-ScheduledTask -Action $run -Trigger $trigger -Principal $principal -Settings $settings -Description $description
    if ($Action -eq "Preview") {
        $spec | Select-Object Description, Actions, Triggers, Principal, Settings
        return
    }
}
$existing = Get-ScheduledTask -TaskPath "\" -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing -and $existing.Description -ne $description) {
    throw "Another task uses this name. No changes were made."
}
if ($Action -eq "Enable") {
    if ($existing) {
        Set-ScheduledTask -TaskName $taskName -TaskPath "\" -Action $run -Trigger $trigger -Settings $settings -Principal $principal | Out-Null
    } else {
        Register-ScheduledTask -TaskName $taskName -TaskPath "\" -InputObject $spec | Out-Null
    }
} elseif ($Action -eq "Disable" -and $existing) {
    Unregister-ScheduledTask -TaskPath "\" -TaskName $taskName -Confirm:$false
}
$task = Get-ScheduledTask -TaskPath "\" -TaskName $taskName -ErrorAction SilentlyContinue
if ($Action -eq "Enable" -and (-not $task -or $task.Principal.RunLevel -ne "Limited" -or $task.Actions.Execute -ne $target.FullName)) {
    throw "Could not verify the task registration."
}
if ($Action -eq "Disable" -and $task) { throw "The task is still registered." }
if ($task) {
    $task | Select-Object TaskName, State, @{Name="RunLevel";Expression={$_.Principal.RunLevel}}, @{Name="Path";Expression={$_.Actions.Execute}}
} else {
    Write-Output "No IM-CoolMind sign-in task is registered."
}
