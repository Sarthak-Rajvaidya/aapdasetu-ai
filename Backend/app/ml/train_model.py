
"""
AAPDASETU AI
Model training and evaluation pipeline.

Run from Backend:
    python -m app.ml.train_model

Important:
- The supplied dataset has only 80 rows.
- Validation is grouped by year to reduce temporal leakage.
- Reported metrics are exploratory, not proof of real-world accuracy.
- The final model is trained on all available rows after evaluation.
"""

from pathlib import Path
import json
import warnings

import joblib
import numpy as np
import pandas as pd

from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import GroupKFold
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline


BASE_DIR = Path(__file__).resolve().parent

DATA_PATH = BASE_DIR / "india_disaster_dataset.csv"
MODEL_PATH = BASE_DIR / "disaster_model.pkl"
REPORT_PATH = BASE_DIR / "model_evaluation.json"

FEATURES = [
    "Rainfall",
    "Temperature",
    "Humidity",
]

TARGET = "Occurred"
GROUP_COLUMN = "Year"

RANDOM_STATE = 42


def load_dataset():
    if not DATA_PATH.exists():
        raise FileNotFoundError(
            f"Training dataset not found: {DATA_PATH}"
        )

    data = pd.read_csv(DATA_PATH)

    required = FEATURES + [TARGET, GROUP_COLUMN]

    missing = [
        column for column in required
        if column not in data.columns
    ]

    if missing:
        raise ValueError(
            f"Dataset is missing columns: {missing}"
        )

    data = data[required].copy()

    for column in required:
        data[column] = pd.to_numeric(
            data[column],
            errors="coerce"
        )

    data = data.dropna(subset=required)

    if data.empty:
        raise ValueError("No valid training records found.")

    if not set(data[TARGET].unique()).issubset({0, 1}):
        raise ValueError(
            "Occurred must contain only binary labels 0 and 1."
        )

    if data[TARGET].nunique() != 2:
        raise ValueError(
            "Training requires both target classes: 0 and 1."
        )

    if data[GROUP_COLUMN].nunique() < 2:
        raise ValueError(
            "At least two distinct years are required."
        )

    return data


def create_pipeline():
    return Pipeline([
        (
            "imputer",
            SimpleImputer(strategy="median")
        ),
        (
            "classifier",
            RandomForestClassifier(
                n_estimators=300,
                max_depth=4,
                min_samples_split=4,
                min_samples_leaf=2,
                class_weight="balanced",
                random_state=RANDOM_STATE,
                n_jobs=-1,
            )
        )
    ])


def evaluate_by_year(data):
    """
    Grouped cross-validation.

    All records from a year stay together in either
    training or validation for each fold.

    With a small dataset, metrics may vary substantially.
    """

    X = data[FEATURES]
    y = data[TARGET].astype(int)
    groups = data[GROUP_COLUMN]

    number_of_groups = groups.nunique()

    splitter = GroupKFold(
        n_splits=min(5, number_of_groups)
    )

    actual = []
    predicted = []

    fold_results = []

    for fold, (train_idx, test_idx) in enumerate(
        splitter.split(X, y, groups),
        start=1
    ):
        X_train = X.iloc[train_idx]
        X_test = X.iloc[test_idx]

        y_train = y.iloc[train_idx]
        y_test = y.iloc[test_idx]

        if y_train.nunique() < 2:
            warnings.warn(
                f"Fold {fold} skipped: training data "
                "contains only one class."
            )
            continue

        model = create_pipeline()

        model.fit(X_train, y_train)

        predictions = model.predict(X_test)

        actual.extend(y_test.tolist())
        predicted.extend(predictions.tolist())

        fold_results.append({
            "fold": fold,
            "training_years": sorted(
                groups.iloc[train_idx].unique().astype(int).tolist()
            ),
            "validation_years": sorted(
                groups.iloc[test_idx].unique().astype(int).tolist()
            ),
            "accuracy": float(
                accuracy_score(y_test, predictions)
            ),
        })

    if not actual:
        raise ValueError(
            "No valid cross-validation folds were completed."
        )

    return {
        "accuracy": float(
            accuracy_score(actual, predicted)
        ),
        "balanced_accuracy": float(
            balanced_accuracy_score(actual, predicted)
        ),
        "precision": float(
            precision_score(
                actual,
                predicted,
                zero_division=0
            )
        ),
        "recall": float(
            recall_score(
                actual,
                predicted,
                zero_division=0
            )
        ),
        "f1_score": float(
            f1_score(
                actual,
                predicted,
                zero_division=0
            )
        ),
        "confusion_matrix": confusion_matrix(
            actual,
            predicted,
            labels=[0, 1]
        ).tolist(),
        "classification_report": classification_report(
            actual,
            predicted,
            labels=[0, 1],
            target_names=[
                "No recorded occurrence",
                "Recorded occurrence"
            ],
            output_dict=True,
            zero_division=0
        ),
        "fold_results": fold_results,
        "validation_method": "GroupKFold grouped by Year",
    }


def train_final_model(data):
    """
    Train the deployment estimator on all supplied records.

    This is the final fitted model, not an independently
    tested model. Evaluation metrics come from the
    grouped cross-validation above.
    """

    model = create_pipeline()

    model.fit(
        data[FEATURES],
        data[TARGET].astype(int)
    )

    return model


def main():
    print("=" * 60)
    print("AAPDASETU AI - MODEL TRAINING")
    print("=" * 60)

    data = load_dataset()

    print(f"Records: {len(data)}")
    print(f"Years: {data[GROUP_COLUMN].nunique()}")
    print(f"Features: {FEATURES}")

    print("\nClass distribution:")
    print(
        data[TARGET]
        .value_counts()
        .sort_index()
        .to_string()
    )

    print("\nRunning year-grouped evaluation...")

    metrics = evaluate_by_year(data)

    print("\nCross-validation metrics:")
    for metric in [
        "accuracy",
        "balanced_accuracy",
        "precision",
        "recall",
        "f1_score",
    ]:
        print(
            f"{metric}: {metrics[metric]:.4f}"
        )

    print("\nTraining final deployment model...")

    final_model = train_final_model(data)

    joblib.dump(final_model, MODEL_PATH)

    report = {
        "project": "AapdaSetu AI",
        "model_type": "RandomForestClassifier",
        "features": FEATURES,
        "target": TARGET,
        "records": int(len(data)),
        "years": sorted(
            data[GROUP_COLUMN].astype(int).unique().tolist()
        ),
        "class_distribution": {
            str(key): int(value)
            for key, value in
            data[TARGET].value_counts().items()
        },
        "evaluation": metrics,
        "limitations": [
            "Small dataset with only 80 records.",
            "Dataset provenance and event-label verification "
            "have not been independently established.",
            "Rainfall accumulation duration is not documented.",
            "Only three environmental input features are used.",
            "Binary occurrence classification does not identify "
            "the type of disaster.",
            "Cross-validation results are exploratory and do not "
            "establish real-world forecasting performance.",
            "The final model is trained on all available records "
            "and is not independently tested."
        ]
    }

    REPORT_PATH.write_text(
        json.dumps(report, indent=4),
        encoding="utf-8"
    )

    print("\nModel saved:")
    print(MODEL_PATH)

    print("\nEvaluation report saved:")
    print(REPORT_PATH)

    print("\nTraining completed.")
    print(
        "Do not interpret these metrics as a guarantee "
        "of real-world disaster prediction accuracy."
    )


if __name__ == "__main__":
    main()
