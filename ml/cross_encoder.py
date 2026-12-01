"""Experiment: a small cross-encoder that reads the black and the white card together.

    python -m ml.cross_encoder --benchmark-steps 10     # how long would it take? trains nothing
    python -m ml.cross_encoder --train-layers 4 --epochs 3 --max-hours 10

The pipeline's models embed each card on its own with a frozen encoder, which can't learn why a pair is funny.
Here multilingual-e5-small reads both cards as one input and its top layers are trained on the picks:

    score = popwhite score (frozen) + head(encoder(black, white))

The head starts at zero, so training starts exactly at popwhite (the champion's structure, trained on the same
data) and a gain can only come from the pair. Data, split and metrics are the cycle's (variant A: no game with
a computer player in any split); training picks use leave-one-out popularity. Training stops early on the
validation log loss and keeps the best weights (the untrained start counts, so "no gain" ends as popwhite).

The test picks are scored once, at the end: against popwhite, and against the same model with the black cards
shuffled between picks. A model that uses the black card must get worse when shuffled.

It runs on the live server: idle CPU only, first in line for the kernel's out-of-memory killer, and --max-hours
ends training (the final scoring still runs). Progress goes to MLflow, experiment "pick-model-experiments".
"""
from __future__ import annotations

import argparse
import math
import resource
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from ml import DATA_DIR, evaluate, features, lower_priority, train
from ml import experiments as ex
from ml.evaluate import HAND_SIZE, Example

WEIGHTS_DIR = DATA_DIR / "cross-encoder"
THREADS = 1  # main() sets --threads; the pipeline's own training stays on one (train._torch)


def _torch():
    import torch
    torch.set_num_threads(THREADS)
    return torch


@dataclass(frozen=True)
class Settings:
    encoder: str = "e5"
    text_format: str = "pair"     # "pair": black and white as two segments; "filled": the answer in the blank
    train_layers: int = 4         # the encoder's top layers to train; the rest and the word embeddings are frozen
    epochs: int = 3
    batch_picks: int = 8          # a pick is a hand of ten pairs
    lr: float = 2e-5
    head_lr: float = 1e-3
    weight_decay: float = 0.01
    warmup: float = 0.1           # share of all steps
    evals_per_epoch: int = 2
    patience: int = 2             # evaluations without a better validation log loss
    max_len: int = 96
    train_sample: int = 300       # training picks scored at each evaluation, to see overfitting
    threads: int = 3
    max_hours: float = 10.0
    seed: int = 0


def prefer_me_for_oom() -> None:
    """If memory runs out, the kernel should kill this process, not the game."""
    try:
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:  # pragma: no cover - not Linux
        pass


def load_encoder(settings: Settings):
    """(tokenizer, encoder) at the pipeline's pinned revision."""
    from transformers import AutoModel, AutoTokenizer
    spec = features.EMBEDDING_MODELS[settings.encoder]
    return (AutoTokenizer.from_pretrained(spec.hf_id, revision=spec.revision),
            AutoModel.from_pretrained(spec.hf_id, revision=spec.revision, add_pooling_layer=False))


def build_model(encoder, train_layers: int):
    """Encoder + mean pooling + a linear head that starts at zero. Only the top layers and the head train."""
    torch = _torch()
    layers = encoder.encoder.layer
    if not 1 <= train_layers <= len(layers):
        raise ValueError(f"train_layers must be 1-{len(layers)}")
    for p in encoder.parameters():
        p.requires_grad_(False)
    for layer in layers[len(layers) - train_layers:]:
        for p in layer.parameters():
            p.requires_grad_(True)

    class CrossEncoder(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.encoder = encoder
            self.head = torch.nn.Linear(encoder.config.hidden_size, 1)
            torch.nn.init.zeros_(self.head.weight)
            torch.nn.init.zeros_(self.head.bias)

        def forward(self, ids, mask):
            hidden = self.encoder(input_ids=ids, attention_mask=mask).last_hidden_state
            weights = mask.unsqueeze(-1).to(hidden.dtype)
            return self.head((hidden * weights).sum(1) / weights.sum(1)).squeeze(-1)

    return CrossEncoder()


class Pairs:
    """Token IDs per (black, white) pair, made on first use."""

    def __init__(self, tokenizer, texts: dict[int, str], settings: Settings) -> None:
        self.tokenizer, self.texts, self.settings = tokenizer, texts, settings
        self._ids: dict[tuple[int, int], list[int]] = {}

    def add(self, pairs: Sequence[tuple[int, int]]) -> None:
        new = sorted(set(pairs) - self._ids.keys())
        if not new:
            return
        black, white = [self.texts[b] for b, _ in new], [self.texts[w] for _, w in new]
        options = {"truncation": True, "max_length": self.settings.max_len}
        if self.settings.text_format == "filled":
            encoded = self.tokenizer([ex.fill_blank(b, w) for b, w in zip(black, white, strict=True)], **options)
        else:
            encoded = self.tokenizer(black, white, **options)
        self._ids.update(zip(new, encoded["input_ids"], strict=True))

    def length(self, pair: tuple[int, int]) -> int:
        return len(self._ids[pair])

    def batch(self, pairs: Sequence[tuple[int, int]]):
        """(ids, mask), padded to the longest pair."""
        torch = _torch()
        rows = [self._ids[p] for p in pairs]
        ids = torch.full((len(rows), max(map(len, rows))), self.tokenizer.pad_token_id, dtype=torch.long)
        mask = torch.zeros_like(ids)
        for i, row in enumerate(rows):
            ids[i, :len(row)] = torch.tensor(row)
            mask[i, :len(row)] = 1
        return ids, mask


def hand_pairs(examples: Sequence[Example], blacks: Sequence[int] | None = None) -> list[tuple[int, int]]:
    """(black, white) per hand card, pick after pick; blacks replaces the picks' black cards (shuffle test)."""
    blacks = [e.black for e in examples] if blacks is None else blacks
    return [(b, card) for e, b in zip(examples, blacks, strict=True) for card in e.hand]


def shuffled_blacks(examples: Sequence[Example], seed: int = 0) -> list[int]:
    """Another pick's black card for each pick (the hands stay as they are)."""
    order = np.random.default_rng(seed).permutation(len(examples))
    return [examples[i].black for i in order]


def pair_scores(model, pairs: Pairs, wanted: Sequence[tuple[int, int]], batch_size: int = 100) -> np.ndarray:
    """(n picks, hand) scores for hand_pairs() output. Each pair is scored once, similar lengths together."""
    torch = _torch()
    pairs.add(wanted)
    unique = sorted(set(wanted), key=pairs.length)
    out: dict[tuple[int, int], float] = {}
    model.eval()
    with torch.no_grad():
        for start in range(0, len(unique), batch_size):
            part = unique[start:start + batch_size]
            out.update(zip(part, model(*pairs.batch(part)).tolist(), strict=True))
    return np.array([out[p] for p in wanted]).reshape(-1, HAND_SIZE)


def log_probs(scores: np.ndarray) -> np.ndarray:
    top = scores.max(axis=1, keepdims=True)
    return scores - top - np.log(np.exp(scores - top).sum(axis=1, keepdims=True))


def score_metrics(scores: np.ndarray, targets: np.ndarray) -> dict[str, float]:
    return evaluate.metrics(np.exp(log_probs(scores)), targets)


def fit(model, pairs: Pairs, splits: dict[str, list[Example]], base: dict[str, np.ndarray], settings: Settings,
        report: Callable[[int, dict[str, float]], None] = lambda step, metrics: None,
        save: Callable[[dict], None] = lambda state: None, max_steps: int | None = None) -> dict:
    """Train on splits["train"] with early stopping on splits["val"]; the model ends at its best evaluation
    (step 0, i.e. popwhite, counts). Returns {"best_step", "steps", "stopped", "seconds_per_step"}."""
    torch = _torch()
    torch.manual_seed(settings.seed)
    rng = np.random.default_rng(settings.seed)
    train_set, val = splits["train"], splits["val"]
    pairs.add(hand_pairs(train_set))
    body = [p for p in model.encoder.parameters() if p.requires_grad]
    optimiser = torch.optim.AdamW([{"params": body, "lr": settings.lr},
                                   {"params": model.head.parameters(), "lr": settings.head_lr}],
                                  weight_decay=settings.weight_decay)
    per_epoch = math.ceil(len(train_set) / settings.batch_picks)
    total = per_epoch * settings.epochs
    warmup = max(1, round(total * settings.warmup))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser, lambda s: min((s + 1) / warmup, max(0.0, (total - s) / max(1, total - warmup))))
    eval_every = max(1, per_epoch // settings.evals_per_epoch)
    sample = rng.permutation(len(train_set))[:settings.train_sample]
    targets = {"train": np.array([e.target for e in train_set]), "val": np.array([e.target for e in val])}
    trained = {k for k, p in model.named_parameters() if p.requires_grad}

    def state() -> dict:
        return {k: v.detach().clone() for k, v in model.state_dict().items() if k in trained}

    def check(step: int, losses: list[float]) -> float:
        val_scores = score_metrics(base["val"] + pair_scores(model, pairs, hand_pairs(val)), targets["val"])
        fitted = score_metrics(base["train"][sample] + pair_scores(model, pairs, hand_pairs([train_set[i] for i in sample])),
                               targets["train"][sample])
        metrics = {"val_log_loss": val_scores["log_loss"], "val_mrr": val_scores["mrr"],
                   "train_sample_log_loss": fitted["log_loss"], "train_sample_mrr": fitted["mrr"]}
        if losses:
            metrics["running_train_loss"] = float(np.mean(losses))
        report(step, metrics)
        return val_scores["log_loss"]

    started, train_seconds = time.monotonic(), 0.0
    best_loss, best_state, best_step, bad = check(0, []), state(), 0, 0
    step, losses, stopped = 0, [], "all epochs done"
    for _ in range(settings.epochs):
        order = rng.permutation(len(train_set))
        for start in range(0, len(order), settings.batch_picks):
            tick = time.monotonic()
            index = order[start:start + settings.batch_picks]
            model.train()
            scores = model(*pairs.batch(hand_pairs([train_set[i] for i in index]))).reshape(-1, HAND_SIZE)
            scores = scores + torch.from_numpy(base["train"][index]).to(scores.dtype)
            loss = torch.nn.functional.cross_entropy(scores, torch.from_numpy(targets["train"][index]))
            optimiser.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_([*body, *model.head.parameters()], 1.0)
            optimiser.step()
            schedule.step()
            losses.append(loss.item())
            step += 1
            train_seconds += time.monotonic() - tick
            late = time.monotonic() - started > settings.max_hours * 3600
            last = step == max_steps or late
            if last or step % eval_every == 0 or step == total:
                val_loss = check(step, losses)
                losses = []
                if val_loss < best_loss - 1e-5:
                    best_loss, best_state, best_step, bad = val_loss, state(), step, 0
                    save(best_state)
                else:
                    bad += 1
                if last or bad >= settings.patience:
                    stopped = ("time limit" if late else "step limit" if last else "early stopping")
                    break
        else:
            continue
        break
    model.load_state_dict(best_state, strict=False)
    model.eval()
    return {"best_step": best_step, "steps": step, "stopped": stopped, "seconds_per_step": train_seconds / step}


def popwhite_scores(data: ex.Data, embedding: str) -> dict[str, np.ndarray]:
    """The champion's structure trained on this snapshot: its (n, hand) scores per split."""
    torch = train._torch()
    inputs, targets = data.tensors(embedding)
    tensors = {s: (inputs[s][0], targets[s]) for s in evaluate.SPLITS}
    _, pop = train.popularity_inputs(data.splits, data.texts, {s: (*tensors[s], None) for s in evaluate.SPLITS})
    model, _, _ = train.fit_popwhite(pop["train"], pop["val"], inputs["train"][0].shape[-1], train.CONFIGS["popwhite"])
    with torch.no_grad():
        return {s: model(pop[s][0]).numpy().astype(np.float64) for s in evaluate.SPLITS}


def final_scores(model, pairs: Pairs, test: list[Example], base: np.ndarray) -> dict[str, dict[str, float]]:
    """The test picks: the model, popwhite, and the model with shuffled black cards, with paired bootstraps."""
    targets, games = np.array([e.target for e in test]), [e.game_id for e in test]
    scores = {"test": base + pair_scores(model, pairs, hand_pairs(test)), "test_popwhite": base,
              "test_shuffled_black": base + pair_scores(model, pairs, hand_pairs(test, shuffled_blacks(test)))}
    ranks = {k: evaluate.reciprocal_ranks(np.exp(log_probs(v)), targets) for k, v in scores.items()}
    likelihood = {k: log_probs(v)[np.arange(len(targets)), targets] for k, v in scores.items()}
    out = {k: score_metrics(v, targets) for k, v in scores.items()}
    for name, other in (("vs_popwhite", "test_popwhite"), ("vs_shuffled", "test_shuffled_black")):
        out[f"test_mrr_{name}"] = evaluate.paired_bootstrap(ranks[other], ranks["test"], games)
        out[f"test_log_loss_gain_{name}"] = evaluate.paired_bootstrap(likelihood[other], likelihood["test"], games)
    return out


def main(argv: list[str] | None = None) -> int:
    global THREADS
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", type=Path, default=None, help="snapshot folder (default: the latest)")
    parser.add_argument("--benchmark-steps", type=int, default=0, help="time this many training steps, then stop")
    defaults = Settings()
    for name, value in asdict(defaults).items():
        choices = {"text_format": ("pair", "filled"), "encoder": ("e5", "minilm")}.get(name)
        parser.add_argument(f"--{name.replace('_', '-')}", type=type(value), default=value, choices=choices)
    args = parser.parse_args(argv)
    settings = Settings(**{k: getattr(args, k) for k in asdict(defaults)})
    print("CPU priority:", lower_priority(), flush=True)
    prefer_me_for_oom()
    THREADS = settings.threads

    import mlflow
    data = ex.load(args.snapshot)
    bots = evaluate.bot_games(data.tables)
    if any(e.game_id in bots for s in evaluate.SPLITS for e in data.splits[s]):
        raise ValueError("a game with a computer player is in the data")
    base = popwhite_scores(data, settings.encoder)
    tokenizer, encoder = load_encoder(settings)
    model = build_model(encoder, settings.train_layers)
    pairs = Pairs(tokenizer, data.texts, settings)
    sizes = {"parameters": sum(p.numel() for p in model.parameters()),
             "trained_parameters": sum(p.numel() for p in model.parameters() if p.requires_grad)}
    name = "cross-encoder timing" if args.benchmark_steps else "cross-encoder"
    mlflow.set_experiment(ex.EXPERIMENT)
    with mlflow.start_run(run_name=f"{name} {settings.text_format} top{settings.train_layers} {data.snapshot.name}") as run:
        mlflow.set_tags({"kind": "experiment", "notebook": "ml/cross_encoder.py", "snapshot": data.snapshot.name,
                         "snapshot_hash": data.manifest["content_hash"], "git_commit": ex.git_commit() or "unknown"})
        mlflow.log_params({**data.sizes(), **asdict(settings), **sizes, "model_type": "popwhite-frozen-plus-cross-encoder",
                           "data_variant": "A (no games with a computer player)"})
        mlflow.log_artifact(__file__)
        if args.benchmark_steps:
            splits = {"train": data.splits["train"], "val": data.splits["val"][:20]}
            out = fit(model, pairs, splits, {"train": base["train"], "val": base["val"][:20]}, settings,
                      max_steps=args.benchmark_steps)
            hours = out["seconds_per_step"] * math.ceil(len(splits["train"]) / settings.batch_picks) / 3600
            tick = time.monotonic()
            scored = hand_pairs(data.splits["val"][:100])
            pair_scores(model, pairs, scored)
            per_pair = (time.monotonic() - tick) / len(set(scored))
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
            timing = {"seconds_per_step": out["seconds_per_step"], "hours_per_epoch": hours,
                      "seconds_per_scored_pair": per_pair, "peak_memory_mb": peak}
            mlflow.log_metrics(timing)
            print({k: round(v, 4) for k, v in timing.items()}, flush=True)
            return 0

        def report(step: int, metrics: dict[str, float]) -> None:
            mlflow.log_metrics(metrics, step=step)
            print(time.strftime("%H:%M"), step, {k: round(v, 4) for k, v in metrics.items()}, flush=True)

        def save(state: dict) -> None:
            WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
            _torch().save(state, WEIGHTS_DIR / f"{run.info.run_id}.pt")

        outcome = fit(model, pairs, data.splits, base, settings, report, save)
        mlflow.log_metrics({"best_step": outcome["best_step"], "steps": outcome["steps"],
                            "seconds_per_step": outcome["seconds_per_step"],
                            "peak_memory_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024})
        mlflow.set_tag("stopped", outcome["stopped"])
        print(outcome, flush=True)
        for group, metrics in final_scores(model, pairs, data.splits["test"], base["test"]).items():
            mlflow.log_metrics({f"{group}_{k}": v for k, v in metrics.items()})
            print(group, {k: round(v, 4) for k, v in metrics.items()}, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
