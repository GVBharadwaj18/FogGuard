"""Read an output of the deployed SAM stack (default stack name: fogguard)."""
import boto3

STACK = "fogguard"


def output(key, stack=STACK):
    outs = boto3.client("cloudformation").describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == key)
