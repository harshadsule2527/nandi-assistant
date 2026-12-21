"""Tune Parakeet to your voice: runs inside WSL (Ubuntu, NeMo on the GPU), started by
``nandi stt train`` on Windows. Not imported by Nandi: NeMo and torch live only in WSL.

What it does:

1. Loads NVIDIA's Parakeet TDT 0.6B v2 (from the Hugging Face cache: offline) with the
   adapter version of its encoder, and adds one small LoRA-style linear adapter (about 1.6M
   weights, 0.3% of the model). Everything else stays frozen, so the model keeps what it knows
   and only learns how *you* sound.
2. Trains the adapter on your training takes, with bf16 on the GPU, scoring the held-out takes
   after every epoch (and once before training, the stock model), and keeps the epoch that
   scored best: it stops learning your takes by heart.
3. Exports the tuned model the way sherpa-onnx (and so Nandi) loads it: encoder, decoder and
   joiner as int8 ONNX, tokens.txt, and the encoder metadata sherpa-onnx reads. Checks the
   export against PyTorch on one take, so an export that lost the adapter shows as a number.

Talks to Windows through lines on stdout that start with ``@@nandi `` and a JSON event; all
else (NeMo's logging) is for the run's log file.

Usage: python train_adapter.py --train T.jsonl --val V.jsonl --work DIR --out DIR
       [--epochs N] [--batch N] [--lr X] [--adapter-dim N] [--min-free-gb X]

Phase 0 (2026-12-11) measured this setup on the laptop's RTX 3060 (6 GB): batch 4 peaks at
4.0-4.1 GB with 6 s clips, 0.3-0.9 s a step; the int8 export matches sherpa-onnx's release
exactly when the model is unchanged.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

MODEL = "nvidia/parakeet-tdt-0.6b-v2"
ADAPTER = "nandi_voice"
MARK = "@@nandi "


def emit(event: str, **data) -> None:
    print(MARK + json.dumps({"event": event, **data}), flush=True)


# -- training ---------------------------------------------------------------------------------

def load_model():
    """The stock model with the adapter version of its encoder (same weights): the stock
    ConformerEncoder takes no adapters."""
    import nemo.collections.asr as nemo_asr
    from nemo.core.classes.mixins import adapter_mixins
    from omegaconf import open_dict

    cfg = nemo_asr.models.ASRModel.from_pretrained(MODEL, return_config=True)
    info = adapter_mixins.get_registered_adapter(cfg.encoder._target_)
    if info is None:
        raise RuntimeError(f"no adapter version of {cfg.encoder._target_}")
    with open_dict(cfg):
        cfg.encoder._target_ = f"{info.adapter_class.__module__}.{info.adapter_class.__name__}"
    return nemo_asr.models.ASRModel.from_pretrained(MODEL, override_config_path=cfg,
                                                    map_location="cpu")


def dataset(ds, manifest: Path, batch: int, shuffle: bool) -> None:
    """Point the model's own dataset config ``ds`` at a manifest. Set field by field: the
    model's config also carries what it needs (sample_rate, labels...)."""
    for key, value in {"manifest_filepath": str(manifest), "batch_size": batch, "shuffle": shuffle,
                       "num_workers": 2, "pin_memory": True, "max_duration": 20,
                       "min_duration": 0.1, "is_tarred": False, "tarred_audio_filepaths": None,
                       "use_lhotse": False, "bucketing_strategy": None}.items():
        ds[key] = value


def _wer(trainer) -> float | None:
    value = trainer.callback_metrics.get("val_wer")
    return None if value is None else round(float(value), 4)


def train(args) -> object:
    import lightning.pytorch as pl
    import torch
    from lightning.pytorch.callbacks import ModelCheckpoint
    from nemo.collections.common.parts.adapter_modules import LinearAdapterConfig
    from omegaconf import open_dict

    free, total = torch.cuda.mem_get_info()
    emit("gpu", name=torch.cuda.get_device_name(0), free_gb=round(free / 2**30, 2),
         total_gb=round(total / 2**30, 2))
    if free / 2**30 < args.min_free_gb:
        raise SystemExit(f"only {free / 2**30:.1f} GB of the GPU is free (training needs about "
                         f"{args.min_free_gb:.1f} GB): something else is using it")

    model = load_model()
    model.add_adapter(name=ADAPTER, cfg=LinearAdapterConfig(in_features=model.cfg.encoder.d_model,
                                                            dim=args.adapter_dim))
    model.set_enabled_adapters(name=ADAPTER, enabled=True)
    model.freeze()
    model.unfreeze_enabled_adapters()
    emit("model", trainable=sum(p.numel() for p in model.parameters() if p.requires_grad),
         total=sum(p.numel() for p in model.parameters()))

    with open_dict(model.cfg):
        dataset(model.cfg.train_ds, args.train, args.batch, shuffle=True)
        if model.cfg.get("validation_ds") is None:
            model.cfg.validation_ds = dict(model.cfg.train_ds)
        dataset(model.cfg.validation_ds, args.val, args.batch, shuffle=False)
        model.cfg.validation_ds.sample_rate = model.cfg.train_ds.sample_rate
        model.cfg.optim.name = "adamw"
        model.cfg.optim.lr = args.lr
        model.cfg.optim.weight_decay = 0.0
        model.cfg.optim.sched = {"name": "CosineAnnealing", "warmup_ratio": 0.1, "min_lr": 1e-6}
    model.setup_training_data(model.cfg.train_ds)
    model.setup_validation_data(model.cfg.validation_ds)

    best = ModelCheckpoint(dirpath=str(args.work / "checkpoints"), filename="best",
                           monitor="val_wer", mode="min", save_top_k=1, save_weights_only=True)

    class Progress(pl.Callback):
        def __init__(self):
            self.start = time.perf_counter()

        def on_train_epoch_end(self, trainer, module):
            # After the epoch's validation and NeMo's logging of val_wer (a callback's
            # on_validation_epoch_end runs before the model logs it: one epoch late).
            loss = trainer.callback_metrics.get("train_loss")
            emit("epoch", epoch=trainer.current_epoch + 1, epochs=args.epochs, val_wer=_wer(trainer),
                 loss=None if loss is None else round(float(loss), 3),
                 secs=round(time.perf_counter() - self.start, 1),
                 peak_gb=round(torch.cuda.max_memory_allocated() / 2**30, 2))

    trainer = pl.Trainer(devices=1, accelerator="gpu", precision="bf16-mixed",
                         max_epochs=args.epochs, logger=False, enable_checkpointing=True,
                         enable_progress_bar=False, enable_model_summary=False,
                         num_sanity_val_steps=0, check_val_every_n_epoch=1, log_every_n_steps=5,
                         callbacks=[best, Progress()], default_root_dir=str(args.work))
    model.set_trainer(trainer)
    trainer.validate(model, verbose=False)
    emit("stock", val_wer=_wer(trainer))
    try:
        trainer.fit(model)
    except torch.OutOfMemoryError as exc:
        raise SystemExit(f"the GPU ran out of memory ({str(exc).splitlines()[0][:120]}); try a "
                         f"smaller batch: nandi stt train --batch {max(1, args.batch // 2)}") from exc
    if best.best_model_path:
        state = torch.load(best.best_model_path, map_location="cpu", weights_only=False)["state_dict"]
        model.load_state_dict(state)
        emit("best", val_wer=(None if best.best_model_score is None
                              else round(float(best.best_model_score), 4)),
             path=best.best_model_path)
    else:
        emit("best", val_wer=None, path="")
    model.save_adapters(str(args.out / "adapter.pt"), name=ADAPTER)
    return model


# -- export to sherpa-onnx --------------------------------------------------------------------

def write_tokens(model, path: Path) -> int:
    tok = model.tokenizer
    size = tok.vocab_size
    with path.open("w", encoding="utf-8") as f:
        for i in range(size):
            f.write(f"{tok.ids_to_tokens([i])[0]} {i}\n")
        f.write(f"<blk> {size}\n")
    return size


def add_metadata(path: Path, model, vocab_size: int) -> None:
    """The encoder metadata sherpa-onnx reads to set up a NeMo transducer."""
    import onnx

    cfg = model.cfg
    meta = {"vocab_size": vocab_size, "normalize_type": cfg.preprocessor.normalize,
            "pred_rnn_layers": cfg.decoder.prednet.pred_rnn_layers,
            "pred_hidden": cfg.decoder.prednet.pred_hidden,
            "subsampling_factor": cfg.encoder.subsampling_factor,
            "model_type": "EncDecRNNTBPEModel", "version": "2", "model_author": "NeMo",
            "url": f"https://huggingface.co/{MODEL}",
            "comment": "Parakeet TDT 0.6B v2 with an adapter tuned to Nandi's owner (nandi stt train)",
            "feat_dim": cfg.preprocessor.features}
    m = onnx.load(str(path))
    del m.metadata_props[:]
    for k, v in meta.items():
        m.metadata_props.add(key=k, value=str(v))
    onnx.save(m, str(path))


def export(model, work: Path, out: Path, check_wav: Path) -> dict:
    import numpy as np
    import onnxruntime as ort
    import soundfile as sf
    import torch
    from onnxruntime.quantization import QuantType, quantize_dynamic

    model = model.to("cpu").eval()
    fp32 = work / "fp32"
    shutil.rmtree(fp32, ignore_errors=True)
    fp32.mkdir(parents=True)
    model.encoder.export(str(fp32 / "encoder.onnx"))
    model.decoder.export(str(fp32 / "decoder.onnx"))
    model.joint.export(str(fp32 / "joiner.onnx"))
    vocab = write_tokens(model, out / "tokens.txt")
    for part in ("encoder", "decoder", "joiner"):
        quantize_dynamic(str(fp32 / f"{part}.onnx"), str(out / f"{part}.int8.onnx"),
                         weight_type=QuantType.QUInt8)
    add_metadata(out / "encoder.int8.onnx", model, vocab)

    audio, rate = sf.read(str(check_wav), dtype="float32")
    signal = torch.from_numpy(audio)[None]
    with torch.inference_mode():
        feats, feat_len = model.preprocessor(input_signal=signal, length=torch.tensor([signal.shape[1]]))
        want = model.encoder(audio_signal=feats, length=feat_len)[0].numpy()
    got = ort.InferenceSession(str(out / "encoder.int8.onnx"), providers=["CPUExecutionProvider"]).run(
        None, {"audio_signal": feats.numpy(), "length": feat_len.numpy()})[0]
    shutil.rmtree(fp32, ignore_errors=True)            # 2.4 GB, not needed once quantised
    shutil.rmtree(work / "checkpoints", ignore_errors=True)
    denom = float(np.linalg.norm(want))
    rel_diff = float(np.linalg.norm(got - want) / denom) if denom > 0 else 0.0
    return {"vocab_size": vocab, "int8_rel_diff": rel_diff,
            "mb": {p.name: round(p.stat().st_size / 2**20, 1) for p in sorted(out.glob("*.onnx"))}}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--train", type=Path, required=True)
    p.add_argument("--val", type=Path, required=True)
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--batch", type=int, default=4)
    p.add_argument("--lr", type=float, default=5e-4)
    p.add_argument("--adapter-dim", type=int, default=32)
    p.add_argument("--min-free-gb", type=float, default=4.5)
    args = p.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        model = train(args)
        emit("exporting")
        check = json.loads(args.val.read_text(encoding="utf-8").splitlines()[0])["audio_filepath"]
        emit("exported", **export(model, args.work, args.out, Path(check)))
    except SystemExit as exc:
        if isinstance(exc.code, str):
            emit("error", message=exc.code)
            sys.exit(1)
        raise
    except Exception as exc:  # noqa: BLE001 - reported to Windows, then the traceback to the log
        emit("error", message=f"{type(exc).__name__}: {exc}")
        raise
    emit("done")


if __name__ == "__main__":
    main()
