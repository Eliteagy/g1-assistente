# Allow the G1 phone door (TCP 47821) only from Tailscale addresses (100.64.0.0/10).
New-NetFirewallRule -DisplayName "G1 iPhone (Tailscale only)" -Direction Inbound -Protocol TCP `
  -LocalPort 47821 -RemoteAddress 100.64.0.0/10 -Action Allow -Profile Any | Out-Null
Write-Host "Regra criada. Ja podes fechar esta janela." -ForegroundColor Green
Start-Sleep 5
