#!/usr/bin/env python
"""One-shot status probe of the needle-finetune studio. Prints sentinel + key log lines,
and dumps eval tables once finished."""
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
for line in open(os.path.join(here, ".env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

from submit_lightning import resolve_teamspace
from lightning_sdk import Studio

ts = resolve_teamspace(None)
s = Studio(name="needle-finetune", teamspace=ts, create_ok=True)

probe = (
    "echo STATUS=$(cat finetune.status 2>/dev/null || echo none); "
    "echo CKPTS=$(ls ckpts 2>/dev/null | tr '\\n' ' '); "
    "echo '--- log ---'; "
    "tr '\\r' '\\n' < finetune.log 2>/dev/null "
    "| grep -aE 'FINETUNE START|FINETUNE DONE|FINETUNE FAILED|HOLDOUT EVAL|Epoch [0-9]+/[0-9]+: *[0-9]+%|Base: call_f1|call_f1|Call F1|Exact match|ALL DONE|Traceback|Error' "
    "| tail -6; "
    "S=$(cat finetune.status 2>/dev/null); "
    "if [ \"$S\" = OK ] || [ \"${S#FAILED}\" != \"$S\" ]; then "
    "echo '=== EVAL TABLES ==='; for f in ckpts/*/eval.txt; do echo \"# $f\"; cat \"$f\"; done; fi"
)
print(s.run(probe))
