#!/usr/bin/env python
"""Compare base vs finetuned needle checkpoints on a held-out test set (needle format).

Uses needle's own benchmark_tool_calls so the metrics match needle's methodology
(JSON parse rate, name F1, call F1, exact match, arg accuracy, param hallucination/miss).
Runs ON the Lightning GPU studio (needle + jax already installed there).
"""
import argparse
import json

from needle.model.run import load_checkpoint
from needle.model.architecture import SimpleAttentionNetwork
from needle.dataset.tokenizer import get_tokenizer, DEFAULT_MAX_ENC_LEN, DEFAULT_MAX_GEN_LEN
from needle.training.eval import benchmark_tool_calls

KEYS = ["json_parse_rate", "name_f1", "call_f1", "exact_match",
        "args_acc", "value_acc", "param_haluc", "param_miss"]


def load_examples(path):
    return [json.loads(l) for l in open(path) if l.strip()]


def evaluate(ckpt, examples, tok):
    params, config = load_checkpoint(ckpt)
    model = SimpleAttentionNetwork(config)
    return benchmark_tool_calls(
        model, params, tok,
        num_samples=len(examples),
        max_gen_len=min(DEFAULT_MAX_GEN_LEN, 512),
        max_enc_len=DEFAULT_MAX_ENC_LEN,
        constrained=True,
        ds=examples,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="Base checkpoint path")
    ap.add_argument("--finetuned", required=True, help="Finetuned checkpoint path")
    ap.add_argument("--data", required=True, help="Held-out test JSONL (needle format)")
    ap.add_argument("--label", default="")
    a = ap.parse_args()

    tok = get_tokenizer()
    ex = load_examples(a.data)
    print(f"\n### HOLDOUT EVAL [{a.label}] — {len(ex)} unseen examples")

    print("  evaluating BASE ...")
    b = evaluate(a.base, ex, tok)
    print("  evaluating FINETUNED ...")
    f = evaluate(a.finetuned, ex, tok)

    print(f"\n  {'metric':<16}{'base':>10}{'finetuned':>12}{'Δ':>10}")
    print("  " + "-" * 48)
    for k in KEYS:
        bv, fv = b.get(k, 0.0), f.get(k, 0.0)
        print(f"  {k:<16}{bv:>10.1%}{fv:>12.1%}{(fv - bv):>+10.1%}")

    print("\nRESULT_JSON " + json.dumps({
        "label": a.label, "n": len(ex),
        "base": {k: b.get(k) for k in KEYS},
        "finetuned": {k: f.get(k) for k in KEYS},
    }))


if __name__ == "__main__":
    main()
