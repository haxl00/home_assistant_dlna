<#
  dlna-protocolinfo.ps1
  Trova i server DLNA in rete (SSDP) e, per ognuno, cerca i file il cui titolo
  contiene il testo indicato, mostrando il "protocolInfo" che il server dichiara.

  Uso (da PowerShell, nella cartella dello script):
    powershell -ExecutionPolicy Bypass -File .\dlna-protocolinfo.ps1 -Cerca "Film1"

  Se la ricerca SSDP non trova niente (spesso il firewall di Windows blocca le
  risposte), lo script prova le porte DLNA più comuni sugli host indicati:
    ... -Hosts 192.0.2.10,192.0.2.20
  Oppure si può dare direttamente l'indirizzo della descrizione del server:
    ... -Location http://192.0.2.20:8200/rootDesc.xml
#>
param(
    [string]$Cerca = "Film1",
    [string[]]$Hosts = @("192.0.2.10", "192.0.2.20"),
    [string[]]$Location = @()
)
$ProgressPreference = 'SilentlyContinue'   # niente barra blu: Invoke-WebRequest diventa molto più veloce

function Find-ByPortScan([string[]]$hosts) {
    $ports = @(8200, 9000, 9050, 8895, 5001, 8080, 50001, 50002, 49152, 49153, 49154, 49155, 49156, 49157, 49158, 49159, 49160, 2869, 1400, 80)
    $paths = @("/rootDesc.xml", "/description.xml", "/DeviceDescription.xml", "/TMSDeviceDescription.xml",
               "/web/ushare.xml", "/upnp/desc.xml", "/dms/description.xml", "/MediaServerDevDesc.xml",
               "/upnp/BasicDevice.xml", "/devicedesc.xml")
    $found = @()
    foreach ($h in $hosts) {
        foreach ($port in $ports) {
            $tcp = New-Object System.Net.Sockets.TcpClient
            $ok = $false
            try { $ok = $tcp.ConnectAsync($h, $port).Wait(400) } catch { }
            $tcp.Close()
            if (-not $ok) { continue }
            Write-Host "  porta aperta: ${h}:$port"
            foreach ($path in $paths) {
                $url = "http://${h}:$port$path"
                try {
                    $c = (Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 3).Content
                    if ($c -match "ContentDirectory") { Write-Host "  descrizione trovata: $url"; $found += $url; break }
                } catch { }
            }
        }
    }
    return $found
}

function Find-MediaServers {
    $udp = New-Object System.Net.Sockets.UdpClient(0)
    $udp.Client.ReceiveTimeout = 3000
    $msg = "M-SEARCH * HTTP/1.1`r`nHOST: 239.255.255.250:1900`r`nMAN: `"ssdp:discover`"`r`nMX: 2`r`nST: urn:schemas-upnp-org:device:MediaServer:1`r`n`r`n"
    $bytes = [Text.Encoding]::ASCII.GetBytes($msg)
    $ep = New-Object System.Net.IPEndPoint([Net.IPAddress]::Parse("239.255.255.250"), 1900)
    [void]$udp.Send($bytes, $bytes.Length, $ep)
    [void]$udp.Send($bytes, $bytes.Length, $ep)
    $locs = @{}
    $remote = New-Object System.Net.IPEndPoint([Net.IPAddress]::Any, 0)
    try {
        while ($true) {
            $r = $udp.Receive([ref]$remote)
            $txt = [Text.Encoding]::ASCII.GetString($r)
            if ($txt -match "(?im)^LOCATION:\s*(\S+)") { $locs[$Matches[1]] = $true }
        }
    } catch { }
    $udp.Close()
    return $locs.Keys
}

function Get-ContentDirectory([string]$location) {
    $desc = [xml](Invoke-WebRequest -UseBasicParsing -Uri $location -TimeoutSec 5).Content
    $ns = New-Object Xml.XmlNamespaceManager($desc.NameTable)
    $ns.AddNamespace("u", "urn:schemas-upnp-org:device-1-0")
    $name = $desc.SelectSingleNode("//u:device/u:friendlyName", $ns).InnerText
    $svc = $null
    foreach ($s in $desc.SelectNodes("//u:service", $ns)) {
        $type = $s.SelectSingleNode("u:serviceType", $ns).InnerText
        if ($type -like "*ContentDirectory*") { $svc = $s; break }
    }
    if (-not $svc) { throw "ContentDirectory non trovato" }
    $base = $desc.SelectSingleNode("//u:URLBase", $ns)
    $baseUri = if ($base -and $base.InnerText) { [Uri]$base.InnerText } else { [Uri]$location }
    $ctl = New-Object Uri($baseUri, $svc.SelectSingleNode("u:controlURL", $ns).InnerText)
    return @{ Name = $name; Control = $ctl.AbsoluteUri; ServiceType = $svc.SelectSingleNode("u:serviceType", $ns).InnerText }
}

function Invoke-Browse($cd, [string]$objectId) {
    $id = [Security.SecurityElement]::Escape($objectId)
    $body = @"
<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body><u:Browse xmlns:u="$($cd.ServiceType)">
<ObjectID>$id</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>
<StartingIndex>0</StartingIndex><RequestedCount>0</RequestedCount><SortCriteria></SortCriteria>
</u:Browse></s:Body></s:Envelope>
"@
    $headers = @{ SOAPACTION = "`"$($cd.ServiceType)#Browse`"" }
    $resp = Invoke-WebRequest -UseBasicParsing -Uri $cd.Control -Method Post -Body $body `
        -ContentType 'text/xml; charset="utf-8"' -Headers $headers -TimeoutSec 15
    $x = [xml]$resp.Content
    return [xml]($x.GetElementsByTagName("Result")[0].InnerText)
}

function Invoke-Search($cd, [string]$text) {
    $crit = [Security.SecurityElement]::Escape("dc:title contains `"$text`"")
    $body = @"
<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body><u:Search xmlns:u="$($cd.ServiceType)">
<ContainerID>0</ContainerID><SearchCriteria>$crit</SearchCriteria><Filter>*</Filter>
<StartingIndex>0</StartingIndex><RequestedCount>20</RequestedCount><SortCriteria></SortCriteria>
</u:Search></s:Body></s:Envelope>
"@
    $headers = @{ SOAPACTION = "`"$($cd.ServiceType)#Search`"" }
    $resp = Invoke-WebRequest -UseBasicParsing -Uri $cd.Control -Method Post -Body $body `
        -ContentType 'text/xml; charset="utf-8"' -Headers $headers -TimeoutSec 20
    $x = [xml]$resp.Content
    return [xml]($x.GetElementsByTagName("Result")[0].InnerText)
}

function Show-Items($didl) {
    foreach ($it in $didl.GetElementsByTagName("item")) {
        $title = $it.GetElementsByTagName("dc:title")[0].InnerText
        if ($title -like "*$Cerca*") {
            Write-Host "  Titolo: $title" -ForegroundColor Green
            foreach ($res in $it.GetElementsByTagName("res")) {
                Write-Host "    protocolInfo: $($res.GetAttribute('protocolInfo'))"
                Write-Host "    url:          $($res.InnerText)"
            }
            $script:trovati++
            if ($script:trovati -ge 1) { return }
        }
    }
}

function Find-Item($cd, [string]$objectId, [int]$depth) {
    if ($depth -gt 5 -or $script:trovati -gt 0) { return }
    $didl = Invoke-Browse $cd $objectId
    foreach ($it in $didl.GetElementsByTagName("item")) {
        $title = $it.GetElementsByTagName("dc:title")[0].InnerText
        if ($title -like "*$Cerca*") {
            Write-Host "  Titolo: $title" -ForegroundColor Green
            foreach ($res in $it.GetElementsByTagName("res")) {
                Write-Host "    protocolInfo: $($res.GetAttribute('protocolInfo'))"
                Write-Host "    url:          $($res.InnerText)"
            }
            $script:trovati++
        }
    }
    foreach ($c in $didl.GetElementsByTagName("container")) {
        if ($script:trovati -gt 0) { return }
        $ct = $c.GetElementsByTagName("dc:title")[0].InnerText
        Write-Host ("  " + ("  " * $depth) + "> $ct") -ForegroundColor DarkGray
        Find-Item $cd $c.GetAttribute("id") ($depth + 1)
    }
}

if ($Location.Count -gt 0) {
    $locs = $Location
} else {
    Write-Host "Cerco i server DLNA in rete (SSDP)..."
    $locs = @(Find-MediaServers)
    if ($locs.Count -eq 0) {
        Write-Host "Nessuna risposta SSDP. Provo le porte DLNA comuni su: $($Hosts -join ', ')"
        $locs = @(Find-ByPortScan $Hosts)
    }
}
if ($locs.Count -eq 0) { Write-Host "Nessun server DLNA trovato."; exit }
foreach ($loc in $locs) {
    try {
        $cd = Get-ContentDirectory $loc
        Write-Host "`n=== $($cd.Name) ===  ($loc)" -ForegroundColor Cyan
        $script:trovati = 0
        try {
            Write-Host "  Provo la ricerca (Search)..."
            Show-Items (Invoke-Search $cd $Cerca)
        } catch { Write-Host "  Ricerca non supportata o fallita: navigo le cartelle" -ForegroundColor DarkGray }
        if ($script:trovati -eq 0) { Find-Item $cd "0" 0 }
        if ($script:trovati -eq 0) { Write-Host "  Nessun file con '$Cerca' nel titolo" }
    } catch {
        Write-Host "  Errore con $loc : $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
