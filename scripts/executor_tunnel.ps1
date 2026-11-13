param([int]$Port=8790)
$ErrorActionPreference='Stop'
& 'C:\Cloudflared\cloudflared.exe' tunnel --url "http://127.0.0.1:$Port" --http-host-header "127.0.0.1:$Port"
