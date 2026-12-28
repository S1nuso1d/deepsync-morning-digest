param([switch]$Brand,[string]$ExpectedBotName,[switch]$Remember,[switch]$Rules,[string]$Model="mimo-v2.6:9b-q4_K_M")
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'
# Windows DPAPI encrypts the credential for the current Windows user and PC.
function Save-TelegramConnection {
    param([string]$Path,[string]$BotId,[string]$ChatId,[securestring]$Token)
    if($env:OS -ne 'Windows_NT'){throw 'Encrypted persistence is supported only on Windows.'}
    if($BotId -notmatch '^\d+$' -or $ChatId -notmatch '^\d+$'){throw 'Invalid bot or private chat ID.'}
    $credential=[pscredential]::new("$BotId/$ChatId",$Token)
    $credential | Export-Clixml -LiteralPath $Path
}
function Read-TelegramConnection {
    param([string]$Path)
    if($env:OS -ne 'Windows_NT'){throw 'Encrypted persistence is supported only on Windows.'}
    try {
        $credential=Import-Clixml -LiteralPath $Path
        if($credential -isnot [pscredential] -or $credential.UserName -notmatch '^\d+/\d+$'){throw 'Invalid connection.'}
        return $credential
    } catch {throw 'Could not read the saved Windows connection. Run again with -Remember to reconnect.'}
}
$connectionDir=Join-Path $env:LOCALAPPDATA 'DeepSync-Morning-Digest'
$connectionPath=Join-Path $connectionDir 'telegram.clixml'
function Get-DigestArguments {
    param([switch]$Rules,[string]$Model)
    if($Rules){ return @('-B','digest.py') }
    if([string]::IsNullOrWhiteSpace($Model)){throw 'Specify a model or use -Rules.'}
    return @('-B','digest.py','--ollama-model',$Model)
}
function Call-Telegram {
    param([string]$Method, [hashtable]$Body)
    $uri = "https://api.telegram.org/bot" + $env:TELEGRAM_BOT_TOKEN + "/" + $Method
    try {
        $params=@{Uri=$uri;Method='Post';TimeoutSec=30}
        if($Body) {
            $params.ContentType='application/json; charset=utf-8'
            $params.Body=[Text.Encoding]::UTF8.GetBytes(($Body | ConvertTo-Json -Compress))
        }
        $r=Invoke-RestMethod @params
        if($r.ok -ne $true) { throw 'Telegram refused the request.' }
        return $r.result
    } catch {
        if($_.Exception.Response) {
            $code=[int]$_.Exception.Response.StatusCode
            if($code -eq 401 -or $code -eq 404){throw "$Method - HTTP $code. Check the BotFather token."}
            if($code -eq 409){throw "$Method - HTTP 409. Stop other bot processes/webhooks before testing."}
            throw "$Method - HTTP $code. Telegram rejected the request."
        }
        throw "$Method - network or timeout; check the connection. For sendMessage, check the chat before retrying."
    }
}
function Set-BotAvatar {
    Add-Type -AssemblyName System.Drawing
    $img=[System.Drawing.Image]::FromFile((Join-Path $PSScriptRoot 'brand\Morning-Digest-Avatar.png'))
    $jpg=New-Object IO.MemoryStream
    try { $img.Save($jpg,[Drawing.Imaging.ImageFormat]::Jpeg);$photo=$jpg.ToArray() }
    finally { $img.Dispose();$jpg.Dispose() }
    $boundary='MorningDigest'+[Guid]::NewGuid().ToString('N')
    $head="--$boundary`r`nContent-Disposition: form-data; name=`"photo`"`r`n`r`n"+'{"type":"static","photo":"attach://avatar"}'+"`r`n--$boundary`r`nContent-Disposition: form-data; name=`"avatar`"; filename=`"avatar.jpg`"`r`nContent-Type: image/jpeg`r`n`r`n"
    $tail="`r`n--$boundary--`r`n"
    $body=New-Object IO.MemoryStream
    try {
        $h=[Text.Encoding]::UTF8.GetBytes($head);$t=[Text.Encoding]::UTF8.GetBytes($tail)
        $body.Write($h,0,$h.Length);$body.Write($photo,0,$photo.Length);$body.Write($t,0,$t.Length)
        $uri='https://api.telegram.org/bot'+$env:TELEGRAM_BOT_TOKEN+'/setMyProfilePhoto'
        try { $r=Invoke-RestMethod -Uri $uri -Method Post -ContentType "multipart/form-data; boundary=$boundary" -Body ($body.ToArray()) -TimeoutSec 30 }
        catch { throw 'Profile image was not confirmed by Telegram.' }
        if($r.ok -ne $true -or $r.result -ne $true){throw 'Profile image update rejected.'}
    } finally { $body.Dispose() }
}
try {
    $saved=$null
    if(-not $Remember -and (Test-Path -LiteralPath $connectionPath)){
        $saved=Read-TelegramConnection -Path $connectionPath
        $secure=$saved.Password
        Write-Host 'Using saved encrypted Telegram connection.'
    } else {
        Write-Host "Telegram test: open your new bot, press Start, and send a message."
        $secure = Read-Host "Paste the bot token (hidden)" -AsSecureString
    }
    $env:TELEGRAM_BOT_TOKEN = [System.Net.NetworkCredential]::new("", $secure).Password.Trim()
    if ($env:TELEGRAM_BOT_TOKEN -notmatch '^\d+:[A-Za-z0-9_-]+$') { throw 'Invalid token format' }
    $bot=Call-Telegram -Method 'getMe'
    Write-Host "Token verified: @$($bot.username)"
    if($Brand){
        if(-not $ExpectedBotName -or $bot.username -ine $ExpectedBotName){throw 'Bot identity does not match branding target.'}
        try {
            Set-BotAvatar
            $null=Call-Telegram -Method 'setMyShortDescription' -Body @{short_description='Утренняя сводка магазина: продажи, реклама и остатки. Проверенные цифры, приоритеты и действия.'}
            $null=Call-Telegram -Method 'setMyDescription' -Body @{description='Morning Digest помогает менеджеру начинать день с главного: показывает изменения выручки и заказов, риски остатков и рекламные расходы. Учебный прототип на синтетических данных. ИИ помогает расставлять приоритеты, цифры проверяет Python.'}
            $photos=Call-Telegram -Method 'getUserProfilePhotos' -Body @{user_id=$bot.id;limit=1}
            Write-Host "Branding confirmed; profile photos: $($photos.total_count)" -ForegroundColor Green
        } catch { Write-Host "Branding incomplete: $($_.Exception.Message)" -ForegroundColor Yellow }
    }
    if($saved){
        $bound=$saved.UserName.Split('/')
        if([string]$bot.id -ne $bound[0]){throw 'Saved bot identity does not match. Run again with -Remember.'}
        $chat=$bound[1]
        $recipient=Call-Telegram -Method 'getChat' -Body @{chat_id=$chat}
        if($recipient.type -ne 'private' -or [string]$recipient.id -ne $chat){throw 'Saved recipient could not be verified.'}
    } else {
        $updates=Call-Telegram -Method 'getUpdates'
        $ids=@($updates | Where-Object { $_.message -and $_.message.chat.type -eq 'private' } | ForEach-Object { [string]$_.message.chat.id } | Sort-Object -Unique)
        if ($ids.Count -eq 0) { throw 'No private messages: send your bot a message and run this script again.' }
        Write-Host "Private chat IDs: $($ids -join ', ')"
        $chat=Read-Host "Enter your own chat ID from the list"
        if($chat -notin $ids){throw 'Chat ID does not match the observed private-chat list.'}
    }
    $digestArguments=@(Get-DigestArguments -Rules:$Rules -Model $Model)
    python @digestArguments
    if($LASTEXITCODE -ne 0){throw 'Digest generation failed.'}
    $message=[IO.File]::ReadAllText((Join-Path $PSScriptRoot 'outputs\digest.html'),[Text.Encoding]::UTF8).TrimEnd()
    if($message.Length -eq 0 -or $message.Length -gt 4096){throw 'Digest length is invalid.'}
    $sent=Call-Telegram -Method 'sendMessage' -Body @{chat_id=$chat;text=$message;parse_mode='HTML'}
    if(-not $sent.message_id){throw 'Delivery not confirmed. Check your bot chat before repeating.'}
    $report=Get-Content -Raw -Encoding UTF8 (Join-Path $PSScriptRoot 'outputs\report.json') | ConvertFrom-Json
    @{ok=$true;message_id=$sent.message_id;ranking_mode=$report.ranking_mode;at_utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $PSScriptRoot 'outputs\telegram-delivery.json')
    Write-Host "Confirmed Telegram delivery: message_id=$($sent.message_id), ranking_mode=$($report.ranking_mode). Verify the bot chat." -ForegroundColor Green
    if($Remember){
        try {
            $null=New-Item -ItemType Directory -Path $connectionDir -Force
            $normalized=ConvertTo-SecureString $env:TELEGRAM_BOT_TOKEN -AsPlainText -Force
            Save-TelegramConnection -Path $connectionPath -BotId ([string]$bot.id) -ChatId $chat -Token $normalized
            Write-Host 'Connection saved securely for this Windows user. Next launch needs no token.' -ForegroundColor Green
        } catch { Write-Host 'Message delivered, but connection could not be saved.' -ForegroundColor Yellow }
    }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
} finally {
    Remove-Item Env:TELEGRAM_BOT_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:TELEGRAM_CHAT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    $secure=$null
    Write-Host "Token removed from this session."
}