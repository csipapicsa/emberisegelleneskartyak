"""Does the black card change which white cards people play? A test on the picks themselves, with no model.

When a (black, white) pair comes up in two different games, take the residual of each: was the white card
played (1 or 0), minus its expected probability from popularity. If the pair fits unusually well or badly, both
residuals lean the same way and their product is positive on average. That mean product estimates the variance
of the pair's effect on the probability of being played.

A wrong popularity estimate also makes the products positive, for any black card. So the signal is a
difference: the mean product over the same white card with the *same* black card, minus the mean with
*different* ones. Chance is measured by shuffling the black cards between rounds (within a stratum, e.g. games
with the same editions, since an edition's black and white cards come up together).

Only pairs of different games count: players in one round see the same black card, and share a table. It can't
tell apart pairs that fit for everybody from the same people repeating a favourite joke in a later game (the
log has no player IDs).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence

import numpy as np

from ml.evaluate import HAND_SIZE, Example


def leave_game_out_probs(examples: Sequence[Example], strength: float = 10.0) -> np.ndarray:
    """(n, hand) popularity probabilities where each example's whole game is left out of the counts."""
    shown, played = Counter(), Counter()
    game_shown, game_played = defaultdict(Counter), defaultdict(Counter)
    for e in examples:
        shown.update(e.hand)
        game_shown[e.game_id].update(e.hand)
        played[e.hand[e.target]] += 1
        game_played[e.game_id][e.hand[e.target]] += 1
    rates = np.array([[(played[c] - game_played[e.game_id][c] + strength / HAND_SIZE)
                       / (shown[c] - game_shown[e.game_id][c] + strength) for c in e.hand] for e in examples])
    return rates / rates.sum(axis=1, keepdims=True)


def repeated_pair_signal(examples: Sequence[Example], probs: np.ndarray, strata: Mapping[int, object] | None = None,
                         permutations: int = 500, seed: int = 0, days: Mapping[int, int] | None = None,
                         min_days_apart: int = 0) -> dict[str, float]:
    """The same-black minus different-black difference, against shuffled black cards. strata: game_id -> group
    to shuffle within (default: all games together). days (game_id -> day) with min_days_apart: compare only
    games at least that far apart, which weakens the effect of one group replaying its jokes the same evening.

    excess: the difference minus its average under shuffling, i.e. the estimated variance of the pair effect;
    effect_sd: its square root (0 if negative), in probability (0.03 = 3 percentage points); null_sd: the
    spread under shuffling; z = excess / null_sd; p_value: one-sided."""
    rounds: dict[tuple[int, int], int] = {}
    black, round_game = [], []
    white, round_of, residual = [], [], []
    for e, p in zip(examples, probs, strict=True):
        key = (e.game_id, e.round_no)
        if key not in rounds:
            rounds[key] = len(black)
            black.append(e.black)
            round_game.append(e.game_id)
        for col, card in enumerate(e.hand):
            white.append(card)
            round_of.append(rounds[key])
            residual.append((col == e.target) - p[col])
    black, round_game = np.array(black), np.array(round_game)
    round_day = np.array([days[g] for g in round_game.tolist()]) if days is not None else None
    white, round_of, residual = np.array(white), np.array(round_of), np.array(residual)

    first, second, product = [], [], []
    order = np.argsort(white, kind="stable")
    for idx in np.split(order, np.flatnonzero(np.diff(white[order])) + 1):
        i, j = np.triu_indices(len(idx), k=1)
        a, b = idx[i], idx[j]
        keep = round_game[round_of[a]] != round_game[round_of[b]]
        if days is not None and min_days_apart:
            keep &= np.abs(round_day[round_of[a]] - round_day[round_of[b]]) >= min_days_apart
        a, b = a[keep], b[keep]
        first.append(round_of[a].astype(np.int32))
        second.append(round_of[b].astype(np.int32))
        product.append((residual[a] * residual[b]).astype(np.float32))
    first, second, product = np.concatenate(first), np.concatenate(second), np.concatenate(product)
    total = float(product.sum(dtype=np.float64))

    def difference(labels: np.ndarray) -> tuple[float, int]:
        same = labels[first] == labels[second]
        n = int(same.sum())
        if n == 0 or n == len(product):
            raise ValueError("no repeated (black, white) pairs across games to compare")
        same_sum = float(product[same].sum(dtype=np.float64))
        return same_sum / n - (total - same_sum) / (len(product) - n), n

    observed, n_same = difference(black)
    groups = defaultdict(list)
    for r, game in enumerate(round_game.tolist()):
        groups[strata[game] if strata is not None else None].append(r)
    rng = np.random.default_rng(seed)
    null = []
    for _ in range(permutations):
        labels = black.copy()
        for members in groups.values():
            labels[members] = rng.permutation(black[members])
        null.append(difference(labels)[0])
    excess, null_sd = observed - float(np.mean(null)), float(np.std(null))
    return {"same_black_pairs": float(n_same), "different_black_pairs": float(len(product) - n_same),
            "difference": observed, "null_mean": float(np.mean(null)), "null_sd": null_sd, "excess": excess,
            "z": excess / null_sd, "effect_sd": float(np.sqrt(max(excess, 0.0))),
            "p_value": (1 + sum(n >= observed for n in null)) / (1 + permutations)}
