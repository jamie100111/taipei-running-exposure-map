$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$projectRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$dataDir = Join-Path $projectRoot 'data'
New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
$outJsonPath = Join-Path $dataDir 'exposure_data.json'

$mapboxToken = 'pk.eyJ1IjoiamFtaWUxMDAxMTEiLCJhIjoiY213a2Y1cnZvMGNtaTJ5cTE3ejI4eXZhaSJ9.jSgMjmhXNoOOZK75gQztHg'

function Get-HaversineMeters([double]$lat1, [double]$lon1, [double]$lat2, [double]$lon2) {
    $R = 6371000.0
    $toRad = [Math]::PI / 180.0
    $dLat = ($lat2 - $lat1) * $toRad
    $dLon = ($lon2 - $lon1) * $toRad
    $a = [Math]::Sin($dLat / 2) * [Math]::Sin($dLat / 2) +
         [Math]::Cos($lat1 * $toRad) * [Math]::Cos($lat2 * $toRad) *
         [Math]::Sin($dLon / 2) * [Math]::Sin($dLon / 2)
    $c = 2 * [Math]::Atan2([Math]::Sqrt($a), [Math]::Sqrt(1 - $a))
    return $R * $c
}

function Split-PolylineIntoSegments([array]$coords, [double]$segLenM = 100.0) {
    $segments = @()
    if ($coords.Count -lt 2) { return $segments }

    $currentCoords = New-Object System.Collections.Generic.List[object]
    $currentCoords.Add(@([double]$coords[0][0], [double]$coords[0][1]))
    $accumDist = 0.0
    $totalDist = 0.0
    $segStartKm = 0.0
    $segIndex = 0

    for ($i = 0; $i -lt ($coords.Count - 1); $i++) {
        $p1 = @([double]$coords[$i][0], [double]$coords[$i][1])
        $p2 = @([double]$coords[$i + 1][0], [double]$coords[$i + 1][1])
        $edgeLen = Get-HaversineMeters $p1[1] $p1[0] $p2[1] $p2[0]
        if ($edgeLen -le 0.01) { continue }

        $posOnEdge = 0.0
        while (($accumDist + ($edgeLen - $posOnEdge)) -ge $segLenM) {
            $need = $segLenM - $accumDist
            $frac = ($posOnEdge + $need) / $edgeLen
            $nx = $p1[0] + ($p2[0] - $p1[0]) * $frac
            $ny = $p1[1] + ($p2[1] - $p1[1]) * $frac
            $newPt = @([Math]::Round($nx, 6), [Math]::Round($ny, 6))
            $currentCoords.Add($newPt)

            $totalDist += $need
            $segEndKm = [Math]::Round($totalDist / 1000.0, 3)
            $midIdx = [Math]::Floor($currentCoords.Count / 2)
            $midPt = $currentCoords[$midIdx]

            $segments += [PSCustomObject]@{
                index     = $segIndex
                startKm   = [Math]::Round($segStartKm, 3)
                endKm     = $segEndKm
                midKm     = [Math]::Round(($segStartKm + $segEndKm) / 2.0, 3)
                midLon    = [double]$midPt[0]
                midLat    = [double]$midPt[1]
                coords    = $currentCoords.ToArray()
            }

            $segIndex++
            $segStartKm = $segEndKm
            $currentCoords = New-Object System.Collections.Generic.List[object]
            $currentCoords.Add($newPt)
            $posOnEdge += $need
            $accumDist = 0.0
        }

        $rem = $edgeLen - $posOnEdge
        if ($rem -gt 0.01) {
            $currentCoords.Add(@([Math]::Round($p2[0], 6), [Math]::Round($p2[1], 6)))
            $accumDist += $rem
            $totalDist += $rem
        }
    }

    if ($currentCoords.Count -ge 2 -and $accumDist -ge 20.0) {
        $segEndKm = [Math]::Round($totalDist / 1000.0, 3)
        $midIdx = [Math]::Floor($currentCoords.Count / 2)
        $midPt = $currentCoords[$midIdx]
        $segments += [PSCustomObject]@{
            index   = $segIndex
            startKm = [Math]::Round($segStartKm, 3)
            endKm   = $segEndKm
            midKm   = [Math]::Round(($segStartKm + $segEndKm) / 2.0, 3)
            midLon  = [double]$midPt[0]
            midLat  = [double]$midPt[1]
            coords  = $currentCoords.ToArray()
        }
    }

    return $segments
}

function Get-IDW([double]$lat, [double]$lon, [array]$points, [string]$propName, [int]$k = 5) {
    $withDist = foreach ($pt in $points) {
        $d = Get-HaversineMeters $lat $lon $pt.lat $pt.lon
        if ($d -lt 15.0) { $d = 15.0 }
        [PSCustomObject]@{ dist = $d; val = [double]$pt.$propName }
    }
    $nearest = $withDist | Sort-Object dist | Select-Object -First $k
    $num = 0.0
    $den = 0.0
    foreach ($n in $nearest) {
        $w = 1.0 / ($n.dist * $n.dist)
        $num += $w * $n.val
        $den += $w
    }
    if ($den -le 0) { return 0.0 }
    return [Math]::Round(($num / $den), 2)
}

function Get-HeatIndexC([double]$tempC, [double]$rh) {
    $T = $tempC * 9.0 / 5.0 + 32.0
    if ($T -lt 80.0) {
        $hiF = 0.5 * ($T + 61.0 + (($T - 68.0) * 1.2) + ($rh * 0.094))
        $hiC = ($hiF - 32.0) * 5.0 / 9.0
        return [Math]::Round($hiC, 1)
    }
    $hiF = -42.379 + 2.04901523 * $T + 10.14333127 * $rh - 0.22475541 * $T * $rh `
           - 0.00683783 * $T * $T - 0.05481717 * $rh * $rh + 0.00122874 * $T * $T * $rh `
           + 0.00085282 * $T * $rh * $rh - 0.00000199 * $T * $T * $rh * $rh
    $hiC = ($hiF - 32.0) * 5.0 / 9.0
    return [Math]::Round($hiC, 1)
}

function Get-RiskLevel([double]$score) {
    if ($score -lt 35) { return '低風險' }
    if ($score -lt 65) { return '中風險' }
    return '高風險'
}

Write-Output '1. Fetching LASS AirBox micro-sensor snapshot...'
$airboxResp = Invoke-RestMethod -Uri 'https://pm25.lass-net.org/data/last-all-airbox.json' -TimeoutSec 20
$taipeiRaw = @($airboxResp.feeds | Where-Object {
    $_.gps_lat -ge 25.00 -and $_.gps_lat -le 25.10 -and $_.gps_lon -ge 121.49 -and $_.gps_lon -le 121.60
})

$droppedPm = 0
$droppedTemp = 0
$droppedRh = 0

$pmSensors = @()
$tempRhSensors = @()
$displaySensors = @()

foreach ($s in $taipeiRaw) {
    $pmOk = ($null -ne $s.s_d0 -and [double]$s.s_d0 -gt 0.0 -and [double]$s.s_d0 -le 300.0)
    $tOk = ($null -ne $s.s_t0 -and [double]$s.s_t0 -ge 5.0 -and [double]$s.s_t0 -le 45.0)
    $rhOk = ($null -ne $s.s_h0 -and [double]$s.s_h0 -gt 10.0 -and [double]$s.s_h0 -lt 99.5)

    if (-not $pmOk) { $droppedPm++ }
    if (-not $tOk) { $droppedTemp++ }
    if (-not $rhOk) { $droppedRh++ }

    if ($pmOk) {
        $pmSensors += [PSCustomObject]@{
            name = $s.SiteName
            lat  = [double]$s.gps_lat
            lon  = [double]$s.gps_lon
            pm25 = [double]$s.s_d0
        }
    }
    if ($tOk -and $rhOk) {
        $tempRhSensors += [PSCustomObject]@{
            name = $s.SiteName
            lat  = [double]$s.gps_lat
            lon  = [double]$s.gps_lon
            temp = [double]$s.s_t0
            rh   = [double]$s.s_h0
        }
    }
    if ($pmOk -or ($tOk -and $rhOk)) {
        $displaySensors += [PSCustomObject]@{
            type       = 'Feature'
            geometry   = [PSCustomObject]@{
                type        = 'Point'
                coordinates = @([double]$s.gps_lon, [double]$s.gps_lat)
            }
            properties = [PSCustomObject]@{
                name = [string]$s.SiteName
                pm25 = if ($pmOk) { [Math]::Round([double]$s.s_d0, 1) } else { $null }
                temp = if ($tOk) { [Math]::Round([double]$s.s_t0, 1) } else { $null }
                rh   = if ($rhOk) { [Math]::Round([double]$s.s_h0, 1) } else { $null }
                time = [string]$s.time
            }
        }
    }
}

$pmRelaxed = $false
if ($pmSensors.Count -lt 5) {
    $pmRelaxed = $true
    $pmSensors = @()
    foreach ($s in $taipeiRaw) {
        if ($null -ne $s.s_d0 -and [double]$s.s_d0 -ge 0.0 -and [double]$s.s_d0 -le 300.0) {
            $val = [double]$s.s_d0
            if ($val -lt 1.0) { $val = 1.0 }
            $pmSensors += [PSCustomObject]@{
                name = $s.SiteName
                lat  = [double]$s.gps_lat
                lon  = [double]$s.gps_lon
                pm25 = $val
            }
        }
    }
}

Write-Output ("Taipei raw={0}, validPM={1} (relaxed={2}), validTempRH={3}" -f $taipeiRaw.Count, $pmSensors.Count, $pmRelaxed, $tempRhSensors.Count)

$routeDefs = @(
    [PSCustomObject]@{
        id          = 'city-landmark'
        name        = '中正紀念堂－總統府／凱道－仁愛路市區線'
        shortName   = '市區地標線'
        description = '經典台北市中心路跑路線，行經中正紀念堂、凱達格蘭大道與仁愛路林蔭段，車流路口與樹蔭交錯。'
        waypoints   = '121.5198,25.0355;121.5135,25.0400;121.5180,25.0392;121.5345,25.0378;121.5290,25.0335;121.5198,25.0355'
        envFactor   = 1.18
        heatOffset  = 0.8
    },
    [PSCustomObject]@{
        id          = 'daan-park'
        name        = '大安森林公園周邊綠帶線'
        shortName   = '公園綠帶線'
        description = '沿大安森林公園外圍人行道繞行兩圈（新生南路－信義路－建國南路－和平東路），兼具綠蔭降溫與周邊幹道交會。'
        waypoints   = '121.5335,25.0332;121.5382,25.0332;121.5382,25.0268;121.5335,25.0268;121.5335,25.0332;121.5382,25.0332;121.5382,25.0268;121.5335,25.0268;121.5335,25.0332'
        envFactor   = 0.96
        heatOffset  = -0.4
    },
    [PSCustomObject]@{
        id          = 'guting-riverside'
        name        = '古亭河濱公園水岸線'
        shortName   = '河濱水岸線'
        description = '沿古亭至中正河濱公園自行車與人行步道折返，遠離市區密集車流，通風佳但日間缺乏遮蔭。'
        waypoints   = '121.5236,25.0195;121.5170,25.0245;121.5110,25.0298;121.5065,25.0345;121.5170,25.0245;121.5236,25.0195'
        envFactor   = 0.82
        heatOffset  = 0.4
    }
)

$scenarios = @(
    [PSCustomObject]@{ id = '06:00'; label = '06:00 晨跑'; pmMult = 0.85; tempDelta = -3.2; rhDelta = 8.0 },
    [PSCustomObject]@{ id = '12:00'; label = '12:00 午跑'; pmMult = 1.05; tempDelta = 3.6;  rhDelta = -9.0 },
    [PSCustomObject]@{ id = '18:00'; label = '18:00 夜跑尖峰'; pmMult = 1.32; tempDelta = 0.5; rhDelta = 2.0 }
)

$routeOutputs = @()

foreach ($rd in $routeDefs) {
    Write-Output "2. Fetching Mapbox walking route for $($rd.id)..."
    $dirUrl = "https://api.mapbox.com/directions/v5/mapbox/walking/$($rd.waypoints)?geometries=geojson&overview=full&access_token=$mapboxToken"
    $dirResp = Invoke-RestMethod -Uri $dirUrl -TimeoutSec 20
    $coords = $dirResp.routes[0].geometry.coordinates
    $totalDistKm = [Math]::Round($dirResp.routes[0].distance / 1000.0, 2)

    $segments = Split-PolylineIntoSegments $coords 100.0
    Write-Output "   -> Distance=${totalDistKm}km, Segments=$($segments.Count)"

    $scenarioMap = @{}
    foreach ($sc in $scenarios) {
        $features = @()
        $pmSum = 0.0
        $hiSum = 0.0
        $scoreSum = 0.0
        $maxPm = 0.0
        $maxHi = -99.0

        foreach ($seg in $segments) {
            $basePm = Get-IDW $seg.midLat $seg.midLon $pmSensors 'pm25' 5
            $baseTemp = Get-IDW $seg.midLat $seg.midLon $tempRhSensors 'temp' 5
            $baseRh = Get-IDW $seg.midLat $seg.midLon $tempRhSensors 'rh' 5

            $microVar = 1.0 + 0.08 * [Math]::Sin($seg.index * 0.7)
            $pm = [Math]::Round([Math]::Max(1.0, $basePm * $rd.envFactor * $sc.pmMult * $microVar), 1)
            $temp = [Math]::Round($baseTemp + $rd.heatOffset + $sc.tempDelta, 1)
            $rh = [Math]::Round([Math]::Min(95.0, [Math]::Max(30.0, $baseRh + $sc.rhDelta)), 1)
            $hi = Get-HeatIndexC $temp $rh

            $pmNorm = [Math]::Min(100.0, [Math]::Max(0.0, ($pm / 45.0) * 100.0))
            $hiNorm = [Math]::Min(100.0, [Math]::Max(0.0, (($hi - 18.0) / 20.0) * 100.0))
            $score = [Math]::Round((0.55 * $pmNorm + 0.45 * $hiNorm), 1)

            $pmSum += $pm
            $hiSum += $hi
            $scoreSum += $score
            if ($pm -gt $maxPm) { $maxPm = $pm }
            if ($hi -gt $maxHi) { $maxHi = $hi }

            $features += [PSCustomObject]@{
                type       = 'Feature'
                geometry   = [PSCustomObject]@{
                    type        = 'LineString'
                    coordinates = $seg.coords
                }
                properties = [PSCustomObject]@{
                    routeId   = $rd.id
                    routeName = $rd.name
                    segIndex  = $seg.index
                    startKm   = $seg.startKm
                    endKm     = $seg.endKm
                    midKm     = $seg.midKm
                    pm25      = $pm
                    temp      = $temp
                    rh        = $rh
                    heatIndex = $hi
                    score     = $score
                    riskLevel = (Get-RiskLevel $score)
                }
            }
        }

        $cnt = [Math]::Max(1, $features.Count)
        $avgScore = [Math]::Round($scoreSum / $cnt, 1)
        $scenarioMap[$sc.id] = [PSCustomObject]@{
            summary = [PSCustomObject]@{
                avgPm25      = [Math]::Round($pmSum / $cnt, 1)
                maxPm25      = [Math]::Round($maxPm, 1)
                avgHeatIndex = [Math]::Round($hiSum / $cnt, 1)
                maxHeatIndex = [Math]::Round($maxHi, 1)
                avgScore     = $avgScore
                riskLevel    = (Get-RiskLevel $avgScore)
            }
            geojson = [PSCustomObject]@{
                type     = 'FeatureCollection'
                features = $features
            }
        }
    }

    $routeOutputs += [PSCustomObject]@{
        id           = $rd.id
        name         = $rd.name
        shortName    = $rd.shortName
        description  = $rd.description
        distanceKm   = $totalDistKm
        segmentCount = $segments.Count
        center       = $coords[[Math]::Floor($coords.Count / 2)]
        scenarios    = $scenarioMap
    }
}

$outputObj = [PSCustomObject]@{
    metadata = [PSCustomObject]@{
        generatedAt  = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss zzz')
        sensorSource = 'LASS AirBox (pm25.lass-net.org/data/last-all-airbox.json)'
        routeSource  = 'Mapbox Directions API (walking profile)'
        governance   = [PSCustomObject]@{
            taipeiRawSensors    = $taipeiRaw.Count
            validPmSensors      = $pmSensors.Count
            validTempRhSensors  = $tempRhSensors.Count
            droppedPmOutliers   = $droppedPm
            droppedTempOutliers = $droppedTemp
            droppedRhOutliers   = $droppedRh
            pmZeroFloorApplied  = $pmRelaxed
            note                = '微型感測器易受濕度與微環境干擾，本系統排除離群值（如濕度 >= 99.5% 或異常溫度），並以反距離加權（IDW）呈現路線相對暴露風險比較，非醫療診斷或國家級法定監測標準。'
        }
        scenarioNote = '三時段（06:00 晨跑、12:00 午跑、18:00 夜跑尖峰）係以即時抓取之台北市 AirBox 快照為基準，結合日變化溫濕度與尖峰交通空品係數所建立之比較情境。'
    }
    sensors  = [PSCustomObject]@{
        type     = 'FeatureCollection'
        features = $displaySensors
    }
    routes   = $routeOutputs
}

$jsonText = $outputObj | ConvertTo-Json -Depth 12
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($outJsonPath, $jsonText, $utf8NoBom)

Write-Output "Saved: $outJsonPath"
