#!/usr/bin/env bash
# Create a user with a random temporary password (they must set a new one at first sign-in).
#   ./scripts/add-user.sh alice alice@example.com
set -euo pipefail
export MSYS_NO_PATHCONV=1
[ $# -eq 2 ] || { echo "usage: $0 <username> <email>" >&2; exit 1; }
STACK="${STACK:-practice-booklet}"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
POOL="$(aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)" \
  || { echo "stack $STACK not found in $REGION (set STACK / AWS_REGION)" >&2; exit 1; }
# 24 random hex chars + one of each required class (od reads a fixed byte count: no SIGPIPE under pipefail)
TEMP="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')Aa1!"
aws cognito-idp admin-create-user --user-pool-id "$POOL" --username "$1" \
  --user-attributes Name=email,Value="$2" Name=email_verified,Value=true \
  --temporary-password "$TEMP" --message-action SUPPRESS >/dev/null
echo "User $1 created. Temporary password (share it privately, valid 7 days):"
echo "  $TEMP"
