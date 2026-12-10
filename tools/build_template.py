"""Writes template.yaml (CloudFormation). Prompts come from prompts/*.txt, the dashboard from tools/dashboard.json.

Run after editing prompts or the dashboard:  python tools/build_template.py
"""
import json, pathlib, textwrap

ROOT = pathlib.Path(__file__).resolve().parents[1]

def prompt_parts(name):
    txt = (ROOT / "prompts" / f"{name}.txt").read_text(encoding="utf-8")
    system = txt.split("=== SYSTEM MESSAGE ===")[1].split("=== USER MESSAGE ===")[0].strip()
    user = txt.split("=== USER MESSAGE ===")[1].strip()
    return system, user

def block(text, indent):
    pad = " " * indent
    return "|-\n" + "\n".join(pad + line if line else "" for line in text.splitlines())

GEN_SYS, GEN_USER = prompt_parts("generator")
JUD_SYS, JUD_USER = prompt_parts("judge")
GEN_VARS = ["topic", "notes", "focus", "letter", "feedback"]
JUD_VARS = ["notes", "question"]

dash = json.dumps(json.loads((ROOT / "tools" / "dashboard.json").read_text(encoding="utf-8")), separators=(",", ":"))

def prompt_resource(logical, suffix, system, user, variables, model_param):
    vars_yaml = "\n".join(f"                  - Name: {v}" for v in variables)
    return f"""
  {logical}:
    Type: AWS::Bedrock::Prompt
    Properties:
      Name: !Sub "${{AWS::StackName}}-{suffix}"
      Description: "{suffix.capitalize()} prompt for the practice-question workflow"
      DefaultVariant: default
      Variants:
        - Name: default
          TemplateType: CHAT
          ModelId: !Sub "arn:${{AWS::Partition}}:bedrock:${{AWS::Region}}:${{AWS::AccountId}}:inference-profile/${{{model_param}}}"
          InferenceConfiguration:
            Text:
              MaxTokens: 3000
          TemplateConfiguration:
            Chat:
              System:
                - Text: {block(system, 20)}
              Messages:
                - Role: user
                  Content:
                    - Text: {block(user, 24)}
              InputVariables:
{vars_yaml}

  {logical}Version:
    Type: AWS::Bedrock::PromptVersion
    Properties:
      PromptArn: !GetAtt {logical}.Arn
      Description: "v1 created by the stack"
"""

ROUTES = ["GET /topics", "GET /questions", "POST /generate", "GET /status", "GET /progress", "POST /progress", "DELETE /progress"]
routes_yaml = "".join(f"""
  Route{r.split(' /')[0].title()}{r.split(' /')[1].title()}:
    Type: AWS::ApiGatewayV2::Route
    Properties:
      ApiId: !Ref HttpApi
      RouteKey: "{r}"
      Target: !Sub "integrations/${{ApiIntegration}}"
      AuthorizationType: JWT
      AuthorizerId: !Ref JwtAuthorizer
""" for r in ROUTES)

T = f"""AWSTemplateFormatVersion: "2010-09-09"
Description: >-
  Practice Booklet: AI-generated certification practice questions. Step Functions drafts each question with one
  Bedrock model and has a second model judge it blind; prompts live in Bedrock Prompt Management, the active
  versions in AppConfig (validated, alarm rollback). Cognito-protected HTTP API, CloudFront + private S3 UI,
  DynamoDB for questions and per-user progress, CloudWatch dashboard and alarm.

Parameters:
  GeneratorModelId:
    Type: String
    Default: us.anthropic.claude-opus-5-5
    Description: Inference profile ID that drafts questions (must be enabled in Bedrock model access).
  GeneratorFoundationModel:
    Type: String
    Default: anthropic.claude-opus-5-5
    Description: Foundation model ID behind GeneratorModelId (used to scope IAM).
  JudgeModelId:
    Type: String
    Default: us.openai.gpt-6.2-astra
    Description: Inference profile ID that judges questions blind. Use a different model family than the generator.
  JudgeFoundationModel:
    Type: String
    Default: openai.gpt-6.2-astra
    Description: Foundation model ID behind JudgeModelId (used to scope IAM).
  GeneratorPricePer1MInput:
    Type: String
    Default: "4.40"
    Description: USD per 1M input tokens for the generator (dashboard cost estimate only).
  GeneratorPricePer1MOutput:
    Type: String
    Default: "22.00"
  JudgePricePer1MInput:
    Type: String
    Default: "8.80"
  JudgePricePer1MOutput:
    Type: String
    Default: "44.00"
  MaxQuestionsPerRequest:
    Type: Number
    Default: 5
    MinValue: 1
    MaxValue: 10
  ApiRateLimit:
    Type: Number
    Default: 5
    Description: Steady-state requests per second for the whole API (cost guard).
  ApiBurstLimit:
    Type: Number
    Default: 10
  MetricNamespace:
    Type: String
    Default: QGen
  RejectionAlarmThreshold:
    Type: Number
    Default: 0.5
    Description: Alarm (and AppConfig rollback) when the judge rejects more than this share of attempts in 5 minutes.
  InvocationLogRetentionDays:
    Type: Number
    Default: 7
    AllowedValues: [1, 3, 5, 7, 14, 30, 60, 90]

Resources:
  # ---------------------------------------------------------------- storage
  SourceBucket:
    Type: AWS::S3::Bucket
    Properties:
      PublicAccessBlockConfiguration: {{BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true}}
      OwnershipControls: {{Rules: [{{ObjectOwnership: BucketOwnerEnforced}}]}}
      BucketEncryption: {{ServerSideEncryptionConfiguration: [{{ServerSideEncryptionByDefault: {{SSEAlgorithm: AES256}}}}]}}

  UiBucket:
    Type: AWS::S3::Bucket
    Properties:
      PublicAccessBlockConfiguration: {{BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true}}
      OwnershipControls: {{Rules: [{{ObjectOwnership: BucketOwnerEnforced}}]}}
      BucketEncryption: {{ServerSideEncryptionConfiguration: [{{ServerSideEncryptionByDefault: {{SSEAlgorithm: AES256}}}}]}}

  QuestionsTable:
    Type: AWS::DynamoDB::Table
    Properties:
      BillingMode: PAY_PER_REQUEST
      AttributeDefinitions: [{{AttributeName: topic, AttributeType: S}}, {{AttributeName: id, AttributeType: S}}]
      KeySchema: [{{AttributeName: topic, KeyType: HASH}}, {{AttributeName: id, KeyType: RANGE}}]

  ProgressTable:
    Type: AWS::DynamoDB::Table
    Properties:
      BillingMode: PAY_PER_REQUEST
      AttributeDefinitions: [{{AttributeName: user, AttributeType: S}}, {{AttributeName: qkey, AttributeType: S}}]
      KeySchema: [{{AttributeName: user, KeyType: HASH}}, {{AttributeName: qkey, KeyType: RANGE}}]

  # ---------------------------------------------------------------- UI hosting (private bucket behind CloudFront)
  UiOriginAccessControl:
    Type: AWS::CloudFront::OriginAccessControl
    Properties:
      OriginAccessControlConfig:
        Name: !Sub "${{AWS::StackName}}-ui"
        OriginAccessControlOriginType: s3
        SigningBehavior: always
        SigningProtocol: sigv4

  Distribution:
    Type: AWS::CloudFront::Distribution
    Properties:
      DistributionConfig:
        Enabled: true
        Comment: !Sub "${{AWS::StackName}} UI"
        DefaultRootObject: index.html
        HttpVersion: http2and3
        PriceClass: PriceClass_100
        Origins:
          - Id: ui
            DomainName: !GetAtt UiBucket.RegionalDomainName
            S3OriginConfig: {{OriginAccessIdentity: ""}}
            OriginAccessControlId: !GetAtt UiOriginAccessControl.Id
        DefaultCacheBehavior:
          TargetOriginId: ui
          ViewerProtocolPolicy: redirect-to-https
          AllowedMethods: [GET, HEAD]
          Compress: true
          CachePolicyId: 658327ea-f89d-4fab-a63d-7e88639e58f6          # Managed-CachingOptimized
          ResponseHeadersPolicyId: 67f7725c-6f97-4210-82d7-5512b31e9d03 # Managed-SecurityHeadersPolicy

  UiBucketPolicy:
    Type: AWS::S3::BucketPolicy
    Properties:
      Bucket: !Ref UiBucket
      PolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Sid: AllowCloudFrontOAC
            Effect: Allow
            Principal: {{Service: cloudfront.amazonaws.com}}
            Action: s3:GetObject
            Resource: !Sub "${{UiBucket.Arn}}/*"
            Condition:
              StringEquals:
                AWS:SourceArn: !Sub "arn:${{AWS::Partition}}:cloudfront::${{AWS::AccountId}}:distribution/${{Distribution}}"

  # ---------------------------------------------------------------- identity
  UserPool:
    Type: AWS::Cognito::UserPool
    Properties:
      UserPoolName: !Sub "${{AWS::StackName}}-users"
      AdminCreateUserConfig: {{AllowAdminCreateUserOnly: true}}
      UsernameConfiguration: {{CaseSensitive: false}}
      Policies:
        PasswordPolicy: {{MinimumLength: 8, RequireLowercase: true, RequireUppercase: true, RequireNumbers: true, RequireSymbols: true, TemporaryPasswordValidityDays: 7}}

  UserPoolClient:
    Type: AWS::Cognito::UserPoolClient
    Properties:
      UserPoolId: !Ref UserPool
      ClientName: !Sub "${{AWS::StackName}}-ui"
      GenerateSecret: false
      ExplicitAuthFlows: [ALLOW_USER_PASSWORD_AUTH, ALLOW_USER_SRP_AUTH, ALLOW_REFRESH_TOKEN_AUTH]
      PreventUserExistenceErrors: ENABLED
      EnableTokenRevocation: true
      AccessTokenValidity: 60
      IdTokenValidity: 60
      RefreshTokenValidity: 30
      TokenValidityUnits: {{AccessToken: minutes, IdToken: minutes, RefreshToken: days}}

  # ---------------------------------------------------------------- prompts (Bedrock Prompt Management)
{prompt_resource("GeneratorPrompt", "generator", GEN_SYS, GEN_USER, GEN_VARS, "GeneratorModelId")}
{prompt_resource("JudgePrompt", "judge", JUD_SYS, JUD_USER, JUD_VARS, "JudgeModelId")}
  # ---------------------------------------------------------------- AppConfig: which prompt versions are live
  AppConfigApplication:
    Type: AWS::AppConfig::Application
    Properties:
      Name: !Ref AWS::StackName

  AppConfigProfile:
    Type: AWS::AppConfig::ConfigurationProfile
    Properties:
      ApplicationId: !Ref AppConfigApplication
      Name: prompts
      LocationUri: hosted
      Type: AWS.Freeform
      Validators:
        - Type: JSON_SCHEMA
          Content: !Sub |
            {{"$schema": "http://json-schema.org/draft-04/schema#", "type": "object", "additionalProperties": false,
             "required": ["generatorPrompt", "judgePrompt"],
             "properties": {{
               "generatorPrompt": {{"type": "string", "pattern": "^${{GeneratorPrompt.Arn}}:[0-9]+$"}},
               "judgePrompt": {{"type": "string", "pattern": "^${{JudgePrompt.Arn}}:[0-9]+$"}}}}}}

  AppConfigEnvironment:
    Type: AWS::AppConfig::Environment
    Properties:
      ApplicationId: !Ref AppConfigApplication
      Name: prod
      Monitors:
        - AlarmArn: !GetAtt RejectionAlarm.Arn
          AlarmRoleArn: !GetAtt AppConfigMonitorRole.Arn

  ImmediateDeploymentStrategy:
    Type: AWS::AppConfig::DeploymentStrategy
    Properties:
      Name: !Sub "${{AWS::StackName}}-immediate"
      Description: Initial deployment by the stack. Use AppConfig.AllAtOnce (10 min bake) for later prompt changes.
      DeploymentDurationInMinutes: 0
      FinalBakeTimeInMinutes: 0
      GrowthFactor: 100
      ReplicateTo: NONE

  PromptConfigVersion:
    Type: AWS::AppConfig::HostedConfigurationVersion
    Properties:
      ApplicationId: !Ref AppConfigApplication
      ConfigurationProfileId: !Ref AppConfigProfile
      ContentType: application/json
      Content: !Sub '{{"generatorPrompt": "${{GeneratorPromptVersion.Arn}}", "judgePrompt": "${{JudgePromptVersion.Arn}}"}}'

  PromptConfigDeployment:
    Type: AWS::AppConfig::Deployment
    Properties:
      ApplicationId: !Ref AppConfigApplication
      EnvironmentId: !Ref AppConfigEnvironment
      ConfigurationProfileId: !Ref AppConfigProfile
      ConfigurationVersion: !Ref PromptConfigVersion
      DeploymentStrategyId: !Ref ImmediateDeploymentStrategy

  AppConfigMonitorRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal: {{Service: appconfig.amazonaws.com}}
            Action: sts:AssumeRole
            Condition: {{StringEquals: {{aws:SourceAccount: !Ref AWS::AccountId}}}}
      Policies:
        - PolicyName: read-alarm
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action: cloudwatch:DescribeAlarms   # does not support resource-level permissions
                Resource: "*"

  # ---------------------------------------------------------------- workflow
  StateMachineRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal: {{Service: states.amazonaws.com}}
            Action: sts:AssumeRole
            Condition: {{StringEquals: {{aws:SourceAccount: !Ref AWS::AccountId}}}}
      Policies:
        - PolicyName: qgen-least-privilege
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: ReadPromptConfig
                Effect: Allow
                Action: [appconfig:StartConfigurationSession, appconfig:GetLatestConfiguration]
                Resource: !Sub "arn:${{AWS::Partition}}:appconfig:${{AWS::Region}}:${{AWS::AccountId}}:application/${{AppConfigApplication}}/environment/${{AppConfigEnvironment}}/configuration/${{AppConfigProfile}}"
              - Sid: UsePrompts
                Effect: Allow
                Action: [bedrock:RenderPrompt, bedrock:InvokeModel, bedrock:GetPrompt]
                Resource:
                  - !GetAtt GeneratorPrompt.Arn
                  - !Sub "${{GeneratorPrompt.Arn}}:*"
                  - !GetAtt JudgePrompt.Arn
                  - !Sub "${{JudgePrompt.Arn}}:*"
              - Sid: InvokeModels
                Effect: Allow
                Action: bedrock:InvokeModel
                Resource:
                  - !Sub "arn:${{AWS::Partition}}:bedrock:${{AWS::Region}}:${{AWS::AccountId}}:inference-profile/${{GeneratorModelId}}"
                  - !Sub "arn:${{AWS::Partition}}:bedrock:${{AWS::Region}}:${{AWS::AccountId}}:inference-profile/${{JudgeModelId}}"
                  - !Sub "arn:${{AWS::Partition}}:bedrock:*::foundation-model/${{GeneratorFoundationModel}}*"
                  - !Sub "arn:${{AWS::Partition}}:bedrock:*::foundation-model/${{JudgeFoundationModel}}*"
              - Sid: ReadTopicNotes
                Effect: Allow
                Action: s3:GetObject
                Resource: !Sub "${{SourceBucket.Arn}}/*"
              - Sid: SaveQuestions
                Effect: Allow
                Action: dynamodb:PutItem
                Resource: !GetAtt QuestionsTable.Arn
              - Sid: PublishMetrics
                Effect: Allow
                Action: cloudwatch:PutMetricData
                Resource: "*"
                Condition: {{StringEquals: {{cloudwatch:namespace: !Ref MetricNamespace}}}}

  StateMachine:
    Type: AWS::StepFunctions::StateMachine
    Properties:
      StateMachineName: !Sub "${{AWS::StackName}}-generator"
      StateMachineType: STANDARD
      RoleArn: !GetAtt StateMachineRole.Arn
      DefinitionS3Location: statemachine/qgen.asl.json      # uploaded by `aws cloudformation package`
      DefinitionSubstitutions:
        SourceBucket: !Ref SourceBucket
        QuestionsTable: !Ref QuestionsTable
        AppConfigApplication: !Ref AppConfigApplication
        AppConfigEnvironment: !Ref AppConfigEnvironment
        AppConfigProfile: !Ref AppConfigProfile
        MetricNamespace: !Ref MetricNamespace

  # ---------------------------------------------------------------- API
  ApiLogGroup:
    Type: AWS::Logs::LogGroup
    Properties:
      LogGroupName: !Sub "/aws/lambda/${{AWS::StackName}}-api"
      RetentionInDays: 14

  ApiFunctionRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal: {{Service: lambda.amazonaws.com}}
            Action: sts:AssumeRole
      Policies:
        - PolicyName: qgen-api-least-privilege
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Sid: StartGenerator
                Effect: Allow
                Action: states:StartExecution
                Resource: !Ref StateMachine
              - Sid: DescribeGeneratorRuns
                Effect: Allow
                Action: states:DescribeExecution
                Resource: !Sub "arn:${{AWS::Partition}}:states:${{AWS::Region}}:${{AWS::AccountId}}:execution:${{StateMachine.Name}}:*"
              - Sid: ReadQuestions
                Effect: Allow
                Action: dynamodb:Query
                Resource: !GetAtt QuestionsTable.Arn
              - Sid: UserProgress
                Effect: Allow
                Action: [dynamodb:Query, dynamodb:UpdateItem, dynamodb:BatchWriteItem]
                Resource: !GetAtt ProgressTable.Arn
              - Sid: ReadTopicList
                Effect: Allow
                Action: s3:GetObject
                Resource: !Sub "${{SourceBucket.Arn}}/topics.json"
              - Sid: Logs
                Effect: Allow
                Action: [logs:CreateLogStream, logs:PutLogEvents]
                Resource: !GetAtt ApiLogGroup.Arn

  ApiFunction:
    Type: AWS::Lambda::Function
    Properties:
      FunctionName: !Sub "${{AWS::StackName}}-api"
      Runtime: python3.13
      Architectures: [arm64]
      Handler: app.lambda_handler
      Code: src/api/                                         # uploaded by `aws cloudformation package`
      Timeout: 10
      MemorySize: 256
      Role: !GetAtt ApiFunctionRole.Arn
      LoggingConfig: {{LogGroup: !Ref ApiLogGroup}}
      Environment:
        Variables:
          TABLE_NAME: !Ref QuestionsTable
          PROGRESS_TABLE: !Ref ProgressTable
          SOURCE_BUCKET: !Ref SourceBucket
          STATE_MACHINE_ARN: !Ref StateMachine
          MAX_COUNT: !Ref MaxQuestionsPerRequest

  HttpApi:
    Type: AWS::ApiGatewayV2::Api
    Properties:
      Name: !Sub "${{AWS::StackName}}-api"
      ProtocolType: HTTP
      CorsConfiguration:
        AllowOrigins: [!Sub "https://${{Distribution.DomainName}}"]
        AllowMethods: [GET, POST, DELETE, OPTIONS]
        AllowHeaders: [authorization, content-type]
        MaxAge: 3600

  JwtAuthorizer:
    Type: AWS::ApiGatewayV2::Authorizer
    Properties:
      ApiId: !Ref HttpApi
      Name: cognito
      AuthorizerType: JWT
      IdentitySource: [$request.header.Authorization]
      JwtConfiguration:
        Audience: [!Ref UserPoolClient]
        Issuer: !Sub "https://cognito-idp.${{AWS::Region}}.amazonaws.com/${{UserPool}}"

  ApiIntegration:
    Type: AWS::ApiGatewayV2::Integration
    Properties:
      ApiId: !Ref HttpApi
      IntegrationType: AWS_PROXY
      IntegrationUri: !GetAtt ApiFunction.Arn
      PayloadFormatVersion: "2.0"
{routes_yaml}
  ApiStage:
    Type: AWS::ApiGatewayV2::Stage
    Properties:
      ApiId: !Ref HttpApi
      StageName: $default
      AutoDeploy: true
      DefaultRouteSettings:
        ThrottlingRateLimit: !Ref ApiRateLimit
        ThrottlingBurstLimit: !Ref ApiBurstLimit

  ApiInvokePermission:
    Type: AWS::Lambda::Permission
    Properties:
      FunctionName: !Ref ApiFunction
      Action: lambda:InvokeFunction
      Principal: apigateway.amazonaws.com
      SourceArn: !Sub "arn:${{AWS::Partition}}:execute-api:${{AWS::Region}}:${{AWS::AccountId}}:${{HttpApi}}/*"

  # ---------------------------------------------------------------- observability & safe rollout
  InvocationLogGroup:
    Type: AWS::Logs::LogGroup
    Properties:
      LogGroupName: !Sub "/aws/bedrock/${{AWS::StackName}}-invocations"
      RetentionInDays: !Ref InvocationLogRetentionDays

  InvocationLoggingRole:
    Type: AWS::IAM::Role
    Properties:
      Description: Lets Bedrock write model invocation logs. Logging itself is an account/Region setting (see scripts/deploy.sh).
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal: {{Service: bedrock.amazonaws.com}}
            Action: sts:AssumeRole
            Condition:
              StringEquals: {{aws:SourceAccount: !Ref AWS::AccountId}}
              ArnLike: {{aws:SourceArn: !Sub "arn:${{AWS::Partition}}:bedrock:${{AWS::Region}}:${{AWS::AccountId}}:*"}}
      Policies:
        - PolicyName: write-invocation-logs
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action: [logs:CreateLogStream, logs:PutLogEvents]
                Resource: !Sub "${{InvocationLogGroup.Arn}}:log-stream:*"

  RejectionAlarm:
    Type: AWS::CloudWatch::Alarm
    Properties:
      AlarmName: !Sub "${{AWS::StackName}}-judge-rejection"
      AlarmDescription: Judge rejects too many drafts. Attached to AppConfig prod, so a bad prompt deployment rolls back during bake.
      Namespace: !Ref MetricNamespace
      MetricName: JudgeRejected
      Statistic: Average
      Period: 300
      EvaluationPeriods: 1
      Threshold: !Ref RejectionAlarmThreshold
      ComparisonOperator: GreaterThanThreshold
      TreatMissingData: notBreaching

  Dashboard:
    Type: AWS::CloudWatch::Dashboard
    Properties:
      DashboardName: !Ref AWS::StackName
      DashboardBody: !Sub |
        {dash}

Outputs:
  SiteUrl:
    Value: !Sub "https://${{Distribution.DomainName}}"
  ApiUrl:
    Value: !GetAtt HttpApi.ApiEndpoint
  UserPoolId:
    Value: !Ref UserPool
  UserPoolClientId:
    Value: !Ref UserPoolClient
  SourceBucketName:
    Value: !Ref SourceBucket
  UiBucketName:
    Value: !Ref UiBucket
  DistributionId:
    Value: !Ref Distribution
  StateMachineArn:
    Value: !Ref StateMachine
  InvocationLogGroupName:
    Value: !Ref InvocationLogGroup
  InvocationLoggingRoleArn:
    Value: !GetAtt InvocationLoggingRole.Arn
  QuestionsTableName:
    Value: !Ref QuestionsTable
"""
(ROOT / "template.yaml").write_text(T, encoding="utf-8")
print("wrote template.yaml", len(T), "chars")
