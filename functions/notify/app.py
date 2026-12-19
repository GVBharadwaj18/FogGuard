"""NotifyFn (DynamoDB stream, NOTIFY# inserts): claim, publish to SNS, mark SENT. design.md §7.5.

The claim (PENDING -> SENDING, or a SENDING claim older than 60 s) means one NOTIFY item gives one email even if the
stream delivers the record twice. If publishing fails the item goes back to PENDING and the error is raised, so the
stream retries (2 times) and then sends the record to fogmode-dlq.
"""
import os
import time

import boto3
from boto3.dynamodb.conditions import Attr

STALE_S = 60


def handler(event, context):
    table, sns = boto3.resource("dynamodb").Table(os.environ["TABLE"]), boto3.client("sns")
    sent = 0
    for rec in event["Records"]:
        if rec["eventName"] != "INSERT" or not rec["dynamodb"]["Keys"]["sk"]["S"].startswith("NOTIFY#"):
            continue
        key = {"pk": rec["dynamodb"]["Keys"]["pk"]["S"], "sk": rec["dynamodb"]["Keys"]["sk"]["S"]}
        now = int(time.time())
        try:
            item = table.update_item(
                Key=key, UpdateExpression="SET delivery_status = :s, claimed_at = :now",
                ConditionExpression=Attr("delivery_status").eq("PENDING")
                | (Attr("delivery_status").eq("SENDING") & Attr("claimed_at").lt(now - STALE_S)),
                ExpressionAttributeValues={":s": "SENDING", ":now": now}, ReturnValues="ALL_NEW")["Attributes"]
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            continue  # already sent, or another invocation is sending it
        if not item.get("email_hash"):  # registered without an email: the alert shows on the status page only
            table.update_item(Key=key, UpdateExpression="SET delivery_status = :s", ExpressionAttributeValues={":s": "NO_EMAIL"})
            continue
        try:
            sns.publish(TopicArn=os.environ["TOPIC"], Subject=item["subject"][:100], Message=item["message"],
                        MessageAttributes={"email_hash": {"DataType": "String", "StringValue": item["email_hash"]}})
        except Exception:
            table.update_item(Key=key, UpdateExpression="SET delivery_status = :p", ExpressionAttributeValues={":p": "PENDING"})
            raise
        table.update_item(Key=key, UpdateExpression="SET delivery_status = :s, sent_at = :now",
                          ExpressionAttributeValues={":s": "SENT", ":now": int(time.time())})
        sent += 1
    return {"sent": sent}
