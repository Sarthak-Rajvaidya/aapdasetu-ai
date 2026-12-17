
"""
============================================================
AAPDASETU AI
Multi-class disaster classification training pipeline.
============================================================

Run from Backend:
    python -m app.ml.train_model

Current supported dataset labels:
    No recorded event
    Flood
    Cyclone

Current model inputs:
    Rainfall
    Temperature
    Humidity

IMPORTANT LIMITATIONS:
    1. The supplied dataset currently has no earthquake records.
    2. Earthquake prediction is NOT trained by this script.
    3. Rainfall, temperature and humidity are insufficient
       to assess every disaster type.
    4. This is an academic prototype, not an official
       disaster forecasting or warning system.
    5. The dataset contains only 80 records and its
       provenance and labels require independent verification.

The saved model is a scikit-learn Pipeline. The updated
predictor.py must be adapted to consume its string classes.
"""

from pathlib import Path
from datetime import datetime, timezone
import json
import logging
import os
import platform
import tempfile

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
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

DATA_PATH = BASE_DIR / "india_disaster_dataset.csv"
MODEL_PATH = BASE_DIR / "disaster_model.pkl"
REPORT_PATH = BASE_DIR / "model_evaluation.json"

FEATURES = [
    "Rainfall",
    "Temperature",
    "Humidity",
]

TARGET = "Disaster_Type"
YEAR_COLUMN = "Year"

SUPPORTED_CLASSES = [
    "No recorded event",
    "Flood",
    "Cyclone",
]

RANDOM_STATE = 42
MAX_VALIDATION_SPLITS = 5

MODEL_VERSION = "4.0.0"

# Minimum number of records required for a class to be
# included in training. This is a technical safeguard,
# not a guarantee of statistical reliability.
MIN_CLASS_RECORDS = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("AapdaSetu-MultiHazard-Training")


# ============================================================
# JSON SERIALIZATION
# ============================================================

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


# ============================================================
# DISASTER LABEL NORMALIZATION
# ============================================================

def normalize_disaster_label(value):
    """
    Normalize dataset labels.

    Empty values, None, NaN and similar values are treated
    as No recorded event.

    This does NOT mean that no disaster actually occurred.
    It means only that the dataset records no event.
    """

    if pd.isna(value):
        return "No recorded event"

    normalized = str(value).strip().lower()

    if normalized in {
        "",
        "none",
        "nan",
        "null",
        "no disaster",
        "no event",
        "no recorded event",
    }:
        return "No recorded event"

    if normalized == "flood":
        return "Flood"

    if normalized == "cyclone":
        return "Cyclone"

    raise ValueError(
        f"Unsupported disaster label: {value!r}. "
        f"Supported labels: {SUPPORTED_CLASSES}. "
        "Do not silently convert unknown labels."
    )


# ============================================================
# DATASET VALIDATION
# ============================================================

def load_dataset():

    if not DATA_PATH.is_file():
        raise FileNotFoundError(
            f"Dataset not found: {DATA_PATH}"
        )

    logger.info(
        "Loading dataset: %s",
        DATA_PATH,
    )

    raw_data = pd.read_csv(DATA_PATH)

    if raw_data.empty:
        raise ValueError(
            "The dataset is empty."
        )

    required_columns = [
        YEAR_COLUMN,
        *FEATURES,
        TARGET,
    ]

    missing_columns = [
        column
        for column in required_columns
        if column not in raw_data.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required columns: {missing_columns}"
        )

    original_rows = len(raw_data)

    data = raw_data[
        required_columns
    ].copy()

    # --------------------------------------------------------
    # Normalize target labels before numeric conversion.
    # --------------------------------------------------------

    data[TARGET] = data[TARGET].apply(
        normalize_disaster_label
    )

    # --------------------------------------------------------
    # Validate year.
    # --------------------------------------------------------

    data[YEAR_COLUMN] = pd.to_numeric(
        data[YEAR_COLUMN],
        errors="coerce",
    )

    invalid_year_mask = (
        data[YEAR_COLUMN].isna()
        | ~np.isfinite(data[YEAR_COLUMN])
    )

    removed_invalid_years = int(
        invalid_year_mask.sum()
    )

    data = data.loc[
        ~invalid_year_mask
    ].copy()

    if data.empty:
        raise ValueError(
            "No valid records remain after year validation."
        )

    if (
        data[YEAR_COLUMN] % 1 != 0
    ).any():
        raise ValueError(
            "Year must contain integer values."
        )

    data[YEAR_COLUMN] = (
        data[YEAR_COLUMN].astype(int)
    )

    # --------------------------------------------------------
    # Validate numeric features.
    # --------------------------------------------------------

    for feature in FEATURES:

        data[feature] = pd.to_numeric(
            data[feature],
            errors="coerce",
        )

        data[feature] = data[feature].replace(
            [np.inf, -np.inf],
            np.nan,
        )

    # Physical/application-level validation.
    # These are input validity limits, not disaster thresholds.

    if (
        data["Rainfall"].notna()
        & (
            (data["Rainfall"] < 0)
            | (data["Rainfall"] > 1000)
        )
    ).any():
        raise ValueError(
            "Rainfall must be between 0 and 1000 mm."
        )

    if (
        data["Temperature"].notna()
        & (
            (data["Temperature"] < -50)
            | (data["Temperature"] > 65)
        )
    ).any():
        raise ValueError(
            "Temperature must be between -50 and 65 °C."
        )

    if (
        data["Humidity"].notna()
        & (
            (data["Humidity"] < 0)
            | (data["Humidity"] > 100)
        )
    ).any():
        raise ValueError(
            "Humidity must be between 0 and 100%."
        )

    # --------------------------------------------------------
    # Remove records without any usable model feature.
    # --------------------------------------------------------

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
            "No usable feature records remain."
        )

    # --------------------------------------------------------
    # Verify class representation.
    # --------------------------------------------------------

    class_counts = (
        data[TARGET]
        .value_counts()
        .reindex(
            SUPPORTED_CLASSES,
            fill_value=0,
        )
    )

    if (class_counts < MIN_CLASS_RECORDS).any():
        insufficient = {
            label: int(count)
            for label, count in class_counts.items()
            if count < MIN_CLASS_RECORDS
        }

        raise ValueError(
            "Insufficient records for one or more classes: "
            f"{insufficient}. "
            "Obtain more verified observations before training."
        )

    if data[YEAR_COLUMN].nunique() < 3:
        raise ValueError(
            "At least three distinct years are required."
        )

    # --------------------------------------------------------
    # Sort chronologically.
    # --------------------------------------------------------

    data = data.sort_values(
        by=YEAR_COLUMN,
        kind="stable",
    ).reset_index(drop=True)

    # --------------------------------------------------------
    # Dataset quality diagnostics.
    # --------------------------------------------------------

    exact_duplicates = int(
        data.duplicated().sum()
    )

    repeated_feature_target_combinations = int(
        data.duplicated(
            subset=FEATURES + [TARGET]
        ).sum()
    )

    missing_values = {
        feature: int(
            data[feature].isna().sum()
        )
        for feature in FEATURES
    }

    feature_statistics = {}

    for feature in FEATURES:

        feature_statistics[feature] = {
            "mean": json_safe(
                data[feature].mean()
            ),
            "median": json_safe(
                data[feature].median()
            ),
            "minimum": json_safe(
                data[feature].min()
            ),
            "maximum": json_safe(
                data[feature].max()
            ),
            "missing": int(
                data[feature].isna().sum()
            ),
        }

    final_class_counts = {
        label: int(
            data[TARGET].value_counts().get(label, 0)
        )
        for label in SUPPORTED_CLASSES
    }

    quality_report = {

        "original_records": original_rows,

        "validated_records": int(len(data)),

        "removed_invalid_years": removed_invalid_years,

        "removed_all_features_missing": removed_feature_rows,

        "exact_duplicate_rows": exact_duplicates,

        "repeated_feature_target_combinations": (
            repeated_feature_target_combinations
        ),

        "missing_feature_values": missing_values,

        "feature_statistics": feature_statistics,

        "years": sorted(
            data[YEAR_COLUMN].unique().tolist()
        ),

        "class_distribution": final_class_counts,

        "unsupported_classes": [],

        "earthquake_records": int(
            (
                raw_data[TARGET]
                .astype(str)
                .str.strip()
                .str.lower()
                == "earthquake"
            ).sum()
        ),

        "data_quality_warning": (
            "Dataset source, event labels, observation dates, "
            "measurement periods and geographic representativeness "
            "must be independently verified."
        ),
    }

    logger.info(
        "Dataset validation completed: %s records.",
        len(data),
    )

    return data, quality_report


# ============================================================
# MODEL PIPELINE
# ============================================================

def create_model():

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


# ============================================================
# BASELINE
# ============================================================

def create_baseline():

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


# ============================================================
# CLASSIFICATION METRICS
# ============================================================

def calculate_metrics(actual, predicted):

    actual = np.asarray(actual)
    predicted = np.asarray(predicted)

    return {

        "accuracy": float(
            accuracy_score(
                actual,
                predicted,
            )
        ),

        "balanced_accuracy": float(
            balanced_accuracy_score(
                actual,
                predicted,
            )
        ),

        "macro_precision": float(
            precision_score(
                actual,
                predicted,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),

        "macro_recall": float(
            recall_score(
                actual,
                predicted,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),

        "macro_f1": float(
            f1_score(
                actual,
                predicted,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),

        "weighted_f1": float(
            f1_score(
                actual,
                predicted,
                labels=SUPPORTED_CLASSES,
                average="weighted",
                zero_division=0,
            )
        ),

        "confusion_matrix": confusion_matrix(
            actual,
            predicted,
            labels=SUPPORTED_CLASSES,
        ).tolist(),

        "classification_report": classification_report(
            actual,
            predicted,
            labels=SUPPORTED_CLASSES,
            target_names=SUPPORTED_CLASSES,
            output_dict=True,
            zero_division=0,
        ),
    }


# ============================================================
# CHRONOLOGICAL VALIDATION
# ============================================================

def evaluate_chronologically(data):
    """
    Expanding-window validation grouped by year.

    Records from the same year are never split between
    training and validation.

    Early folds may not contain every disaster class.
    This is reported rather than hidden.
    """

    years = np.sort(
        data[YEAR_COLUMN].unique()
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
        n_splits=number_of_splits
    )

    actual_all = []
    predicted_all = []

    baseline_actual_all = []
    baseline_predicted_all = []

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
            data[YEAR_COLUMN].isin(train_years)
        ]

        test_data = data[
            data[YEAR_COLUMN].isin(test_years)
        ]

        X_train = train_data[FEATURES]
        y_train = train_data[TARGET]

        X_test = test_data[FEATURES]
        y_test = test_data[TARGET]

        if y_train.nunique() < 2:

            skipped_folds.append({
                "fold": fold_number,
                "reason": (
                    "Training period contains fewer than "
                    "two disaster classes."
                ),
                "training_years": train_years.tolist(),
                "validation_years": test_years.tolist(),
            })

            continue

        model = create_model()

        model.fit(
            X_train,
            y_train,
        )

        predictions = model.predict(
            X_test
        )

        baseline = create_baseline()

        baseline.fit(
            X_train,
            y_train,
        )

        baseline_predictions = baseline.predict(
            X_test
        )

        actual_all.extend(
            y_test.tolist()
        )

        predicted_all.extend(
            predictions.tolist()
        )

        baseline_actual_all.extend(
            y_test.tolist()
        )

        baseline_predicted_all.extend(
            baseline_predictions.tolist()
        )

        fold_results.append({

            "fold": fold_number,

            "training_years": train_years.tolist(),

            "validation_years": test_years.tolist(),

            "training_records": int(
                len(train_data)
            ),

            "validation_records": int(
                len(test_data)
            ),

            "training_class_distribution": {
                label: int(
                    y_train.value_counts().get(label, 0)
                )
                for label in SUPPORTED_CLASSES
            },

            "validation_class_distribution": {
                label: int(
                    y_test.value_counts().get(label, 0)
                )
                for label in SUPPORTED_CLASSES
            },

            "model_metrics": calculate_metrics(
                y_test,
                predictions,
            ),

            "baseline_metrics": calculate_metrics(
                y_test,
                baseline_predictions,
            ),
        })

    if not actual_all:
        raise ValueError(
            "No valid chronological validation folds completed."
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

        "completed_folds": len(fold_results),

        "skipped_folds": skipped_folds,

        "fold_results": fold_results,

        "overall_model_metrics": calculate_metrics(
            actual_all,
            predicted_all,
        ),

        "majority_class_baseline_metrics": calculate_metrics(
            baseline_actual_all,
            baseline_predicted_all,
        ),

        "validation_records": len(actual_all),

        "warning": (
            "The dataset is small and may not represent "
            "future events or other geographic regions. "
            "These results are exploratory only."
        ),
    }


# ============================================================
# FINAL MODEL TRAINING
# ============================================================

def train_final_model(data):

    model = create_model()

    model.fit(
        data[FEATURES],
        data[TARGET],
    )

    return model


# ============================================================
# ATOMIC MODEL SAVE
# ============================================================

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


# ============================================================
# MODEL SANITY CHECK
# ============================================================

def validate_saved_model(model):

    sample = pd.DataFrame(
        [[
            100.0,
            30.0,
            70.0,
        ]],
        columns=FEATURES,
    )

    prediction = model.predict(
        sample
    )

    if len(prediction) != 1:
        raise RuntimeError(
            "Model returned an invalid prediction count."
        )

    predicted_class = str(
        prediction[0]
    )

    if predicted_class not in SUPPORTED_CLASSES:
        raise RuntimeError(
            f"Unexpected model class: {predicted_class}"
        )

    classifier_classes = (
        model.named_steps["classifier"].classes_
    )

    if set(classifier_classes) != set(
        data_classes_for_validation
    ):
        raise RuntimeError(
            "Model class validation failed."
        )

    return predicted_class


# ============================================================
# EVALUATION REPORT
# ============================================================

def build_report(
    data,
    quality_report,
    evaluation,
    sanity_prediction,
    model,
):

    classifier = model.named_steps["classifier"]

    return {

        "project": "AapdaSetu AI",

        "model_version": MODEL_VERSION,

        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "model": {

            "algorithm": "RandomForestClassifier",

            "features": FEATURES,

            "target": TARGET,

            "classes": [
                str(value)
                for value in classifier.classes_
            ],

            "validation_metrics": (
                evaluation["overall_model_metrics"]
            ),

            "baseline_metrics": (
                evaluation["majority_class_baseline_metrics"]
            ),

            "preprocessing": [
                "Median imputation",
            ],
        },

        "dataset": {

            "filename": DATA_PATH.name,

            "records": int(len(data)),

            "years": sorted(
                data[YEAR_COLUMN].unique().tolist()
            ),

            "quality": quality_report,
        },

        "evaluation": evaluation,

        "model_sanity_check": {

            "completed": True,

            "sample_prediction": sanity_prediction,

            "note": (
                "Technical inference check only. "
                "It does not establish forecasting accuracy."
            ),
        },

        "environment": {

            "python_version": platform.python_version(),

            "scikit_learn_version": sklearn.__version__,

            "numpy_version": np.__version__,

            "pandas_version": pd.__version__,

            "joblib_version": joblib.__version__,
        },

        "supported_disaster_classes": SUPPORTED_CLASSES,

        "unsupported_disaster_classes": [
            "Earthquake",
            "Landslide",
            "Heatwave",
            "Drought",
        ],

        "limitations": [

            "Only 80 records are currently available.",

            "The dataset contains only Flood and Cyclone "
            "as recorded disaster types.",

            "The dataset contains no earthquake records.",

            "The dataset does not contain the seismic "
            "measurements required for earthquake shaking assessment.",

            "Only rainfall, temperature and humidity are used.",

            "Rainfall accumulation duration is not documented.",

            "Dataset provenance and event labels have not "
            "been independently verified.",

            "The negative class means no recorded event in "
            "the supplied dataset, not guaranteed absence of disaster.",

            "Chronological validation does not establish "
            "geographic generalization.",

            "No independent external test dataset is available.",

            "Model probabilities are not calibrated for "
            "real-world disaster risk.",

            "The final model is trained on all validated records.",

            "The system must not be used as an official warning "
            "or emergency decision system.",
        ],

        "earthquake_assessment": {

            "status": "Not trained",

            "reason": (
                "No earthquake-labelled records or seismic "
                "features are available in the supplied dataset."
            ),

            "future_required_features": [
                "Seismic magnitude",
                "Earthquake depth",
                "Epicentral distance",
                "Peak ground acceleration",
                "Peak ground velocity",
                "Seismic intensity or station observations",
            ],

            "intended_future_function": (
                "Seismic event detection and ground-shaking "
                "or impact assessment, not exact earthquake "
                "occurrence prediction."
            ),
        },

        "intended_use": (
            "Academic multi-class disaster classification "
            "prototype using the currently available dataset."
        ),

        "production_readiness": {

            "status": "Not established",

            "reason": (
                "Independent data verification, more observations, "
                "hazard-specific inputs, external validation, "
                "probability calibration and operational testing "
                "are required."
            ),
        },
    }


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 70)
    print("AAPDASETU AI - MULTI-CLASS DISASTER MODEL TRAINING")
    print("=" * 70)

    # 1. Load and validate.

    print("\n[1/6] Loading and validating dataset...")

    data, quality_report = load_dataset()

    print(
        f"Validated records: {len(data)}"
    )

    print(
        f"Available years: {data[YEAR_COLUMN].nunique()}"
    )

    print(
        f"Features: {FEATURES}"
    )

    print("\nDisaster class distribution:")

    print(
        data[TARGET]
        .value_counts()
        .reindex(
            SUPPORTED_CLASSES,
            fill_value=0,
        )
        .to_string()
    )

    # 2. Quality report.

    print("\n[2/6] Dataset quality analysis...")

    print(
        json.dumps(
            json_safe(quality_report),
            indent=4,
        )
    )

    # 3. Chronological validation.

    print("\n[3/6] Running chronological validation...")

    evaluation = evaluate_chronologically(
        data
    )

    print("\nOverall model metrics:")

    for metric, value in evaluation[
        "overall_model_metrics"
    ].items():

        if isinstance(value, (int, float)):
            print(
                f"{metric}: {value:.4f}"
            )

    print("\nMajority-class baseline metrics:")

    for metric, value in evaluation[
        "majority_class_baseline_metrics"
    ].items():

        if isinstance(value, (int, float)):
            print(
                f"{metric}: {value:.4f}"
            )

    print("\nFold results:")

    for fold in evaluation["fold_results"]:

        print(
            f"\nFold {fold['fold']}"
        )

        print(
            "Training years:",
            fold["training_years"],
        )

        print(
            "Validation years:",
            fold["validation_years"],
        )

        print(
            "Balanced accuracy:",
            round(
                fold["model_metrics"]["balanced_accuracy"],
                4,
            ),
        )

        print(
            "Macro F1:",
            round(
                fold["model_metrics"]["macro_f1"],
                4,
            ),
        )

    if evaluation["skipped_folds"]:
        print("\nSkipped folds:")
        print(
            json.dumps(
                evaluation["skipped_folds"],
                indent=4,
            )
        )

    # 4. Train final model.

    print("\n[4/6] Training final multi-class model...")

    final_model = train_final_model(
        data
    )

    print(
        "Model classes:",
        final_model.named_steps[
            "classifier"
        ].classes_.tolist(),
    )

    # 5. Sanity check and save.

    print("\n[5/6] Running model sanity check...")

    global data_classes_for_validation

    data_classes_for_validation = (
        final_model.named_steps[
            "classifier"
        ].classes_
    )

    sanity_prediction = validate_saved_model(
        final_model
    )

    print(
        "Sample classification:",
        sanity_prediction,
    )

    save_model(
        final_model
    )

    print(
        f"Model saved: {MODEL_PATH}"
    )

    # 6. Evaluation report.

    print("\n[6/6] Generating evaluation report...")

    report = build_report(
        data=data,
        quality_report=quality_report,
        evaluation=evaluation,
        sanity_prediction=sanity_prediction,
        model=final_model,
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
    print("MULTI-CLASS TRAINING COMPLETED")
    print("=" * 70)

    print(
        "\nSupported classes:",
        ", ".join(SUPPORTED_CLASSES),
    )

    print(
        "\nEarthquake assessment is not trained. "
        "Verified seismic data is required."
    )

    print(
        "\nThis prototype does not generate official "
        "disaster warnings or guarantee safety."
    )


if __name__ == "__main__":
    main()
