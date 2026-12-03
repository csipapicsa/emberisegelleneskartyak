"""ml/pair_signal.py: finds a planted black x white effect, and stays quiet when only card quality matters."""
from __future__ import annotations

import numpy as np
import pytest

from ml.evaluate import HAND_SIZE, Example
from ml.pair_signal import leave_game_out_probs, repeated_pair_signal


def simulate(pair_sd: float, games: int = 120, rounds: int = 8, players: int = 3, seed: int = 1) -> list[Example]:
    """Players choose by card quality (always there) plus a pair effect of the given size (on the logit)."""
    rng = np.random.default_rng(seed)
    n_black, n_white = 20, 60
    quality = rng.normal(0, 0.7, n_white)
    pair = rng.normal(0, 1, (n_black, n_white)) * pair_sd
    out = []
    for game in range(games):
        for round_no, black in enumerate(rng.choice(n_black, rounds, replace=False)):
            for seat in range(players):
                hand = rng.choice(n_white, HAND_SIZE, replace=False)
                logits = quality[hand] + pair[black, hand]
                p = np.exp(logits) / np.exp(logits).sum()
                out.append(Example(game, round_no, seat, int(black), tuple(int(c) for c in hand),
                                   int(rng.choice(HAND_SIZE, p=p))))
    return out


def test_finds_a_planted_pair_effect():
    examples = simulate(pair_sd=1.0)
    out = repeated_pair_signal(examples, leave_game_out_probs(examples), permutations=100)
    assert out["z"] > 4 and out["p_value"] < 0.02 and out["effect_sd"] > 0.03


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_card_quality_alone_is_no_pair_effect(seed):
    """Even with a useless popularity estimate (every card 1 in 10) the main effect cancels out."""
    examples = simulate(pair_sd=0.0, seed=seed)
    for probs in (leave_game_out_probs(examples), np.full((len(examples), HAND_SIZE), 1 / HAND_SIZE)):
        out = repeated_pair_signal(examples, probs, permutations=100)
        assert abs(out["z"]) < 3.5


def test_games_are_left_out_and_strata_keep_black_cards_apart():
    hand = tuple(range(HAND_SIZE))
    examples = [Example(1, 1, 0, 100, hand, 3), Example(2, 1, 0, 100, hand, 4)]
    probs = leave_game_out_probs(examples, strength=10)
    assert probs.sum(axis=1) == pytest.approx([1, 1])
    assert probs[0].argmax() == 4 and probs[1].argmax() == 3, "each game's own pick doesn't count"

    examples = simulate(pair_sd=1.0, games=30)
    probs = leave_game_out_probs(examples)
    # One stratum per round's game: black cards can only move inside their own game.
    out = repeated_pair_signal(examples, probs, strata={g: g for g in range(30)}, permutations=20)
    assert out["same_black_pairs"] > 0 and 0 < out["p_value"] <= 1


def test_min_days_apart_drops_games_close_in_time():
    examples = simulate(pair_sd=1.0, games=20)
    probs = leave_game_out_probs(examples)
    days = {g: g // 10 for g in range(20)}  # two evenings of ten games
    both = repeated_pair_signal(examples, probs, permutations=5, days=days)
    apart = repeated_pair_signal(examples, probs, permutations=5, days=days, min_days_apart=1)
    assert 0 < apart["same_black_pairs"] < both["same_black_pairs"]
    with pytest.raises(ValueError, match="no repeated"):
        repeated_pair_signal(examples, probs, permutations=5, days=days, min_days_apart=2)


def test_without_repeated_pairs_it_says_so():
    hand = tuple(range(HAND_SIZE))
    examples = [Example(1, 1, 0, 100, hand, 3), Example(2, 1, 0, 101, hand, 4)]
    with pytest.raises(ValueError, match="no repeated"):
        repeated_pair_signal(examples, leave_game_out_probs(examples))
