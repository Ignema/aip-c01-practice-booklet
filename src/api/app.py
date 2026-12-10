"""HTTP API backend for the practice-question generator.

Routes (all behind the Cognito JWT authorizer):
  GET    /topics                        -> topic list (read from topics.json in the source bucket)
  GET    /questions?topic=<t>           -> saved questions for a topic
  POST   /generate {topic,count}        -> starts a Step Functions execution, returns its id
  GET    /status?id=<id>                -> execution status
  GET    /progress?topic=<t>            -> caller's answer history for a topic
  POST   /progress {topic,id,correct}   -> record one answer
  DELETE /progress[?topic=<t>]          -> reset one topic, or everything when no topic

Progress is keyed by the caller's verified JWT `sub`, never by anything in the request.
"""
import json
import os
import re
import time
import uuid
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key

TABLE = os.environ["TABLE_NAME"]
PROGRESS_TABLE = os.environ["PROGRESS_TABLE"]
SOURCE_BUCKET = os.environ["SOURCE_BUCKET"]
STATE_MACHINE_ARN = os.environ["STATE_MACHINE_ARN"]
MAX_COUNT = int(os.environ.get("MAX_COUNT", "5"))

ddb = boto3.resource("dynamodb")
table = ddb.Table(TABLE)
progress = ddb.Table(PROGRESS_TABLE)
s3 = boto3.client("s3")
sfn = boto3.client("stepfunctions")
EXEC_PREFIX = STATE_MACHINE_ARN.replace(":stateMachine:", ":execution:") + ":"
QID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

_topics = {"at": 0, "list": [], "titles": {}}


def topics():
    """topics.json: [{"id": "guardrails", "title": "Guardrails", "group": "Cheat sheet"}, ...] (cached 5 min)."""
    if time.time() - _topics["at"] > 300:
        body = s3.get_object(Bucket=SOURCE_BUCKET, Key="topics.json")["Body"].read()
        lst = [t for t in json.loads(body) if re.fullmatch(r"[a-z0-9-]{1,40}", t.get("id", ""))]
        _topics.update(at=time.time(), list=lst, titles={t["id"]: t.get("title", t["id"]) for t in lst})
    return _topics


def _resp(status, body):
    def default(o):
        if isinstance(o, Decimal):
            return int(o) if o == o.to_integral_value() else float(o)
        raise TypeError
    return {"statusCode": status, "headers": {"content-type": "application/json"},
            "body": json.dumps(body, default=default, ensure_ascii=False)}


def _claims(event):
    return event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})


def _sub(event):
    return _claims(event)["sub"]


def _username(event):
    c = _claims(event)
    return re.sub(r"[^A-Za-z0-9_-]", "", c.get("username") or c.get("cognito:username") or "user")[:20]


def _progress_items(user, topic=None):
    cond = Key("user").eq(user)
    if topic:
        cond = cond & Key("qkey").begins_with(topic + "#")
    kwargs = {"KeyConditionExpression": cond}
    while True:
        page = progress.query(**kwargs)
        yield from page["Items"]
        if "LastEvaluatedKey" not in page:
            return
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def lambda_handler(event, context):
    route = event.get("routeKey", "")
    qs = event.get("queryStringParameters") or {}
    t = topics()

    if route == "GET /topics":
        return _resp(200, t["list"])

    if route == "GET /questions":
        topic = qs.get("topic", "")
        if topic not in t["titles"]:
            return _resp(400, {"error": "unknown topic"})
        items, kwargs = [], {"KeyConditionExpression": Key("topic").eq(topic)}
        while True:
            page = table.query(**kwargs)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        for i in items:
            i["options"] = json.loads(i["options"])
        items.sort(key=lambda i: i.get("createdAt", ""), reverse=True)
        return _resp(200, items)

    if route == "POST /generate":
        try:
            body = json.loads(event.get("body") or "{}")
            topic, count = body.get("topic"), int(body.get("count", 3))
        except (ValueError, TypeError):
            return _resp(400, {"error": "invalid body"})
        if topic not in t["titles"] or not 1 <= count <= MAX_COUNT:
            return _resp(400, {"error": f"topic must be one of the list and count 1-{MAX_COUNT}"})
        name = f"{_username(event)}-{uuid.uuid4().hex[:12]}"
        sfn.start_execution(stateMachineArn=STATE_MACHINE_ARN, name=name,
                            input=json.dumps({"topic": topic, "title": t["titles"][topic], "count": count}, ensure_ascii=False))
        return _resp(202, {"id": name})

    if route == "GET /status":
        exec_id = qs.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", exec_id):
            return _resp(400, {"error": "invalid id"})
        d = sfn.describe_execution(executionArn=EXEC_PREFIX + exec_id)
        out = json.loads(d["output"]) if d.get("output") else None
        return _resp(200, {"status": d["status"], "output": out})

    if route == "GET /progress":
        topic = qs.get("topic", "")
        if topic not in t["titles"]:
            return _resp(400, {"error": "unknown topic"})
        hist = {i["qkey"].split("#", 1)[1]: {"seen": i["seen"], "wrong": i["wrong"]}
                for i in _progress_items(_sub(event), topic)}
        return _resp(200, hist)

    if route == "POST /progress":
        try:
            body = json.loads(event.get("body") or "{}")
        except ValueError:
            return _resp(400, {"error": "invalid body"})
        topic, qid, correct = body.get("topic"), str(body.get("id", "")), body.get("correct")
        if topic not in t["titles"] or not QID.fullmatch(qid) or not isinstance(correct, bool):
            return _resp(400, {"error": "need topic, question id and correct (true/false)"})
        progress.update_item(
            Key={"user": _sub(event), "qkey": f"{topic}#{qid}"},
            UpdateExpression="ADD seen :one SET wrong = :w, updatedAt = :t",
            ExpressionAttributeValues={":one": 1, ":w": not correct, ":t": event["requestContext"].get("time", "")},
        )
        return _resp(200, {"ok": True})

    if route == "DELETE /progress":
        topic = qs.get("topic")
        if topic is not None and topic not in t["titles"]:
            return _resp(400, {"error": "unknown topic"})
        user, n = _sub(event), 0
        with progress.batch_writer() as bw:
            for i in _progress_items(user, topic):
                bw.delete_item(Key={"user": user, "qkey": i["qkey"]})
                n += 1
        return _resp(200, {"deleted": n})

    return _resp(404, {"error": "not found"})
