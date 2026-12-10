#!/usr/bin/env bash
# Remove everything the stack created: empties the buckets, deletes the stack and the artifacts bucket,
# and turns off Bedrock invocation logging if it points at this stack's log group.
set -euo pipefail
export MSYS_NO_PATHCONV=1
STACK="${STACK:-practice-booklet}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
ARTIFACTS="${ARTIFACTS_BUCKET:-${STACK}-artifacts-${ACCOUNT}-${REGION}}"
out() { aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text; }

read -r -p "Delete stack $STACK in $ACCOUNT / $REGION, including all questions and progress? [y/N] " ok
[ "$ok" = "y" ] || { echo "aborted"; exit 1; }

LOGGROUP="$(out InvocationLogGroupName)"
CURRENT="$(aws bedrock get-model-invocation-logging-configuration --query loggingConfig.cloudWatchConfig.logGroupName --output text 2>/dev/null || true)"
if [ "$CURRENT" = "$LOGGROUP" ]; then
  echo "==> turning off Bedrock model invocation logging"
  aws bedrock delete-model-invocation-logging-configuration
fi

for b in "$(out UiBucketName)" "$(out SourceBucketName)"; do
  echo "==> emptying $b"; aws s3 rm "s3://$b" --recursive --only-show-errors
done

echo "==> deleting stack (CloudFront takes a few minutes)"
aws cloudformation delete-stack --stack-name "$STACK"
aws cloudformation wait stack-delete-complete --stack-name "$STACK"

if aws s3api head-bucket --bucket "$ARTIFACTS" >/dev/null 2>&1; then
  echo "==> deleting artifacts bucket $ARTIFACTS"
  aws s3 rb "s3://$ARTIFACTS" --force >/dev/null
fi
echo "Done."
