
"""
============================================================
AAPDASETU AI
Model training, chronological validation and evaluation.
============================================================

Run from Backend:
    python -m app.ml.train_model

Features:
    1. Dataset validation and quality analysis.
    2. Chronological year-based validation.
    3. Comparison of multiple classification algorithms.
    4. Majority-class baseline comparison.
    5. Probability-based evaluation where supported.
    6. Selection using chronological balanced accuracy.
    7. Final model training on all validated records.
    8. Atomic model saving.
    9. Detailed JSON evaluation report.

IMPORTANT:
    Evaluation results are exploratory. They do not establish
    real-world disaster forecasting accuracy.

    Training and inference environments must use compatible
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
from sklearn.ensemble import (
    RandomForestClassifier,
    ExtraTreesClassifier,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    average_precision_score,
    brier_score_loss,
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


# =========================================================
# CONFIGURATION
# =========================================================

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

MODEL_VERSION = "3.0.0"

CLASS_NAMES = [
    "No recorded occurrence",
    "Recorded occurrence",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("AapdaSetu-Training")


# =========================================================
# JSON SERIALIZATION
# =========================================================

def json_safe(value):
    """Convert NumPy and pandas values into JSON-safe values."""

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
        return json_safe(value.tolist())

    if isinstance(value, (np.integer,)):
        return int(value)

    if isinstance(value, (np.floating,)):
        value = float(value)

        if not np.isfinite(value):
            return None

        return value

    if isinstance(value, (np.bool_,)):
        return bool(value)

    if isinstance(value, float) and not np.isfinite(value):
        return None

    if value is None:
        return None

    if pd.isna(value):
        return None

    return value


# =========================================================
# DATASET VALIDATION
# =========================================================

def load_dataset():

    if not DATA_PATH.exists():
        raise FileNotFoundError(
            f"Dataset not found: {DATA_PATH}"
        )

    logger.info("Loading dataset: %s", DATA_PATH)

    data = pd.read_csv(DATA_PATH)

    if data.empty:
        raise ValueError("The dataset is empty.")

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

    for column in required_columns:
        data[column] = pd.to_numeric(
            data[column],
            errors="coerce",
        )

    # Validate target and year.

    invalid_target_rows = int(
        data[TARGET].isna().sum()
    )

    invalid_year_rows = int(
        data[GROUP_COLUMN].isna().sum()
    )

    data = data.dropna(
        subset=[TARGET, GROUP_COLUMN]
    ).copy()

    if data.empty:
        raise ValueError(
            "No records remain after target/year validation."
        )

    invalid_labels = ~data[TARGET].isin([0, 1])

    if invalid_labels.any():
        raise ValueError(
            "Occurred must contain only binary values 0 and 1. "
            f"Invalid values: "
            f"{data.loc[invalid_labels, TARGET].unique().tolist()}"
        )

    data[TARGET] = data[TARGET].astype(int)

    if data[TARGET].nunique() != 2:
        raise ValueError(
            "Both target classes (0 and 1) are required."
        )

    if (data[GROUP_COLUMN] % 1 != 0).any():
        raise ValueError(
            "Year must contain integer values."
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

    if (
        data["Rainfall"].notna()
        & (data["Rainfall"] < 0)
    ).any():
        raise ValueError(
            "Rainfall cannot contain negative values."
        )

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

    invalid_temperature = (
        data["Temperature"].notna()
        & (
            (data["Temperature"] < -50)
            | (data["Temperature"] > 65)
        )
    )

    if invalid_temperature.any():
        raise ValueError(
            "Temperature must be between -50 and 65 degrees C."
        )

    # Remove records with no usable features.

    all_features_missing = (
        data[FEATURES].isna().all(axis=1)
    )

    removed_feature_rows = int(
        all_features_missing.sum()
    )

    data = data.loc[
        ~all_features_missing
    ].copy()

    if data.empty:
        raise ValueError(
            "No usable records remain."
        )

    if data[TARGET].nunique() != 2:
        raise ValueError(
            "Both target classes must remain after validation."
        )

    if data[GROUP_COLUMN].nunique() < 3:
        raise ValueError(
            "At least three distinct years are required."
        )

    # Sort chronologically for clarity and reproducibility.

    data = data.sort_values(
        by=GROUP_COLUMN,
        kind="stable",
    ).reset_index(drop=True)

    # Duplicate diagnostics.

    exact_duplicates = int(
        data.duplicated().sum()
    )

    feature_target_duplicates = int(
        data.duplicated(
            subset=FEATURES + [TARGET]
        ).sum()
    )

    if exact_duplicates:
        logger.warning(
            "%s exact duplicate rows detected. "
            "They have been retained for investigation.",
            exact_duplicates,
        )

    if feature_target_duplicates:
        logger.warning(
            "%s repeated feature/target combinations detected. "
            "Investigate whether these are independent observations.",
            feature_target_duplicates,
        )

    missing_values = {
        feature: int(data[feature].isna().sum())
        for feature in FEATURES
    }

    feature_statistics = {}

    for feature in FEATURES:
        feature_statistics[feature] = {
            "mean": json_safe(data[feature].mean()),
            "median": json_safe(data[feature].median()),
            "minimum": json_safe(data[feature].min()),
            "maximum": json_safe(data[feature].max()),
            "missing": int(data[feature].isna().sum()),
        }

    quality_report = {
        "original_records": original_rows,
        "validated_records": int(len(data)),
        "removed_invalid_target_or_year": (
            invalid_target_rows + invalid_year_rows
        ),
        "removed_all_features_missing": removed_feature_rows,
        "exact_duplicate_rows": exact_duplicates,
        "repeated_feature_target_combinations": (
            feature_target_duplicates
        ),
        "missing_feature_values": missing_values,
        "feature_statistics": feature_statistics,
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


# =========================================================
# MODEL CANDIDATES
# =========================================================

def create_model_candidates():
    """
    Return candidate pipelines.

    All preprocessing is fitted independently inside
    each chronological training fold.
    """

    candidates = {

        "Random Forest": Pipeline([
            (
                "imputer",
                SimpleImputer(strategy="median"),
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
        ]),

        "Extra Trees": Pipeline([
            (
                "imputer",
                SimpleImputer(strategy="median"),
            ),
            (
                "classifier",
                ExtraTreesClassifier(
                    n_estimators=300,
                    max_depth=4,
                    min_samples_split=4,
                    min_samples_leaf=2,
                    class_weight="balanced",
                    random_state=RANDOM_STATE,
                    n_jobs=-1,
                ),
            ),
        ]),

        "Logistic Regression": Pipeline([
            (
                "imputer",
                SimpleImputer(strategy="median"),
            ),
            (
                "scaler",
                StandardScaler(),
            ),
            (
                "classifier",
                LogisticRegression(
                    class_weight="balanced",
                    max_iter=2000,
                    random_state=RANDOM_STATE,
                ),
            ),
        ]),
    }

    return candidates


# =========================================================
# BASELINE
# =========================================================

def create_baseline():

    return Pipeline([
        (
            "imputer",
            SimpleImputer(strategy="median"),
        ),
        (
            "classifier",
            DummyClassifier(
                strategy="most_frequent",
            ),
        ),
    ])


# =========================================================
# METRICS
# =========================================================

def calculate_metrics(
    actual,
    predicted,
    probabilities=None,
):
    """
    Calculate classification metrics.

    ROC-AUC and Brier score use predicted probabilities
    only when valid probability estimates are available.
    """

    actual = np.asarray(actual, dtype=int)
    predicted = np.asarray(predicted, dtype=int)

    metrics = {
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

    metrics["roc_auc_probability"] = None
    metrics["average_precision"] = None
    metrics["brier_score"] = None

    if probabilities is not None and len(set(actual)) == 2:

        probabilities = np.asarray(
            probabilities,
            dtype=float,
        )

        if (
            len(probabilities) == len(actual)
            and np.isfinite(probabilities).all()
        ):

            try:
                metrics["roc_auc_probability"] = float(
                    roc_auc_score(
                        actual,
                        probabilities,
                    )
                )

                metrics["average_precision"] = float(
                    average_precision_score(
                        actual,
                        probabilities,
                    )
                )

                metrics["brier_score"] = float(
                    brier_score_loss(
                        actual,
                        probabilities,
                    )
                )

            except ValueError:
                pass

    return metrics


# =========================================================
# CHRONOLOGICAL VALIDATION
# =========================================================

def evaluate_chronologically(data):
    """
    Compare multiple models using expanding-window validation.

    The split operates on unique years, not individual rows.
    Therefore, records from the same year stay together.

    Model selection uses mean fold balanced accuracy.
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

    candidates = create_model_candidates()

    results = {}

    # Separate chronological validation results per candidate.

    for model_name in candidates:

        logger.info(
            "Evaluating candidate: %s",
            model_name,
        )

        actual_values = []
        predictions_all = []
        probabilities_all = []

        fold_results = []
        skipped_folds = []

        for fold_number, (
            train_indices,
            test_indices,
        ) in enumerate(
            splitter.split(years),
            start=1,
        ):

            train_years = years[train_indices]
            test_years = years[test_indices]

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

            model = create_model_candidates()[model_name]

            model.fit(
                X_train,
                y_train,
            )

            predictions = model.predict(X_test)

            probabilities = None

            if hasattr(model, "predict_proba"):

                probability_matrix = model.predict_proba(
                    X_test
                )

                classifier = model.named_steps["classifier"]

                class_positions = np.where(
                    classifier.classes_ == 1
                )[0]

                if len(class_positions) == 1:
                    probabilities = probability_matrix[
                        :, class_positions[0]
                    ]

            actual_values.extend(
                y_test.tolist()
            )

            predictions_all.extend(
                predictions.tolist()
            )

            if probabilities is not None:
                probabilities_all.extend(
                    probabilities.tolist()
                )
            else:
                probabilities_all = None

            fold_metrics = calculate_metrics(
                y_test,
                predictions,
                probabilities,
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
                "metrics": fold_metrics,
            })

        if not actual_values:
            raise ValueError(
                f"No valid validation folds completed for {model_name}."
            )

        model_metrics = calculate_metrics(
            actual_values,
            predictions_all,
            probabilities_all,
        )

        fold_balanced_accuracies = [
            fold["metrics"]["balanced_accuracy"]
            for fold in fold_results
        ]

        results[model_name] = {
            "metrics": model_metrics,
            "fold_results": fold_results,
            "skipped_folds": skipped_folds,
            "mean_fold_balanced_accuracy": float(
                np.mean(fold_balanced_accuracies)
            ),
            "std_fold_balanced_accuracy": float(
                np.std(fold_balanced_accuracies)
            ),
            "validation_records": len(actual_values),
        }

    # -----------------------------------------------------
    # Majority-class baseline
    # -----------------------------------------------------

    baseline_actual = []
    baseline_predictions = []
    baseline_fold_results = []

    for fold_number, (
        train_indices,
        test_indices,
    ) in enumerate(
        splitter.split(years),
        start=1,
    ):

        train_years = years[train_indices]
        test_years = years[test_indices]

        train_data = data[
            data[GROUP_COLUMN].isin(train_years)
        ]

        test_data = data[
            data[GROUP_COLUMN].isin(test_years)
        ]

        if train_data[TARGET].nunique() < 1:
            continue

        baseline = create_baseline()

        baseline.fit(
            train_data[FEATURES],
            train_data[TARGET],
        )

        predictions = baseline.predict(
            test_data[FEATURES]
        )

        baseline_actual.extend(
            test_data[TARGET].tolist()
        )

        baseline_predictions.extend(
            predictions.tolist()
        )

        baseline_fold_results.append({
            "fold": fold_number,
            "training_years": train_years.tolist(),
            "validation_years": test_years.tolist(),
            "accuracy": float(
                accuracy_score(
                    test_data[TARGET],
                    predictions,
                )
            ),
            "balanced_accuracy": float(
                balanced_accuracy_score(
                    test_data[TARGET],
                    predictions,
                )
            ),
        })

    baseline_metrics = calculate_metrics(
        baseline_actual,
        baseline_predictions,
    )

    # -----------------------------------------------------
    # Select best candidate.
    # -----------------------------------------------------

    # Deterministic tie-breaker: candidate insertion order.
    best_model_name = max(
        results,
        key=lambda name: (
            results[name]["mean_fold_balanced_accuracy"]
        ),
    )

    return {
        "validation_method": (
            "Expanding-window chronological validation "
            "grouped by Year."
        ),

        "training_rule": (
            "Only earlier years are used for training."
        ),

        "number_of_splits": number_of_splits,

        "candidate_models": results,

        "selected_model": best_model_name,

        "selection_metric": (
            "Mean fold balanced accuracy"
        ),

        "selection_score": results[
            best_model_name
        ]["mean_fold_balanced_accuracy"],

        "majority_class_baseline": {
            "metrics": baseline_metrics,
            "fold_results": baseline_fold_results,
        },

        "validation_records": len(baseline_actual),

        "warning": (
            "Results are exploratory. The dataset is small, "
            "and its provenance and labels have not been "
            "independently verified."
        ),
    }


# =========================================================
# FINAL MODEL TRAINING
# =========================================================

def train_final_model(data, selected_model_name):
    """
    Train the selected algorithm on all validated records.

    This final model is not independently tested after fitting.
    """

    candidates = create_model_candidates()

    if selected_model_name not in candidates:
        raise ValueError(
            f"Unknown model: {selected_model_name}"
        )

    final_model = candidates[
        selected_model_name
    ]

    final_model.fit(
        data[FEATURES],
        data[TARGET],
    )

    return final_model


# =========================================================
# ATOMIC MODEL SAVE
# =========================================================

def save_model(model):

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


# =========================================================
# MODEL SANITY CHECK
# =========================================================

def validate_saved_model(model):
    """
    Check that the trained model can perform inference.

    This is not an accuracy test.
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
            "Invalid model output."
        )

    if int(prediction[0]) not in [0, 1]:
        raise RuntimeError(
            "Unexpected model class."
        )

    return int(prediction[0])


# =========================================================
# EVALUATION REPORT
# =========================================================

def build_report(
    data,
    quality_report,
    evaluation,
    sanity_prediction,
    selected_model_name,
):

    selected_result = evaluation[
        "candidate_models"
    ][selected_model_name]

    return {

        "project": "AapdaSetu AI",

        "model_version": MODEL_VERSION,

        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "model": {

            "selected_algorithm": selected_model_name,

            "selection_metric": evaluation[
                "selection_metric"
            ],

            "selection_score": evaluation[
                "selection_score"
            ],

            "features": FEATURES,

            "target": TARGET,

            "selected_model_validation_metrics": (
                selected_result["metrics"]
            ),

            "preprocessing": [
                "Median imputation",
                (
                    "Standard scaling for Logistic Regression"
                    if selected_model_name == "Logistic Regression"
                    else "No feature scaling"
                ),
            ],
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
                "Technical inference check only. "
                "It does not establish predictive accuracy."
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

            "Chronological validation does not establish "
            "geographic generalization.",

            "No independent external test dataset is available.",

            "Model selection scores are based on the same "
            "chronological validation procedure.",

            "Probability estimates are not calibrated for "
            "real-world risk interpretation.",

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
                "Independent data verification, external validation, "
                "probability calibration and operational testing "
                "are still required."
            ),
        },
    }


# =========================================================
# MAIN
# =========================================================

def main():

    print("=" * 70)
    print("AAPDASETU AI - MODEL TRAINING AND EVALUATION")
    print("=" * 70)

    # 1. Dataset loading.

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

    # 2. Dataset quality.

    print("\n[2/6] Dataset quality analysis...")

    print(
        json.dumps(
            json_safe(quality_report),
            indent=4,
        )
    )

    # 3. Chronological evaluation.

    print("\n[3/6] Comparing classification algorithms...")

    evaluation = evaluate_chronologically(
        data
    )

    for model_name, result in evaluation[
        "candidate_models"
    ].items():

        print(f"\n{model_name}:")

        print(
            "Accuracy:",
            round(result["metrics"]["accuracy"], 4),
        )

        print(
            "Balanced accuracy:",
            round(
                result["metrics"]["balanced_accuracy"],
                4,
            ),
        )

        print(
            "Precision:",
            round(result["metrics"]["precision"], 4),
        )

        print(
            "Recall:",
            round(result["metrics"]["recall"], 4),
        )

        print(
            "F1-score:",
            round(result["metrics"]["f1_score"], 4),
        )

        print(
            "Probability ROC-AUC:",
            result["metrics"]["roc_auc_probability"],
        )

        print(
            "Mean fold balanced accuracy:",
            round(
                result["mean_fold_balanced_accuracy"],
                4,
            ),
        )

    print("\nMajority-class baseline:")

    baseline_metrics = evaluation[
        "majority_class_baseline"
    ]["metrics"]

    for metric in [
        "accuracy",
        "balanced_accuracy",
        "precision",
        "recall",
        "f1_score",
    ]:

        print(
            f"{metric}: "
            f"{baseline_metrics[metric]:.4f}"
        )

    print("\nSelected model:")

    selected_model_name = evaluation[
        "selected_model"
    ]

    print(selected_model_name)

    print(
        "Selection score:",
        round(evaluation["selection_score"], 4),
    )

    print("\nFold results:")

    for model_name, result in evaluation[
        "candidate_models"
    ].items():

        print(f"\n{model_name}:")

        for fold in result["fold_results"]:

            print(
                f"Fold {fold['fold']} | "
                f"Train years: {fold['training_years']} | "
                f"Validation years: {fold['validation_years']} | "
                f"Balanced accuracy: "
                f"{fold['metrics']['balanced_accuracy']:.4f}"
            )

    # 4. Final model training.

    print("\n[4/6] Training selected final model...")

    final_model = train_final_model(
        data,
        selected_model_name,
    )

    print(
        f"Final algorithm: {selected_model_name}"
    )

    # 5. Sanity check and save.

    print("\n[5/6] Running model sanity check...")

    sanity_prediction = validate_saved_model(
        final_model
    )

    print(
        f"Sample prediction: {sanity_prediction}"
    )

    save_model(final_model)

    print(
        f"Model saved successfully: {MODEL_PATH}"
    )

    # 6. Evaluation report.

    print("\n[6/6] Generating evaluation report...")

    report = build_report(
        data=data,
        quality_report=quality_report,
        evaluation=evaluation,
        sanity_prediction=sanity_prediction,
        selected_model_name=selected_model_name,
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

    print("\n" + "=" * 70)
    print("TRAINING PIPELINE COMPLETED SUCCESSFULLY")
    print("=" * 70)

    print("\nImportant:")

    print(
        "The evaluation results are exploratory and do not "
        "establish real-world disaster forecasting accuracy."
    )

    print(
        "The selected model was chosen using chronological "
        "validation and then trained on all validated records."
    )

    print(
        "Use compatible dependency versions for training "
        "and backend inference."
    )


if __name__ == "__main__":
    main()
