#!/usr/bin/env bash
# Deploy or update the stack, upload topic notes and the UI.
#   ./scripts/deploy.sh                                  # defaults
#   STACK=my-booklet ./scripts/deploy.sh JudgeModelId=us.anthropic.claude-sonnet-5-5 JudgeFoundationModel=anthropic.claude-sonnet-5-5
#   ENABLE_INVOCATION_LOGGING=1 ./scripts/deploy.sh      # also turn on Bedrock model invocation logging (account + Region wide)
set -euo pipefail
export MSYS_NO_PATHCONV=1   # Git Bash on Windows: don't rewrite /paths in arguments
cd "$(dirname "$0")/.."

STACK="${STACK:-practice-booklet}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
ARTIFACTS="${ARTIFACTS_BUCKET:-${STACK}-artifacts-${ACCOUNT}-${REGION}}"
mkdir -p .build

echo "==> stack $STACK in $ACCOUNT / $REGION"
if ! aws s3api head-bucket --bucket "$ARTIFACTS" >/dev/null 2>&1; then
  echo "==> creating artifacts bucket $ARTIFACTS"
  if [ "$REGION" = "us-east-1" ]; then aws s3api create-bucket --bucket "$ARTIFACTS" >/dev/null
  else aws s3api create-bucket --bucket "$ARTIFACTS" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null; fi
  aws s3api put-public-access-block --bucket "$ARTIFACTS" \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
fi

echo "==> packaging (Lambda code + state machine definition)"
aws cloudformation package --template-file template.yaml --s3-bucket "$ARTIFACTS" --s3-prefix "$STACK" \
  --output-template-file .build/packaged.yaml >/dev/null

echo "==> deploying (first run takes ~5-10 min, mostly CloudFront)"
aws cloudformation deploy --template-file .build/packaged.yaml --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
  ${1:+--parameter-overrides "$@"}

out() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }
param() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Parameters[?ParameterKey=='$1'].ParameterValue" --output text; }
SITE="$(out SiteUrl)"; API="$(out ApiUrl)"; CLIENT="$(out UserPoolClientId)"
SRC="$(out SourceBucketName)"; UI="$(out UiBucketName)"; DIST="$(out DistributionId)"
GEN="$(param GeneratorModelId)"; JUDGE="$(param JudgeModelId)"

echo "==> uploading topic notes"
aws s3 cp data/topics/ "s3://$SRC/" --recursive --exclude "*" --include "*.txt" --only-show-errors
aws s3 cp data/topics.json "s3://$SRC/topics.json" --content-type application/json --only-show-errors

echo "==> building and uploading the UI"
rm -rf .build/ui && cp -r ui .build/ui && rm -f .build/ui/config.example.js
printf 'window.QGEN = { region: "%s", apiUrl: "%s", clientId: "%s" };\n' "$REGION" "$API" "$CLIENT" > .build/ui/config.js
sed -i -e "s|__SITE_URL__|$SITE|g" -e "s|__REGION__|$REGION|g" -e "s|__GENERATOR__|$GEN|g" -e "s|__JUDGE__|$JUDGE|g" .build/ui/index.html
aws s3 sync .build/ui "s3://$UI/" --delete --only-show-errors
aws cloudfront create-invalidation --distribution-id "$DIST" --paths "/*" --query Invalidation.Id --output text >/dev/null

if [ "${ENABLE_INVOCATION_LOGGING:-0}" = "1" ]; then
  CURRENT="$(aws bedrock get-model-invocation-logging-configuration --query loggingConfig.cloudWatchConfig.logGroupName --output text 2>/dev/null || true)"
  if [ -n "$CURRENT" ] && [ "$CURRENT" != "None" ] && [ "$CURRENT" != "$(out InvocationLogGroupName)" ]; then
    echo "!! invocation logging already sends to $CURRENT in this Region; leaving it unchanged"
  else
    echo "==> enabling Bedrock model invocation logging (text only) -> $(out InvocationLogGroupName)"
    aws bedrock put-model-invocation-logging-configuration --logging-config \
      "{\"cloudWatchConfig\":{\"logGroupName\":\"$(out InvocationLogGroupName)\",\"roleArn\":\"$(out InvocationLoggingRoleArn)\"},\"textDataDeliveryEnabled\":true,\"imageDataDeliveryEnabled\":false,\"embeddingDataDeliveryEnabled\":false}"
  fi
fi

echo
echo "Done. Site: $SITE"
echo "Add a user:  ./scripts/add-user.sh <username> <email>"
