"""Offline preflight for a future Nandi-Core adapter. Never load history or weights."""

import importlib.util
import json
import re
import sys
from pathlib import Path

from .. import privacy
from ..redact import has_secret


def _key(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def check_dataset(path: Path, excluded: list[str]) -> dict[str, int]:
    """Reject duplicate and evaluation prompts, unknown fields, secrets and implicit approval."""
    reserved = {_key(s) for s in excluded}
    seen = set()
    ids = set()
    counts = {"draft": 0, "approved": 0}
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
            if (not isinstance(row, dict) or set(row) != {"id", "user", "assistant", "status"}
                    or not all(isinstance(v, str) and v.strip() for v in row.values())
                    or row["status"] not in counts):
                raise ValueError
            key = _key(row["user"])
            if (not key or key in seen or key in reserved or row["id"] in ids
                    or has_secret(row["user"]) or has_secret(row["assistant"])):
                raise ValueError
        except ValueError:
            raise ValueError(f"Check schema, review status, duplication or sensitive data on line {index}.") from None
        seen.add(key)
        ids.add(row["id"])
        counts[row["status"]] += 1
    if not seen:
        raise ValueError("No examples to review.")
    return counts


def gpu_smoke_test(torch) -> str:
    """A tiny synthetic gradient checks CUDA forward and backward, without loading weights."""
    sample = torch.ones((16, 16), device="cuda", requires_grad=True)
    (sample @ sample).sum().backward()
    if sample.grad is None or not torch.all(sample.grad == 32).item():
        raise RuntimeError("unexpected gradient")
    free, total = torch.cuda.mem_get_info()
    return (f"CUDA gradient check passed on {torch.cuda.get_device_name(0)}. "
            f"{free // 2**20} of {total // 2**20} MiB free.")


def main(config, *, probe_gpu=False) -> int:
    if not privacy.active() or not config.get("privacy", "local_only"):
        raise privacy.PrivacyError("Model readiness checks require local-only mode.")
    from ..evals.phase1 import EVALS, cases
    from ..evals.tool_calls import load_cases

    reserved = cases(with_holdout=True) + load_cases(EVALS / "tool_calls.jsonl")
    try:
        counts = check_dataset(EVALS.parent / "training/nandi_core.jsonl",
                               [case["say"] for case in reserved])
    except (ValueError, OSError) as exc:
        print(f"Dataset check failed. {exc}")
        return 1
    print("Interpreter:", sys.executable)
    print(f"Synthetic examples: {counts['draft']} drafts, {counts['approved']} approved.")
    blockers = []
    if not counts["approved"]:
        blockers.append("No reviewed examples approved for training")
    required = ("torch", "transformers", "peft", "accelerate", "bitsandbytes")
    missing = [module for module in required if importlib.util.find_spec(module) is None]
    if missing:
        blockers.append("Missing packages: " + ", ".join(missing))
    if "torch" not in missing:
        try:
            import torch
            if not torch.cuda.is_available():
                blockers.append("CUDA unavailable in this PyTorch environment")
            elif probe_gpu:
                print(gpu_smoke_test(torch))
        except (OSError, RuntimeError, ImportError, AssertionError) as exc:
            blockers.append(f"PyTorch / GPU check failed ({type(exc).__name__})")
    base = config.root / "models/nandi-core-base"
    if not (all((base / name).is_file() for name in ("config.json", "tokenizer.json"))
            and any(base.glob("*.safetensors"))):
        blockers.append("Missing base checkpoint or tokenizer under models/nandi-core-base")
    for issue in blockers:
        print("Blocked:", issue)
    if not blockers:
        print("Basic prerequisites present. Model compatibility and GPU fit still need testing.")
    print("No downloads, training or deployment performed.")
    return int(bool(blockers))
