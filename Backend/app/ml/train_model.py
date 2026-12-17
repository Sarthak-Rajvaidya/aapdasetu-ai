
"""
AAPDASETU AI
Model training, chronological validation and evaluation pipeline.

Run from Backend:
    python -m app.ml.train_model

Important:
- Uses chronological year-based validation.
- Training folds contain earlier years than validation folds.
- Compares Random Forest against a majority-class baseline.
- Saves a final model trained on all validated records.
- Reports are exploratory and do not establish real-world
  disaster forecasting accuracy.
- Train and inference environments must use compatible
  versions of scikit-learn, NumPy and other dependencies.
"""

from pathlib import Path
from datetime import datetime, timezone
import json
import logging
import os
import platform
import tempfile
import warnings

import joblib
import numpy as np
import pandas as pd
import sklearn

from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline


# ---------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------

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
MAX_VALIDATION_SPLITS = 5

MODEL_VERSION = "2.0.0"

CLASS_NAMES = [
    "No recorded occurrence",
    "Recorded occurrence",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("AapdaSetu-Training")


# ---------------------------------------------------------
# JSON SERIALIZATION
# ---------------------------------------------------------

def json_safe(value):
    """
    Convert NumPy and pandas values into JSON-compatible
    Python values.
    """

    if isinstance(value, dict):
        return {
            str(key): json_safe(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [
            json_safe(item)
            for item in value
        ]

    if isinstance(value, np.ndarray):
        return value.tolist()

    if isinstance(value, (np.integer,)):
        return int(value)

    if isinstance(value, (np.floating,)):
        return float(value)

    if isinstance(value, (np.bool_,)):
        return bool(value)

    if isinstance(value, float) and not np.isfinite(value):
        return None

    if pd.isna(value):
        return None

    return value


# ---------------------------------------------------------
# DATASET VALIDATION
# ---------------------------------------------------------

def load_dataset():
    """
    Load and validate the training dataset.

    Missing environmental feature values are retained
    because the pipeline uses median imputation.

    Rows without a valid target or year are rejected.
    """

    if not DATA_PATH.exists():
        raise FileNotFoundError(
            f"Dataset not found: {DATA_PATH}"
        )

    logger.info("Loading dataset: %s", DATA_PATH)

    data = pd.read_csv(DATA_PATH)

    if data.empty:
        raise ValueError("The training dataset is empty.")

    required_columns = FEATURES + [
        TARGET,
        GROUP_COLUMN,
    ]

    missing_columns = [
        column
        for column in required_columns
        if column not in data.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required columns: {missing_columns}"
        )

    original_rows = len(data)

    data = data[required_columns].copy()

    # Convert all required columns to numeric.
    for column in required_columns:
        data[column] = pd.to_numeric(
            data[column],
            errors="coerce",
        )

    # Target and year are mandatory.
    invalid_target_rows = int(
        data[TARGET].isna().sum()
    )

    invalid_year_rows = int(
        data[GROUP_COLUMN].isna().sum()
    )

    if invalid_target_rows or invalid_year_rows:
        logger.warning(
            "Removing rows with invalid target/year: "
            "target=%s, year=%s",
            invalid_target_rows,
            invalid_year_rows,
        )

    data = data.dropna(
        subset=[TARGET, GROUP_COLUMN]
    ).copy()

    if data.empty:
        raise ValueError(
            "No records remain after target/year validation."
        )

    # Target must contain exact binary values.
    invalid_labels = ~data[TARGET].isin([0, 1])

    if invalid_labels.any():
        bad_values = (
            data.loc[invalid_labels, TARGET]
            .unique()
            .tolist()
        )

        raise ValueError(
            "Occurred must contain only 0 and 1. "
            f"Invalid values: {bad_values}"
        )

    data[TARGET] = data[TARGET].astype(int)

    if data[TARGET].nunique() != 2:
        raise ValueError(
            "Both target classes (0 and 1) are required."
        )

    # Year must be an integer.
    invalid_years = (
        data[GROUP_COLUMN] % 1 != 0
    )

    if invalid_years.any():
        raise ValueError(
            "Year contains non-integer values."
        )

    data[GROUP_COLUMN] = (
        data[GROUP_COLUMN].astype(int)
    )

    # Feature validation.
    for feature in FEATURES:
        data[feature] = data[feature].replace(
            [np.inf, -np.inf],
            np.nan,
        )

    # Rainfall cannot be negative.
    invalid_rainfall = (
        data["Rainfall"].notna()
        & (data["Rainfall"] < 0)
    )

    if invalid_rainfall.any():
        raise ValueError(
            "Rainfall contains negative values. "
            "Please inspect the source dataset."
        )

    # Relative humidity must be between 0 and 100.
    invalid_humidity = (
        data["Humidity"].notna()
        & (
            (data["Humidity"] < 0)
            | (data["Humidity"] > 100)
        )
    )

    if invalid_humidity.any():
        raise ValueError(
            "Humidity must be between 0 and 100."
        )

    # All features missing in a record is not useful.
    all_features_missing = (
        data[FEATURES].isna().all(axis=1)
    )

    removed_feature_rows = int(
        all_features_missing.sum()
    )

    if removed_feature_rows:
        logger.warning(
            "Removing %s rows where all input features "
            "are missing.",
            removed_feature_rows,
        )

        data = data.loc[
            ~all_features_missing
        ].copy()

    if data.empty:
        raise ValueError(
            "No usable records remain after feature validation."
        )

    if data[TARGET].nunique() != 2:
        raise ValueError(
            "Both target classes must remain after validation."
        )

    if data[GROUP_COLUMN].nunique() < 3:
        raise ValueError(
            "At least three distinct years are needed for "
            "chronological validation."
        )

    # Detect exact duplicate rows without silently removing them.
    duplicate_count = int(
        data.duplicated().sum()
    )

    if duplicate_count:
        warnings.warn(
            f"{duplicate_count} exact duplicate rows found. "
            "They have been retained. Investigate whether "
            "they represent genuine independent observations."
        )

    feature_missing_counts = {
        feature: int(data[feature].isna().sum())
        for feature in FEATURES
    }

    quality_report = {
        "original_records": original_rows,
        "validated_records": len(data),
        "removed_invalid_target_or_year": (
            invalid_target_rows + invalid_year_rows
        ),
        "removed_all_features_missing": (
            removed_feature_rows
        ),
        "exact_duplicate_rows": duplicate_count,
        "missing_feature_values": feature_missing_counts,
        "years": sorted(
            data[GROUP_COLUMN].unique().tolist()
        ),
        "class_distribution": {
            str(key): int(value)
            for key, value in (
                data[TARGET].value_counts().sort_index().items()
            )
        },
    }

    logger.info(
        "Dataset validation completed: %s records.",
        len(data),
    )

    return data, quality_report


# ---------------------------------------------------------
# MODEL PIPELINE
# ---------------------------------------------------------

def create_pipeline():
    """
    Create the preprocessing and Random Forest pipeline.

    Imputation is fitted inside each training fold,
    preventing validation data from influencing
    preprocessing statistics.
    """

    return Pipeline([
        (
            "imputer",
            SimpleImputer(
                strategy="median",
            ),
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
            ),
        ),
    ])


# ---------------------------------------------------------
# BASELINE MODEL
# ---------------------------------------------------------

def create_baseline():
    """
    Majority-class baseline.

    This provides a simple reference point. A complex
    model should not be considered useful merely because
    it achieves a high accuracy score.
    """

    return Pipeline([
        (
            "imputer",
            SimpleImputer(
                strategy="median",
            ),
        ),
        (
            "classifier",
            DummyClassifier(
                strategy="most_frequent",
            ),
        ),
    ])


# ---------------------------------------------------------
# METRICS
# ---------------------------------------------------------

def calculate_metrics(actual, predicted):
    """
    Calculate classification metrics.

    ROC-AUC is calculated only when both classes
    exist in the combined validation labels.
    """

    actual = np.asarray(actual, dtype=int)
    predicted = np.asarray(predicted, dtype=int)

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
                zero_division=0,
            )
        ),
        "recall": float(
            recall_score(
                actual,
                predicted,
                zero_division=0,
            )
        ),
        "f1_score": float(
            f1_score(
                actual,
                predicted,
                zero_division=0,
            )
        ),
        "confusion_matrix": confusion_matrix(
            actual,
            predicted,
            labels=[0, 1],
        ).tolist(),
        "classification_report": classification_report(
            actual,
            predicted,
            labels=[0, 1],
            target_names=CLASS_NAMES,
            output_dict=True,
            zero_division=0,
        ),
    }


# ---------------------------------------------------------
# CHRONOLOGICAL VALIDATION
# ---------------------------------------------------------

def evaluate_chronologically(data):
    """
    Perform expanding-window chronological validation.

    Example:

        Fold 1:
        Train: 2014-2018
        Test:  2019

        Fold 2:
        Train: 2014-2019
        Test:  2020

    Actual years depend on the supplied dataset.

    No future year is used to train a model that predicts
    an earlier validation year.

    Note:
    This validates temporal generalization within the
    supplied dataset, not geographic generalization.
    """

    years = np.sort(
        data[GROUP_COLUMN].unique()
    )

    number_of_splits = min(
        MAX_VALIDATION_SPLITS,
        len(years) - 1,
    )

    if number_of_splits < 2:
        raise ValueError(
            "Insufficient years for chronological validation."
        )

    splitter = TimeSeriesSplit(
        n_splits=number_of_splits,
    )

    actual_values = []
    model_predictions = []
    baseline_predictions = []

    fold_results = []
    skipped_folds = []

    for fold_number, (
        train_year_indices,
        test_year_indices,
    ) in enumerate(
        splitter.split(years),
        start=1,
    ):

        train_years = years[
            train_year_indices
        ]

        test_years = years[
            test_year_indices
        ]

        train_data = data[
            data[GROUP_COLUMN].isin(train_years)
        ]

        test_data = data[
            data[GROUP_COLUMN].isin(test_years)
        ]

        X_train = train_data[FEATURES]
        X_test = test_data[FEATURES]

        y_train = train_data[TARGET]
        y_test = test_data[TARGET]

        # A binary classifier cannot learn both classes
        # when only one class is present in training.
        if y_train.nunique() < 2:
            skipped_folds.append({
                "fold": fold_number,
                "reason": (
                    "Training period contains only one class."
                ),
                "training_years": train_years.tolist(),
                "validation_years": test_years.tolist(),
            })

            continue

        model = create_pipeline()
        baseline = create_baseline()

        model.fit(
            X_train,
            y_train,
        )

        baseline.fit(
            X_train,
            y_train,
        )

        predictions = model.predict(
            X_test
        )

        baseline_predictions_for_fold = (
            baseline.predict(X_test)
        )

        actual_values.extend(
            y_test.tolist()
        )

        model_predictions.extend(
            predictions.tolist()
        )

        baseline_predictions.extend(
            baseline_predictions_for_fold.tolist()
        )

        fold_results.append({
            "fold": fold_number,
            "training_years": train_years.tolist(),
            "validation_years": test_years.tolist(),
            "training_records": int(len(train_data)),
            "validation_records": int(len(test_data)),
            "training_class_distribution": {
                str(key): int(value)
                for key, value in (
                    y_train.value_counts().sort_index().items()
                )
            },
            "validation_class_distribution": {
                str(key): int(value)
                for key, value in (
                    y_test.value_counts().sort_index().items()
                )
            },
            "model_accuracy": float(
                accuracy_score(y_test, predictions)
            ),
            "baseline_accuracy": float(
                accuracy_score(
                    y_test,
                    baseline_predictions_for_fold,
                )
            ),
        })

    if not actual_values:
        raise ValueError(
            "No valid chronological validation folds "
            "were completed. Inspect the target distribution "
            "across years."
        )

    model_metrics = calculate_metrics(
        actual_values,
        model_predictions,
    )

    baseline_metrics = calculate_metrics(
        actual_values,
        baseline_predictions,
    )

    # ROC-AUC is not meaningful if validation labels
    # contain only one class.
    if len(set(actual_values)) == 2:
        try:
            # This is ROC-AUC for hard predictions, not
            # probability-based discrimination.
            model_metrics["roc_auc_hard_predictions"] = float(
                roc_auc_score(
                    actual_values,
                    model_predictions,
                )
            )
        except ValueError:
            model_metrics["roc_auc_hard_predictions"] = None
    else:
        model_metrics["roc_auc_hard_predictions"] = None

    return {
        "validation_method": (
            "Expanding-window chronological validation "
            "grouped by Year"
        ),
        "training_rule": (
            "Only earlier years are used for training."
        ),
        "number_of_folds": len(fold_results),
        "skipped_folds": skipped_folds,
        "random_forest": model_metrics,
        "majority_class_baseline": baseline_metrics,
        "fold_results": fold_results,
        "validation_records": len(actual_values),
        "warning": (
            "Results are exploratory. The dataset is small "
            "and its provenance and labels have not been "
            "independently verified."
        ),
    }


# ---------------------------------------------------------
# FINAL MODEL TRAINING
# ---------------------------------------------------------

def train_final_model(data):
    """
    Fit the final deployment model on all validated data.

    This model is not independently tested after fitting.
    Evaluation results come from chronological validation.
    """

    model = create_pipeline()

    model.fit(
        data[FEATURES],
        data[TARGET],
    )

    return model


# ---------------------------------------------------------
# MODEL SAVE
# ---------------------------------------------------------

def save_model(model):
    """
    Save the trained model atomically.

    This prevents an incomplete model file if saving fails.
    """

    MODEL_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temporary_path = None

    try:
        with tempfile.NamedTemporaryFile(
            suffix=".pkl",
            prefix="disaster_model_",
            dir=MODEL_PATH.parent,
            delete=False,
        ) as temporary_file:

            temporary_path = Path(
                temporary_file.name
            )

        joblib.dump(
            model,
            temporary_path,
            compress=3,
        )

        os.replace(
            temporary_path,
            MODEL_PATH,
        )

    finally:
        if (
            temporary_path is not None
            and temporary_path.exists()
        ):
            temporary_path.unlink()


# ---------------------------------------------------------
# MODEL SANITY CHECK
# ---------------------------------------------------------

def validate_saved_model(model):
    """
    Verify that the fitted model can make a prediction.

    This is a technical sanity check, not an accuracy test.
    """

    sample = pd.DataFrame(
        [[
            100.0,
            30.0,
            70.0,
        ]],
        columns=FEATURES,
    )

    prediction = model.predict(sample)

    if len(prediction) != 1:
        raise RuntimeError(
            "Model sanity check returned an invalid output."
        )

    if int(prediction[0]) not in [0, 1]:
        raise RuntimeError(
            "Model returned an unexpected target class."
        )

    return int(prediction[0])


# ---------------------------------------------------------
# EVALUATION REPORT
# ---------------------------------------------------------

def build_report(
    data,
    quality_report,
    evaluation,
    sanity_prediction,
):
    """
    Generate a complete machine-readable evaluation report.
    """

    return {
        "project": "AapdaSetu AI",
        "model_version": MODEL_VERSION,
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "model": {
            "algorithm": "RandomForestClassifier",
            "preprocessing": [
                "Median imputation",
            ],
            "features": FEATURES,
            "target": TARGET,
            "random_state": RANDOM_STATE,
            "hyperparameters": {
                "n_estimators": 300,
                "max_depth": 4,
                "min_samples_split": 4,
                "min_samples_leaf": 2,
                "class_weight": "balanced",
            },
        },

        "dataset": {
            "filename": DATA_PATH.name,
            "records": int(len(data)),
            "years": sorted(
                data[GROUP_COLUMN].unique().tolist()
            ),
            "quality": quality_report,
        },

        "evaluation": evaluation,

        "model_sanity_check": {
            "completed": True,
            "sample_prediction": sanity_prediction,
            "note": (
                "This confirms technical inference only. "
                "It does not demonstrate prediction accuracy."
            ),
        },

        "environment": {
            "python_version": platform.python_version(),
            "scikit_learn_version": sklearn.__version__,
            "numpy_version": np.__version__,
            "pandas_version": pd.__version__,
            "joblib_version": joblib.__version__,
        },

        "limitations": [
            "The supplied dataset is small.",
            "Dataset provenance has not been independently verified.",
            "Disaster event labels have not been independently verified.",
            "Rainfall accumulation duration is not documented.",
            "Only rainfall, temperature and humidity are used.",
            "The binary target does not identify disaster type.",
            "Chronological validation does not establish geographic "
            "generalization.",
            "No independent external test dataset is available.",
            "The final model is trained on all validated records.",
            "This model must not be used as an official disaster "
            "warning or emergency decision system.",
        ],

        "intended_use": (
            "Academic and prototype environmental "
            "classification demonstration."
        ),

        "production_readiness": {
            "status": "Not established",
            "reason": (
                "Independent data verification, external "
                "validation, calibration and operational "
                "testing are still required."
            ),
        },
    }


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------

def main():

    print("=" * 65)
    print("AAPDASETU AI - TRAINING AND VALIDATION PIPELINE")
    print("=" * 65)

    print("\n[1/6] Loading and validating dataset...")

    data, quality_report = load_dataset()

    print(
        f"Validated records: {len(data)}"
    )

    print(
        f"Available years: {data[GROUP_COLUMN].nunique()}"
    )

    print(
        f"Features: {FEATURES}"
    )

    print("\nClass distribution:")

    print(
        data[TARGET]
        .value_counts()
        .sort_index()
        .to_string()
    )

    print("\n[2/6] Checking dataset quality...")

    print(
        json.dumps(
            json_safe(quality_report),
            indent=4,
        )
    )

    print("\n[3/6] Running chronological validation...")

    evaluation = evaluate_chronologically(
        data
    )

    print("\nRandom Forest evaluation:")

    for metric in [
        "accuracy",
        "balanced_accuracy",
        "precision",
        "recall",
        "f1_score",
        "roc_auc_hard_predictions",
    ]:
        print(
            f"{metric}: "
            f"{evaluation['random_forest'].get(metric)}"
        )

    print("\nMajority-class baseline:")

    for metric in [
        "accuracy",
        "balanced_accuracy",
        "precision",
        "recall",
        "f1_score",
    ]:
        print(
            f"{metric}: "
            f"{evaluation['majority_class_baseline'][metric]:.4f}"
        )

    print("\nFold results:")

    for fold in evaluation["fold_results"]:
        print(
            f"Fold {fold['fold']} | "
            f"Train years: {fold['training_years']} | "
            f"Test years: {fold['validation_years']} | "
            f"Model accuracy: {fold['model_accuracy']:.4f} | "
            f"Baseline accuracy: {fold['baseline_accuracy']:.4f}"
        )

    if evaluation["skipped_folds"]:
        print("\nSkipped folds:")

        for fold in evaluation["skipped_folds"]:
            print(fold)

    print("\n[4/6] Training final deployment model...")

    final_model = train_final_model(
        data
    )

    print("\n[5/6] Running model sanity check...")

    sanity_prediction = validate_saved_model(
        final_model
    )

    print(
        f"Sample prediction: {sanity_prediction}"
    )

    print("\nSaving trained model...")

    save_model(
        final_model
    )

    print(
        f"Model saved: {MODEL_PATH}"
    )

    print("\n[6/6] Generating evaluation report...")

    report = build_report(
        data=data,
        quality_report=quality_report,
        evaluation=evaluation,
        sanity_prediction=sanity_prediction,
    )

    REPORT_PATH.write_text(
        json.dumps(
            json_safe(report),
            indent=4,
            allow_nan=False,
        ),
        encoding="utf-8",
    )

    print(
        f"Evaluation report saved: {REPORT_PATH}"
    )

    print("\n" + "=" * 65)
    print("TRAINING PIPELINE COMPLETED SUCCESSFULLY")
    print("=" * 65)

    print("\nImportant:")
    print(
        "Evaluation metrics are exploratory and do not "
        "establish real-world disaster forecasting accuracy."
    )

    print(
        "Use the same compatible dependency versions "
        "for training and backend inference."
    )


if __name__ == "__main__":
    main()
