# Adds one account to "Performance Log Users", so PresentMon can read frame times without administrator rights.
# To undo it, in PowerShell as administrator:
#   Remove-LocalGroupMember -SID S-1-5-32-559 -Member "$env:USERDOMAIN\$env:USERNAME"
param([Parameter(Mandatory = $true)][string]$Member)
try {
    # The number is the same on every PC; the group's name depends on the Windows language.
    Add-LocalGroupMember -SID 'S-1-5-32-559' -Member $Member -ErrorAction Stop
    Write-Host "Done. Restart your PC and JARVIS can show FPS."
} catch {
    if ($_.FullyQualifiedErrorId -like 'MemberExists*') {
        Write-Host "Your account already has this permission. If FPS is still missing, restart your PC."
    } else {
        Write-Host "It did not work: $($_.Exception.Message)"
        Write-Host "Take a screenshot of this window and send it for help."
    }
}
Read-Host "Press Enter to close"
