# Pick model: experiment log

What has been tried on the pick model, what came out, and when it's worth trying again. **Read this before
starting an experiment, and add a row when one ends, including when it fails.**

Every run is in MLflow, experiment `pick-model-experiments` (the IDs below are the start of the parent run's
ID); nightly cycles are in `pick-model`. The background is in [model-report.md](model-report.md) (2026-11-20)
and the code in [notebooks/](../../notebooks/README.md).

## Where we are (2026-12-03)

- **Champion: `popwhite` (v25).** `score = a·log popularity + v·(white card embedding − mean)`. It ignores the
  black card. The same scores decide its votes and when it asks for a new hand.
- **The picks contain a black × white effect** (08). Earlier notes said there was no sign of one.
- **Small models on frozen e5 embeddings use a little of it:** better test log loss, no significant gain in MRR.
- **Their size isn't the limit** (09): they can memorise the training picks, and only get worse on new games.
- **Longer training doesn't raise the MRR either** (10). popwhite isn't held back by its epoch limit.
- **A fine-tuned cross-encoder doesn't help either** (`486f2752`): no MRR gain, and it doesn't use the black card.
- **Decision (2026-12-03):** popwhite + bilinear r4 joins the nightly training. See [Decision](#decision-2026-12-03).

## Already tried: don't repeat without a reason

"Try again if" says what would have to change first. Numbers are test MRR unless noted. **Compare numbers
only within a row: each snapshot has its own test games.**

| Idea | Result | Evidence | Try again if |
|---|---|---|---|
| Other frozen encoders: MiniLM, granite | About 0.01–0.02 below e5-small in every comparable cycle | `pick-model`, cycles 11-12 to 11-19 | a new encoder has a specific reason to fit this task |
| Bigger frozen encoder: e5-base | ±0 against e5-small | 04, `0b5120ca` | no reason to |
| Hungarian word vectors (huSpaCy) | −0.021 to −0.043, significantly worse in 3 of 4 variants | 05, `e75c4703` | no reason to (this doesn't cover fine-tuning a Hungarian encoder) |
| Linear → MLP in the old pipeline (64× parameters) | No difference (mean 0.394 vs 0.393) | `pick-model`, cycles 11-12 to 11-19 | the inputs change |
| **Bigger black × white model on frozen e5** (3 thousand to 361 thousand parameters) | Early-stopped validation MRR 0.430–0.432 for all. Bilinear r64 and the 256+256 MLP reach 0.999 on train, but validation falls to 0.337 and 0.376 | 09, `60a4462d` | there is much more data, or the inputs change |
| **Longer training** (up to 5,000 epochs, patience 200; popwhite also with weaker decay and a smaller learning rate) | No run reached the limit. Test MRR ±0.000 for popwhite, +0.003 (not significant) for bilinear r4. Log loss is slightly better | 10, `179f60a9` | the inputs change |
| **Card-ID factors** (black ID × white ID, r4 and r16) on frozen popwhite | No gain, and no sign in the shuffle test that they use the black card. r16 is best on validation at epoch 1 | 08, `5011dbe5` | exact pairs repeat much more often |
| **Cross-encoder**: e5-small reads black + white together, top 4 layers fine-tuned on a frozen popwhite | MRR +0.0008 [−0.0020, +0.0035] against popwhite. Log loss +0.0060 [+0.0034, +0.0088], but **no worse with shuffled black cards** (MRR −0.0015 [−0.0046, +0.0015]): it learned the white cards, not the fit. 7.6 s per training step, ~9 hours | `486f2752` | there is much more data (the fit may need more than 9k picks to learn) |
| Filled sentence, frozen encoder | Alone: below popularity (0.384 vs 0.392). With popularity: 0.414, about the same as popularity + white (0.411) | 03, `97a9b3c3` | the encoder is fine-tuned (`ml.cross_encoder --text-format filled`) |
| Training on games with a computer player (B), or also on vote winners (C) | 96 comparisons with A: 3 significantly better, 3 worse, as chance would give | `pick-model`, 8 cycles | there is far more such data, or a separate model predicts the vote winner |
| Hand position as an input | +0.018 on top of popularity + white, but it's a **UI effect** (the newest, fully visible card is picked 13.3% of the time) | 06, `3b30500d` | only as a term used in training and dropped when playing |
| More data for the old text-only model | Flattens at about 0.40, while popularity keeps improving | 06, `3b30500d` | the model's structure changes |
| LLM as a ceiling probe | **Not run.** Decided on 2026-11-20: no LLM, no paid API calls | model-report 9.1 | that decision changes |

What worked: **popularity as an input plus the white card's text** (`popwhite`). It scored +0.018 [+0.006, +0.029]
over popularity (06), and v15 scored +0.040 [+0.028, +0.052] over v6, the old champion (linear e5).

## Traps that cost us time

1. **Weight decay can switch off a black × white term without any error.** `train.train_loop` uses Adam with L2
   decay. In a product of two small factors each gradient is scaled by the other factor, so a decay of 1e-3
   shrank both to zero in the first run of 08: the "interaction models" were just popwhite. Start one factor
   at zero, use a decay of 0 to 1e-4, and check `interaction_std`, the train MRR and the shuffle test. **A
   difference of exactly 0.0000 with shuffled black cards means the term is dead, not that there's no signal.**
2. **"No gain" from a model isn't "no signal in the data".** Check the data first, with a test that has been
   shown to find a planted effect (`ml/pair_signal.py` and its tests).
3. **A higher epoch limit does nothing if early stopping ended the run.** Compare `best_epoch` and `epochs_run`
   with `max_epochs` first. No model in 08 reached its limit of 600.
4. **Training popularity must be leave-one-out.** Otherwise each training pick is counted in its own card's
   rate. For the same reason the popularity baseline's train MRR (0.502) can't be compared with the models'.
5. **A large train–validation gap is overfitting; a small one isn't proof of underfitting.** The overfit test
   (09) shows whether a model *can* fit the training picks.
6. **The test games wear out.** Looking at the same ones again and again and keeping the best result makes
   that result look better than it is. Choose by validation, and confirm a winner on games played after the
   choice was made.
7. **Check a simulation against reality before using its result.** The ceiling estimate in the second run of
   08 put popwhite at 0.406 (real: 0.438), so it was dropped. **The ceiling is still unknown.**
8. **Waiting for a background job:** use its PID. An unanchored `pgrep -f` can match its own shell and never end.

## Rules for a new experiment

1. Check the table above and the open ideas in [model-report.md, section 9](model-report.md#9-candidate-directions-for-the-research-round).
2. Use data variant **A**: no game with a computer player in train, validation or test. Notebooks 09 and 10
   and `ml/cross_encoder.py` check this and stop if it isn't so.
3. Build on a **frozen popwhite** and start exactly at its scores. Any gain then comes from what you added.
4. Choose by **validation** only. Report the test difference to popwhite with `evaluate.paired_bootstrap`
   (resampling whole games), for MRR **and** log loss.
5. If the model is meant to use the black card, run the **shuffle test**. A drop shows that it uses the black
   card, not that it's better than popwhite. It needs to pass both.
6. Log it to `pick-model-experiments`, with the snapshot and commit. Tag a faulty run `flawed` with the
   reason instead of deleting it.
7. Use idle CPU priority, and don't overlap the 04:00 training: there's little free memory.
8. Add a row here, also for a negative result.

## Results, 2026-12-01

Snapshot `2026-11-30_25e9547d198c`, variant A: 8,785 / 2,402 / 3,114 picks from 230 / 66 / 73 games
(train / validation / test). The 55 games with a computer player are in none of them.

### 08 · Is there a black-card signal? (`5011dbe5`)

**In the data, with no model:** if a pair fits unusually well or badly, people's choices in different games
should deviate from its popularity in the same direction. The same white card with *different* black cards
is the control, and shuffling the black cards between rounds (of games with the same editions) gives the
chance level (1,000 shuffles).

| Games compared | Same-black pairs | z | p (one-sided) | Size of the pair effect |
|---|---|---|---|---|
| All | 15,053 | 5.0 | 0.001 | about ±6.1 percentage points |
| At least 3 days apart | 11,691 | 4.6 | 0.001 | about ±6.2 percentage points |

0.001 is the lowest p-value 1,000 shuffles can give. The 3-day rule makes a group replaying its jokes on one
evening an unlikely explanation. It **can't** rule out the same people repeating them later, because the log
has no player IDs. The effect size is an estimated standard deviation, around an average pick rate of 10%.

**In models:** a frozen popwhite (MRR 0.4380, log loss 2.1507) plus a black × white term on the e5 embeddings,
with ranks 4, 16 and 64 and decays of 0, 1e-5 and 1e-4. For all nine, the log-loss interval and the shuffle
interval are above zero, and the MRR interval against popwhite includes zero. They're variants of one model on the same
test games, **not nine separate confirmations**. Chosen by validation MRR (0.4318; popwhite 0.4292):

| Bilinear r64, no decay (test MRR 0.4405, log loss 2.1409) | Difference (positive = better) | 95% interval |
|---|---|---|
| Log loss, against popwhite | **+0.0098** | [+0.0027, +0.0169] |
| MRR, against popwhite | +0.0025 | [−0.0029, +0.0085] |
| MRR, real against shuffled black cards | **+0.0091** | [+0.0039, +0.0147] |

So the model gives the played card more probability, but there's no reliable gain in how it ranks the cards.
The computer player plays the top-ranked card, so this isn't enough to replace the champion.

Two earlier runs are tagged `flawed`. In `154d625e` weight decay had switched off the interactions (its data
test is valid). In `3766d75a` only the `ceiling_*` metrics are wrong.

### 09 · Is the model too small? (`60a4462d`)

Each model is added to a frozen popwhite (validation MRR 0.429). "Overfitted" means no early stopping, no
decay, a fixed number of epochs and the final weights.

| Added to popwhite | Parameters | Early-stopped: train / validation / test MRR | Overfitted: train / validation MRR |
|---|---|---|---|
| bilinear r4 | 3,072 | 0.447 / 0.430 / 0.438 | 0.535 / 0.381 |
| bilinear r64 | 49,152 | 0.453 / 0.432 / 0.441 | **0.999** / 0.337 |
| MLP 64 | 73,857 | 0.443 / 0.430 / 0.440 | 0.742 / 0.406 |
| MLP 256+256 | 361,217 | 0.436 / 0.430 / 0.440 | **0.999** / 0.376 |

More capacity lets the model memorise, not generalise. Two explanations are left, and this test can't tell
them apart: the frozen embeddings of separate cards lose what makes a pair fit, or there is too little data.

### 10 · Would longer training help? (`179f60a9`)

Up to 5,000 epochs with patience 200. popwhite: learning rates 1e-2 and 1e-3, decays from 1e-3 to 0. Bilinear
r4 and r16 on the best popwhite: decays of 0 and 1e-4. Chosen by **validation log loss**. No run reached the
limit. Each chosen model on the test picks, against popwhite with the champion's settings (MRR 0.4380):

| Chosen model | MRR difference | Log-loss difference (positive = better) |
|---|---|---|
| popwhite, learning rate 1e-3, decay 1e-4 | −0.0000 [−0.0032, +0.0032] | **+0.0035 [+0.0015, +0.0057]** |
| that popwhite + bilinear r4, decay 1e-4 | +0.0028 [−0.0030, +0.0094] | **+0.0092 [+0.0013, +0.0174]** |

The chosen popwhite has a slightly lower validation MRR than the champion's settings (0.4270 against 0.4292),
so its better log loss doesn't come with a better ranking. The champion's popwhite settings stay.

### What this changes in the older conclusions

- **"The black card adds nothing" (01 and 02, 2026-11-12) isn't reliable.** Those runs used the decay of 1e-3
  that switched off the interactions in the first run of 08. They didn't collapse completely (their scores
  differ from rank 0), but it may have held them back. They also had only 2,739 training picks and 22 test
  games. They **haven't been rerun**.
- **"A bigger model doesn't help" holds** for frozen e5 embeddings, now with a direct test (09).

### Cross-encoder (`486f2752`)

multilingual-e5-small reads the black and white card as one input; its top 4 layers and a head that starts
at zero are trained on top of a frozen popwhite (3 epochs allowed, early stopping on validation log loss).
It stopped early after 2,745 steps (best at step 1,647), 7.6 seconds a step. Test picks:

| Against | MRR difference | Log-loss difference (positive = better) |
|---|---|---|
| popwhite | +0.0008 [−0.0020, +0.0035] | **+0.0060 [+0.0034, +0.0088]** |
| the same model with shuffled black cards | −0.0015 [−0.0046, +0.0015] | +0.0017 [−0.0009, +0.0044] |

It fails both conditions: no MRR gain, and the shuffle test shows it doesn't use the black card. That
doesn't prove a cross-encoder can't learn the fit: 8,785 training picks may be too few. It would also be
slow for the computer player (0.033 s per new pair). Not worth retrying until there is far more data.

## Decision (2026-12-03)

The model experiments stop here. **popwhite + bilinear r4** (frozen popwhite with the champion's settings,
then a black × white term of rank 4, decay 1e-4, learning rate 1e-3, patience 200) joins the nightly
training as `popbilinear`. Why this one:

- It is the only kind of model that passed the shuffle test (08): it does use the black card.
- Its log loss is better in every run (08 and 10). Its MRR is never significantly better, but never worse.
- The rank hardly matters (08: validation MRR 0.427–0.432 for r4 to r64); r4 is the smallest (3,072 extra
  parameters) and was chosen by validation in 10.
- It takes the same input as popwhite, so the model service and the computer player need no change.

Each night the structure with the best validation MRR becomes the challenger (staging). It replaces the
champion (production) only if its MRR is significantly better on the newest test picks, the same gate as
every model. On today's evidence that may not happen soon; the nightly cycles will show it.

## From an experiment to the nightly training

1. Choose the structure and settings by validation. A test gain has to hold on newer games too.
2. Add it to `ml/train.py` with tests, and make sure `ml/serve.py` and `ml/promote.py` can load and score it.
   Check the scoring time and memory with `ml/serve_bench.py`, for a full hand of new cards too. A
   cross-encoder can't reuse cached card embeddings, so it needs its own check against the computer player's
   time limit.
3. Add it to `models` in `ml/pipeline.toml`. Each night the best structure on validation becomes the
   `challenger`, **which staging plays straight away**.
4. `ml.promote` makes it `champion` (production) only if its MRR is **significantly** better on the newest
   test picks. A better log loss alone isn't enough.
5. Write the decision down here.
