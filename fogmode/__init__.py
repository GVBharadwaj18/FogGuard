"""FogGuard core: pure logic shared by the pipeline, the backtest and the Lambdas.

Only store.py talks to AWS. Decision time is always an input (`as_of`), never the system clock.
"""
