# Experiment notebooks

Model ideas the training cycle (`ml/train.py`) doesn't have yet, one notebook per model family. They share
`ml/experiments.py`: same snapshot split, metrics, baselines and training loop (`train.train_loop`, early
stopping included) as the cycle, so the numbers compare directly. Pick by **validation** MRR; test is only
reported. An idea that wins moves into `ml/train.py`.

| Notebook | Question |
|---|---|
| `01_bilinear` | Does a low-rank black × white interaction add anything over card quality alone (rank 0)? |
| `02_popularity_residual` | Popularity as an input, the model learns only what it misses. |
| `03_filled_sentence` | Embed the black card with the answer in its blank, as one sentence. |
| `04_other_encoder` | Same structures as the pipeline, a different encoder (default: multilingual-e5-base). |
| `05_huspacy_encoder` | A Hungarian-specific encoder (huSpaCy word/lemma vectors) vs e5. Needs spaCy (install line in the notebook). |
| `08_black_card_signal` | Do the picks contain a black × white effect, and can a small model on top of popwhite use it? |
| `09_capacity` | Is the model too small? Overfits on purpose. |
| `10_longer_training` | Is popwhite, or a slow-learning bilinear model, underfitted? |

06 and 07 were scripts; they are in MLflow only. The fine-tuned cross-encoder is a script too:
[`ml/cross_encoder.py`](../ml/cross_encoder.py).

**Before a new experiment, read the [experiment log](../docs/ml/experiments.md):** what has been tried, what
came out, the traps and the rules. Add a row when yours ends.

**Results of 04 and 05** (snapshot 2026-11-11, test MRR difference to the pipeline's e5, 95% interval over games):
e5-base ±0 (no gain from a bigger multilingual model); huSpaCy −0.021 to −0.043, significantly worse in 3 of 4
variants. Validation showed no difference for any of them, and the best huSpaCy variant on validation was the
worst on test: with 22 games per split, picking by small validation differences mostly picks noise.

## Setup (once)

```bash
venv-ml/bin/pip install --require-hashes -r requirements-notebooks.txt
```

In VS Code, pick `venv-ml/bin/python` as the notebook kernel (needs the Jupyter extension).

## Run in the background

```bash
venv-ml/bin/python -m ml.notebooks list
venv-ml/bin/python -m ml.notebooks run 01                       # by number or name
venv-ml/bin/python -m ml.notebooks run all -p embedding=granite # override the parameters cell
nohup venv-ml/bin/python -m ml.notebooks run all > ml-data/notebook-runs/all.log 2>&1 &
```

The executed copy, with all outputs, lands in `ml-data/notebook-runs/<time>_<name>.ipynb`. Results go to
MLflow, experiment `pick-model-experiments` (never `pick-model`: the nightly pipeline reads its state from
that one). Everything runs on idle CPU only, like the nightly training.

## Rules

- Commit notebooks **without outputs** (a test checks it). Outputs belong in the executed copies and MLflow.
- Each notebook has one cell tagged `parameters` (papermill overrides it) with `snapshot` and `log_mlflow`.
- New notebook: next number, `ex.log("<its name>", ...)` at the end.
