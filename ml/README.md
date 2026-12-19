# AIOps ML

## Development environment

Python 3.12 and uv are required.

Execute the following commands from the repository root.

## Install dependencies

    uv sync --project ml --locked

## Run tests

    uv run --project ml --locked python -m pytest tests/ml -q

## Lint and format verification

    uv run --project ml --locked ruff check ml/src ml/train ml/eval tests/ml

    uv run --project ml --locked ruff format --check ml/src ml/train ml/eval tests/ml

## Reproduce synthetic Isolation Forest evaluation

    uv run --project ml --locked python -m ml.eval.compare_models

## Notes

- Run pytest using python -m pytest from the repository root.
- The synthetic ML models are provisional.
- CloudLab feature profiles and training data will be integrated separately.
- Model binary artifacts are not committed to Git.
