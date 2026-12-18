"""Phase 7. Assemble build/lambda/ (the code package all four functions share): fogmode/, functions/, the exported
model files and config/params.json. Run before `sam build`: python scripts/build_lambda.py
"""
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "lambda"
MODEL_FILES = ["delay_q10.json", "delay_q50.json", "delay_q90.json", "meta.json", "b1.json"]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc")
    for d in ("fogmode", "functions"):
        shutil.copytree(ROOT / d, OUT / d, ignore=skip)
    (OUT / "model").mkdir(parents=True)
    for f in MODEL_FILES:
        shutil.copy2(ROOT / "model" / f, OUT / "model" / f)
    (OUT / "config").mkdir()
    shutil.copy2(ROOT / "config" / "params.json", OUT / "config" / "params.json")
    mb = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) / 1e6
    print(f"built {OUT} ({mb:.1f} MB)")


if __name__ == "__main__":
    main()
