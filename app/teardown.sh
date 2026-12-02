#!/usr/bin/env bash
# Delete every AWS resource deploy.py created, in both regions it was deployed to.
# IAM users and the account itself are left alone.
# Run from Git Bash:  bash app/teardown.sh
set -u
export AWS_PAGER="" MSYS_NO_PATHCONV=1  # no "less" pager; keep /aws/... paths intact in Git Bash
P="--profile ${AWS_PROFILE:-hackathon}"
REGIONS="${REGIONS:-eu-north-1 eu-west-1}"  # every region you ran deploy.py in
ACCT=$(aws sts get-caller-identity $P --query Account --output text)
run() { echo "> $*"; "$@" 2>&1 | tail -2; }

for R in $REGIONS; do
  echo "##### $R"
  for a in $(aws apigatewayv2 get-apis $P --region $R --query "Items[?Name=='ask-archive-api'].ApiId" --output text); do
    run aws apigatewayv2 delete-api --api-id "$a" $P --region $R
  done
  run aws lambda delete-function --function-name ask-archive-ask $P --region $R
  for kb in $(aws bedrock-agent list-knowledge-bases $P --region $R --query "knowledgeBaseSummaries[?name=='ask-archive-kb'].knowledgeBaseId" --output text); do
    for d in $(aws bedrock-agent list-data-sources --knowledge-base-id "$kb" $P --region $R --query "dataSourceSummaries[].dataSourceId" --output text); do
      run aws bedrock-agent delete-data-source --knowledge-base-id "$kb" --data-source-id "$d" $P --region $R
    done
    run aws bedrock-agent delete-knowledge-base --knowledge-base-id "$kb" $P --region $R
  done
  for pool in $(aws cognito-idp list-user-pools --max-results 60 $P --region $R --query "UserPools[?Name=='ask-archive-users'].Id" --output text); do
    run aws cognito-idp update-user-pool --user-pool-id "$pool" --deletion-protection INACTIVE $P --region $R
    run aws cognito-idp delete-user-pool --user-pool-id "$pool" $P --region $R
  done
  run aws logs delete-log-group --log-group-name /aws/lambda/ask-archive-ask $P --region $R
  run aws s3 rb "s3://ask-archive-docs-$ACCT-$R" --force $P --region $R
  VB="ask-archive-vectors-$ACCT"
  sleep 20  # let the knowledge base deletion release the index
  run aws s3vectors delete-index --vector-bucket-name "$VB" --index-name docs $P --region $R
  run aws s3vectors delete-vector-bucket --vector-bucket-name "$VB" $P --region $R
done

echo "##### IAM roles"
for r in ask-archive-kb-role ask-archive-kb-role-eu-west-1 ask-archive-lambda-role ask-archive-lambda-role-eu-west-1; do
  for pol in $(aws iam list-role-policies --role-name "$r" $P --query PolicyNames --output text | tr -d '\r'); do
    run aws iam delete-role-policy --role-name "$r" --policy-name "$pol" $P
  done
  for arn in $(aws iam list-attached-role-policies --role-name "$r" $P --query "AttachedPolicies[].PolicyArn" --output text | tr -d '\r'); do
    run aws iam detach-role-policy --role-name "$r" --policy-arn "$arn" $P
  done
  run aws iam delete-role --role-name "$r" $P
done
echo "Done. Delete app/state*.json and app/web/config*.js too: they point at the resources that are now gone."
