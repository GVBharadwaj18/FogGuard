# Build and deploy the stack in one command: powershell -File scripts/deploy.ps1   (README "Deploy")
#   -Demo  also turns on the 1-minute scheduler that loops the foggy demo morning (for judging). A deploy without it turns it off.
param([switch]$Demo)
# Needs only a live `aws login --profile fogguard` session: the fogguard-auto profile renews the short-lived keys itself.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$env:AWS_PROFILE = "fogguard-auto"; $env:SAM_CLI_TELEMETRY = "0"
Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue  # stale exported keys would win
python scripts/build_lambda.py; if ($LASTEXITCODE) { exit $LASTEXITCODE }
sam validate --lint; if ($LASTEXITCODE) { exit $LASTEXITCODE }
sam build; if ($LASTEXITCODE) { exit $LASTEXITCODE }  # always: sam deploy uses the last build
sam deploy --stack-name fogguard --resolve-s3 --capabilities CAPABILITY_IAM --region ap-south-1 --no-confirm-changeset --no-fail-on-empty-changeset `
  --parameter-overrides "ScheduleState=$(if ($Demo) { 'ENABLED' } else { 'DISABLED' })"
exit $LASTEXITCODE
