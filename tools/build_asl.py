"""Builds statemachine/qgen.asl.json. Placeholders ${...} are filled by CloudFormation DefinitionSubstitutions."""
import json, pathlib

BUCKET = "${SourceBucket}"
TABLE = "${QuestionsTable}"
GEN = "us.anthropic.claude-opus-5-5"
JUDGE = "us.openai.gpt-6.2-astra"
# Active prompt versions come from AppConfig (application / environment / profile created by the stack).
# A single run can still override them with execution input generatorPrompt / judgePrompt.
APPCONFIG = {"ApplicationIdentifier": "${AppConfigApplication}", "EnvironmentIdentifier": "${AppConfigEnvironment}", "ConfigurationProfileIdentifier": "${AppConfigProfile}"}

Q_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["stem", "options", "answer", "explanation"],
    "properties": {
        "stem": {"type": "string"},
        "options": {"type": "object", "additionalProperties": False, "required": ["A", "B", "C", "D"],
                    "properties": {k: {"type": "string"} for k in "ABCD"}},
        "answer": {"type": "string", "enum": list("ABCD")},
        "explanation": {"type": "string"},
    },
}
J_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["reasoning", "your_answer", "single_correct", "factual_errors", "score", "feedback"],
    "properties": {
        "reasoning": {"type": "string"},
        "your_answer": {"type": "string", "enum": list("ABCD")},
        "single_correct": {"type": "boolean"},
        "factual_errors": {"type": "string"},
        "score": {"type": "integer"},
        "feedback": {"type": "string"},
    },
}

GEN_SYSTEM = (
    "You write practice questions for the AWS Certified Generative AI Developer - Professional exam (AIP-C01). "
    "Style: a realistic 2-4 sentence company scenario with concrete constraints, ending in a question with a qualifier "
    "such as MOST cost-effective, LEAST operational overhead, or MOST secure. Exactly one option is correct. "
    "Every distractor is a real AWS service or feature that fails exactly one stated requirement, or describes a real "
    "service with the wrong mechanism. No 'all of the above', no trick wording, options of similar length. "
    "The explanation says why the answer is right and, in one clause each, why every other option is wrong."
)
JUDGE_SYSTEM = (
    "You are a strict reviewer of AWS certification practice questions. You did not write this question. "
    "Solve it yourself first, using current AWS facts and the reference notes. Then judge it: is there exactly one "
    "defensible answer, are the distractors plausible, is anything factually wrong or outdated, does it read like a "
    "real AIP-C01 question. Score 1-10 (8+ means publishable). In feedback, give the specific fix the author should make."
)

def text_of(result):  # first text block; GPT-6 Astra puts a reasoning block before it
    return f"$parse(({result}.Output.Message.Content.Text)[0])"

def converse(model, system, user_expr, schema, name):
    return {
        "ModelId": model,
        "System": [{"Text": system}],
        "Messages": [{"Role": "user", "Content": [{"Text": "{% " + user_expr + " %}"}]}],
        "InferenceConfig": {"MaxTokens": 3000},
        "OutputConfig": {"TextFormat": {"Type": "json_schema",
                                        "Structure": {"JsonSchema": {"Name": name, "Schema": json.dumps(schema)}}}},
    }

def converse_prompt(prompt_var, variables, schema, name):
    return {
        "ModelId": "{% " + prompt_var + " %}",
        "PromptVariables": {k: {"Text": "{% " + expr + " %}"} for k, expr in variables.items()},
        "OutputConfig": {"TextFormat": {"Type": "json_schema",
                                        "Structure": {"JsonSchema": {"Name": name, "Schema": json.dumps(schema)}}}},
    }

RETRY = [{
    "ErrorEquals": ["BedrockRuntime.ThrottlingException", "BedrockRuntime.ServiceUnavailableException",
                    "BedrockRuntime.ModelTimeoutException", "BedrockRuntime.InternalServerException"],
    "IntervalSeconds": 3, "MaxAttempts": 4, "BackoffRate": 2, "JitterStrategy": "FULL",
}]

gen_user = (
    "'Reference notes for topic \"' & $topic & '\" (one decision per line):\\n' & $source & "
    "'\\n\\nThe question must test THIS decision from the notes (use the other lines only as distractor ideas):\\n' & "
    "$lines[($offset + $n - 1) % $count($lines)] & "
    "'\\n\\nPut the correct answer in option ' & ['A','B','C','D'][($offset + $n) % 4] & "
    "' and write the explanation using the final letters.' & "
    "($feedback != '' ? '\\n\\nA reviewer rejected your previous draft. Their feedback: ' & $feedback & "
    "'\\nWrite a new question that fixes this.' : '')"
)
gen_vars = {
    "topic": "$topicLabel",
    "notes": "$source",
    "focus": "$lines[($offset + $n - 1) % $count($lines)]",
    "letter": "['A','B','C','D'][($offset + $n) % 4]",
    "feedback": "($feedback != '' ? '\\n\\nA reviewer rejected your previous draft. Their feedback: ' & $feedback & "
                "'\\nWrite a new question that fixes this.' : '')",
}
judge_vars = {
    "notes": "$source",
    "question": "$q.stem & '\\nA. ' & $q.options.A & '\\nB. ' & $q.options.B & '\\nC. ' & $q.options.C & '\\nD. ' & $q.options.D",
}
judge_user = (
    "'Reference notes:\\n' & $source & '\\n\\nQuestion:\\n' & $q.stem & "
    "'\\nA. ' & $q.options.A & '\\nB. ' & $q.options.B & '\\nC. ' & $q.options.C & '\\nD. ' & $q.options.D"
)

item_states = {
    "Init": {
        "Type": "Pass",
        "Assign": {"n": "{% $states.input.n %}", "attempt": 1, "feedback": ""},
        "Next": "Generate",
    },
    "Generate": {
        "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:bedrockruntime:converse",
        "Arguments": converse_prompt("$genPrompt", gen_vars, Q_SCHEMA, "question"),
        "Retry": RETRY,
        "Assign": {"q": "{% " + text_of("$states.result") + " %}"},
        "Next": "Judge blind",
    },
    "Judge blind": {
        "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:bedrockruntime:converse",
        "Arguments": converse_prompt("$judgePrompt", judge_vars, J_SCHEMA, "verdict"),
        "Retry": RETRY,
        "Assign": {"judge": "{% " + text_of("$states.result") + " %}"},
        "Next": "Record judge metrics",
    },
    "Record judge metrics": {
        # One datum set per judge attempt. Metric failures never fail the run.
        "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:cloudwatch:putMetricData",
        "Arguments": {
            "Namespace": "${MetricNamespace}",
            "MetricData": [
                {"MetricName": "JudgeRejected", "Unit": "Count",
                 "Value": "{% ($judge.your_answer = $q.answer and $judge.single_correct and $judge.score >= 8) ? 0 : 1 %}"},
                {"MetricName": "JudgeRejected", "Unit": "Count",
                 "Dimensions": [{"Name": "GeneratorVersion", "Value": "{% $split($genPrompt, ':')[-1] %}"}],
                 "Value": "{% ($judge.your_answer = $q.answer and $judge.single_correct and $judge.score >= 8) ? 0 : 1 %}"},
                {"MetricName": "JudgeScore", "Unit": "None",
                 "Dimensions": [{"Name": "GeneratorVersion", "Value": "{% $split($genPrompt, ':')[-1] %}"}],
                 "Value": "{% $judge.score %}"},
            ],
        },
        "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "Passed?"}],
        "Next": "Passed?",
    },
    "Passed?": {
        "Type": "Choice",
        "Choices": [
            {"Condition": "{% $judge.your_answer = $q.answer and $judge.single_correct and $judge.score >= 8 %}",
             "Next": "Save question"},
            {"Condition": "{% $attempt < 3 %}", "Next": "Retry with feedback"},
        ],
        "Default": "Rejected",
    },
    "Retry with feedback": {
        "Type": "Pass",
        "Assign": {
            "attempt": "{% $attempt + 1 %}",
            "feedback": "{% ($judge.your_answer != $q.answer ? 'The reviewer solved it blind and chose ' & $judge.your_answer "
                        "& ' but your key says ' & $q.answer & ', so the question is ambiguous or the key is wrong. ' : '') "
                        "& $judge.feedback & ($judge.factual_errors != '' ? ' Factual errors: ' & $judge.factual_errors : '') %}",
        },
        "Next": "Generate",
    },
    "Save question": {
        "Type": "Task", "Resource": "arn:aws:states:::dynamodb:putItem",
        "Arguments": {
            "TableName": TABLE,
            "Item": {
                "topic": {"S": "{% $topic %}"},
                "id": {"S": "{% $uuid() %}"},
                "stem": {"S": "{% $q.stem %}"},
                "options": {"S": "{% $string($q.options) %}"},
                "answer": {"S": "{% $q.answer %}"},
                "explanation": {"S": "{% $q.explanation %}"},
                "judgeScore": {"N": "{% $string($judge.score) %}"},
                "attempts": {"N": "{% $string($attempt) %}"},
                "createdAt": {"S": "{% $now() %}"},
                "generatorPrompt": {"S": "{% $genPrompt %}"},
                "judgePrompt": {"S": "{% $judgePrompt %}"},
            },
        },
        "Output": {"status": "saved", "attempts": "{% $attempt %}", "score": "{% $judge.score %}"},
        "End": True,
    },
    "Rejected": {
        "Type": "Pass",
        "Output": {"status": "rejected", "attempts": "{% $attempt %}", "lastFeedback": "{% $judge.feedback %}"},
        "End": True,
    },
}

asl = {
    "Comment": "Practice-question generator: prompt versions from AppConfig; generator drafts, a second model judges blind, up to 3 attempts",
    "QueryLanguage": "JSONata",
    "StartAt": "Open AppConfig session",
    "States": {
        "Open AppConfig session": {
            "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:appconfigdata:startConfigurationSession",
            "Arguments": APPCONFIG,
            "Assign": {"runInput": "{% $states.input %}", "cfgToken": "{% $states.result.InitialConfigurationToken %}"},
            "Next": "Read active prompt versions",
        },
        "Read active prompt versions": {
            "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:appconfigdata:getLatestConfiguration",
            "Arguments": {"ConfigurationToken": "{% $cfgToken %}"},
            "Assign": {"promptCfg": "{% $parse($states.result.Configuration) %}"},
            "Output": "{% $runInput %}",
            "Next": "Load topic notes",
        },
        "Load topic notes": {
            "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:s3:getObject",
            "Arguments": {"Bucket": BUCKET, "Key": "{% $states.input.topic & '.txt' %}"},
            "Assign": {"topic": "{% $states.input.topic %}", "source": "{% $states.result.Body %}",
                       "topicLabel": "{% $exists($states.input.title) ? $states.input.title : $states.input.topic %}",
                       "lines": "{% $split($states.result.Body, '\\n').$trim($)[$length($) > 25] %}",
                       "offset": "{% $floor($random() * 1000) %}",
                       "genPrompt": "{% $exists($runInput.generatorPrompt) ? $runInput.generatorPrompt : $promptCfg.generatorPrompt %}",
                       "judgePrompt": "{% $exists($runInput.judgePrompt) ? $runInput.judgePrompt : $promptCfg.judgePrompt %}",
                       "qcount": "{% $exists($states.input.count) ? $min([$states.input.count, 10]) : 3 %}"},
            "Next": "Make questions",
        },
        "Make questions": {
            "Type": "Map",
            "Items": "{% [1..$qcount] %}",
            "MaxConcurrency": 3,
            "ItemSelector": {"n": "{% $states.context.Map.Item.Value %}"},
            "ItemProcessor": {"ProcessorConfig": {"Mode": "INLINE"}, "StartAt": "Init", "States": item_states},
            "Output": {"topic": "{% $topic %}", "results": "{% $states.result %}"},
            "End": True,
        },
    },
}

out = pathlib.Path(__file__).resolve().parents[1] / "statemachine" / "qgen.asl.json"
out.write_text(json.dumps(asl, indent=2, ensure_ascii=False), encoding="utf-8")
print("wrote", out)
