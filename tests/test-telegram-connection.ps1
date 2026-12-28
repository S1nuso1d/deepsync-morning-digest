$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile((Join-Path $root 'connect-telegram.ps1'),[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Script syntax error.'}
$functions = $ast.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst]},$false)
foreach($name in @('Save-TelegramConnection','Read-TelegramConnection')){
    $fn = $functions | Where-Object Name -eq $name
    if(-not $fn){throw "Missing function: $name"}
    . ([scriptblock]::Create($fn.Extent.Text))
}
$path=Join-Path ([IO.Path]::GetTempPath()) ('digest-fixture-'+[guid]::NewGuid()+'.xml')
$fake='12345:FAKE_TEST_TOKEN_ONLY'
try {
    $secret=ConvertTo-SecureString $fake -AsPlainText -Force
    Save-TelegramConnection -Path $path -BotId '12345' -ChatId '67890' -Token $secret
    if((Get-Content -Raw -LiteralPath $path).Contains($fake)){throw 'Token stored in plaintext.'}
    $loaded=Read-TelegramConnection -Path $path
    if($loaded.UserName -ne '12345/67890' -or $loaded.GetNetworkCredential().Password -ne $fake){throw 'Credential roundtrip failed.'}
    Write-Host 'PASS: encrypted credential roundtrip with synthetic token'
} finally {
    if(Test-Path -LiteralPath $path){Remove-Item -LiteralPath $path -Force}
}