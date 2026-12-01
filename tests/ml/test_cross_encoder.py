"""ml/cross_encoder.py with a tiny random encoder and a stand-in tokenizer: no download."""
from __future__ import annotations

import numpy as np
import pytest

from ml import cross_encoder as ce
from ml.evaluate import HAND_SIZE, Example

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

TEXTS = {i: f"card {i}" for i in range(40)}
SETTINGS = ce.Settings(train_layers=1, epochs=30, batch_picks=4, lr=3e-3, head_lr=1e-2, warmup=0.01, patience=100,
                       evals_per_epoch=1, train_sample=8)


class Tokenizer:
    """One token per word or card number; the black card first."""
    pad_token_id = 0

    def __call__(self, first, second=None, **options):
        second = second or [""] * len(first)
        return {"input_ids": [[1, *(2 + int(w) if w.isdigit() else 60 for w in f"{a} {b}".split())]
                              for a, b in zip(first, second, strict=True)]}


def encoder():
    torch.manual_seed(0)
    config = transformers.BertConfig(vocab_size=70, hidden_size=16, num_hidden_layers=2, num_attention_heads=2,
                                     intermediate_size=32, max_position_embeddings=32, hidden_dropout_prob=0.0,
                                     attention_probs_dropout_prob=0.0)
    return transformers.BertModel(config, add_pooling_layer=False)


def examples(n: int, seed: int, first_game: int = 0) -> list[Example]:
    rng = np.random.default_rng(seed)
    return [Example(first_game + i // 4, i % 4, 0, int(rng.integers(0, 5)),
                    tuple(int(c) for c in 10 + rng.choice(30, HAND_SIZE, replace=False)), int(rng.integers(HAND_SIZE)))
            for i in range(n)]


def setup(train_set, val):
    model = ce.build_model(encoder(), SETTINGS.train_layers)
    pairs = ce.Pairs(Tokenizer(), TEXTS, SETTINGS)
    base = {"train": np.zeros((len(train_set), HAND_SIZE)), "val": np.zeros((len(val), HAND_SIZE))}
    return model, pairs, {"train": train_set, "val": val}, base


def test_starts_at_popwhite_and_only_the_top_layer_and_head_train():
    train_set = examples(16, seed=1)
    model, pairs, splits, base = setup(train_set, train_set)  # validating on the training picks: it can memorise
    assert np.all(ce.pair_scores(model, pairs, ce.hand_pairs(train_set)) == 0), "before training: popwhite itself"
    before = {k: v.clone() for k, v in model.state_dict().items()}
    history = []
    out = ce.fit(model, pairs, splits, base, SETTINGS, lambda step, m: history.append((step, m["val_log_loss"])))
    assert history[0][0] == 0 and history[0][1] == pytest.approx(np.log(HAND_SIZE))
    assert min(loss for _, loss in history) < 0.9 * history[0][1], "it learns"
    assert out["best_step"] > 0
    changed = {k for k, v in model.state_dict().items() if not torch.equal(v, before[k])}
    assert changed and all(k.startswith(("encoder.encoder.layer.1.", "head.")) for k in changed)
    final = ce.score_metrics(ce.pair_scores(model, pairs, ce.hand_pairs(train_set)),
                             np.array([e.target for e in train_set]))
    assert final["log_loss"] == pytest.approx(min(loss for _, loss in history), abs=1e-4), "the best weights are kept"


def test_without_a_gain_it_ends_exactly_at_popwhite(monkeypatch):
    train_set, val = examples(8, seed=1), examples(8, seed=2, first_game=10)
    model, pairs, splits, base = setup(train_set, val)
    losses = iter([1.0, 2.0, 3.0])
    real = ce.score_metrics
    monkeypatch.setattr(ce, "score_metrics", lambda scores, targets: real(scores, targets) | (
        {"log_loss": next(losses)} if targets.tolist() == [e.target for e in val] else {}))
    out = ce.fit(model, pairs, splits, base, ce.Settings(**{**ce.asdict(SETTINGS), "patience": 2}))
    assert out["best_step"] == 0 and out["stopped"] == "early stopping"
    assert np.all(ce.pair_scores(model, pairs, ce.hand_pairs(val)) == 0)


def test_step_and_time_limits_stop_training():
    train_set = examples(16, seed=1)
    out = ce.fit(*setup(train_set, train_set), SETTINGS, max_steps=3)
    assert out["steps"] == 3 and out["stopped"] == "step limit"
    out = ce.fit(*setup(train_set, train_set), ce.Settings(**{**ce.asdict(SETTINGS), "max_hours": 0.0}))
    assert out["steps"] == 1 and out["stopped"] == "time limit"


def test_padding_does_not_change_a_score_and_repeats_are_scored_once():
    model = ce.build_model(encoder(), 1)
    torch.nn.init.ones_(model.head.weight)
    pairs = ce.Pairs(Tokenizer(), {**TEXTS, 39: "card 39 with many more words"}, SETTINGS)
    hand = [(1, c) for c in range(10, 10 + HAND_SIZE - 1)] + [(1, 39)]
    together = ce.pair_scores(model, pairs, hand + hand)
    alone = ce.pair_scores(model, pairs, hand, batch_size=1)
    assert together.shape == (2, HAND_SIZE)
    assert together[0] == pytest.approx(together[1]) and together[0] == pytest.approx(alone[0], abs=1e-5)


def test_shuffling_moves_black_cards_only_and_final_scores_compare_three_models():
    test = examples(40, seed=3)
    blacks = ce.shuffled_blacks(test)
    assert sorted(blacks) == sorted(e.black for e in test) and blacks != [e.black for e in test]
    assert [w for _, w in ce.hand_pairs(test, blacks)] == [w for _, w in ce.hand_pairs(test)]
    model, pairs = ce.build_model(encoder(), 1), ce.Pairs(Tokenizer(), TEXTS, SETTINGS)
    out = ce.final_scores(model, pairs, test, np.random.default_rng(0).normal(size=(40, HAND_SIZE)))
    assert out["test"] == out["test_popwhite"] == out["test_shuffled_black"], "an untrained model is popwhite"
    assert out["test_mrr_vs_popwhite"]["delta"] == out["test_log_loss_gain_vs_shuffled"]["delta"] == 0


def test_filled_format_puts_the_answer_in_the_blank():
    seen = []

    class Recording(Tokenizer):
        def __call__(self, first, second=None, **options):
            seen.append((first, second))
            return super().__call__(first, second)
    settings = ce.Settings(text_format="filled")
    ce.Pairs(Recording(), {1: "Mi ragad? ____.", 2: "A méz."}, settings).add([(1, 2)])
    assert seen == [(["Mi ragad? A méz."], None)]


def test_build_model_rejects_impossible_layer_counts():
    with pytest.raises(ValueError, match="1-2"):
        ce.build_model(encoder(), 3)
