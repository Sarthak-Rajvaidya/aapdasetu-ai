
"""
============================================================
AAPDASETU AI - MULTI-HAZARD PREDICTOR
File: Backend/app/ml/train_model.py

Purpose:
    Train and evaluate the supported disaster classification
    model using the existing India disaster dataset.

Current ML-supported classes:
    1. No recorded event
    2. Flood
    3. Cyclone

Input features:
    Rainfall
    Temperature
    Humidity

Validation:
    - Dataset structure and data types
    - Occurred and Disaster_Type consistency
    - Valid feature ranges
    - Minimum records per class
    - Chronological year-based validation
    - Comparison against majority-class baseline
    - Saved model sanity checks

Important:
    This is an educational prototype.
    It is NOT an official disaster forecasting or
    early-warning system.

Run from the Backend directory:
    python -m app.ml.train_model
============================================================
"""

import json
import logging
import os
import platform
import tempfile

from datetime import datetime, timezone
from pathlib import Path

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
# 1. CONFIGURATION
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
OCCURRED_COLUMN = "Occurred"

SUPPORTED_CLASSES = [
    "No recorded event",
    "Flood",
    "Cyclone",
]

RANDOM_STATE = 42
MAX_VALIDATION_SPLITS = 5

MODEL_VERSION = "5.0.0"

MIN_CLASS_RECORDS = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger(__name__)


# ============================================================
# 2. DATASET LABEL NORMALIZATION
# ============================================================

def normalize_disaster_label(value):
    """
    Convert dataset labels into the supported class names.

    Missing values and common representations of no event
    are normalized to 'No recorded event'.
    """

    if pd.isna(value):
        return "No recorded event"

    label = str(value).strip().lower()

    no_event_labels = {
        "",
        "none",
        "null",
        "nan",
        "no event",
        "no disaster",
        "no recorded event",
        "no recorded disaster",
        "normal",
        "0",
    }

    if label in no_event_labels:
        return "No recorded event"

    if label == "flood":
        return "Flood"

    if label == "cyclone":
        return "Cyclone"

    return str(value).strip()


# ============================================================
# 3. VALIDATE OCCURRED AND DISASTER_TYPE
# ============================================================

def validate_occurrence_consistency(data):
    """
    Validate whether Occurred and Disaster_Type agree.

    Expected mapping:

        Occurred = 0
            Disaster_Type = No recorded event

        Occurred = 1
            Disaster_Type = Flood or Cyclone

    Invalid or contradictory records are rejected.
    """

    if OCCURRED_COLUMN not in data.columns:
        raise ValueError(
            f"Dataset is missing required column: "
            f"{OCCURRED_COLUMN}"
        )

    occurred = pd.to_numeric(
        data[OCCURRED_COLUMN],
        errors="coerce",
    )

    if occurred.isna().any():
        raise ValueError(
            "Occurred contains missing or non-numeric values."
        )

    if not occurred.isin([0, 1]).all():
        raise ValueError(
            "Occurred must contain only 0 or 1."
        )

    data[OCCURRED_COLUMN] = occurred.astype(int)

    no_event_mask = (
        data[TARGET] == "No recorded event"
    )

    disaster_mask = data[TARGET].isin(
        ["Flood", "Cyclone"]
    )

    expected_no_event = (
        data[OCCURRED_COLUMN] == 0
    )

    expected_disaster = (
        data[OCCURRED_COLUMN] == 1
    )

    invalid_rows = (
        (no_event_mask & ~expected_no_event)
        |
        (disaster_mask & ~expected_disaster)
    )

    if invalid_rows.any():

        invalid_records = data.loc[
            invalid_rows,
            [YEAR_COLUMN, TARGET, OCCURRED_COLUMN],
        ]

        raise ValueError(
            "Dataset consistency error: Occurred and "
            "Disaster_Type do not match.\n"
            f"Invalid records:\n{invalid_records.to_string(index=False)}"
        )

    logger.info(
        "Occurred and Disaster_Type consistency validation passed."
    )

    return data


# ============================================================
# 4. LOAD AND VALIDATE DATASET
# ============================================================

def load_dataset():

    logger.info("Loading disaster dataset...")

    if not DATA_PATH.exists():
        raise FileNotFoundError(
            f"Dataset not found: {DATA_PATH}"
        )

    raw_data = pd.read_csv(DATA_PATH)

    if raw_data.empty:
        raise ValueError(
            "Dataset is empty."
        )

    required_columns = [
        YEAR_COLUMN,
        *FEATURES,
        TARGET,
        OCCURRED_COLUMN,
    ]

    missing_columns = [
        column
        for column in required_columns
        if column not in raw_data.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required dataset columns: "
            f"{missing_columns}"
        )

    logger.info(
        "Dataset loaded successfully: %s rows",
        len(raw_data),
    )

    # --------------------------------------------------------
    # Normalize disaster labels
    # --------------------------------------------------------

    raw_data[TARGET] = raw_data[TARGET].apply(
        normalize_disaster_label
    )

    unknown_labels = sorted(
        set(raw_data[TARGET].unique())
        - set(SUPPORTED_CLASSES)
    )

    if unknown_labels:
        raise ValueError(
            "Dataset contains unsupported disaster labels: "
            f"{unknown_labels}. "
            "This model currently supports only "
            f"{SUPPORTED_CLASSES}."
        )

    # --------------------------------------------------------
    # Validate occurrence consistency
    # --------------------------------------------------------

    raw_data = validate_occurrence_consistency(
        raw_data
    )

    # --------------------------------------------------------
    # Validate Year
    # --------------------------------------------------------

    raw_data[YEAR_COLUMN] = pd.to_numeric(
        raw_data[YEAR_COLUMN],
        errors="coerce",
    )

    if raw_data[YEAR_COLUMN].isna().any():
        raise ValueError(
            "Year contains missing or non-numeric values."
        )

    if not np.isfinite(
        raw_data[YEAR_COLUMN]
    ).all():
        raise ValueError(
            "Year contains infinite values."
        )

    if not (
        raw_data[YEAR_COLUMN]
        ==
        raw_data[YEAR_COLUMN].astype(int)
    ).all():
        raise ValueError(
            "Year must contain integer values."
        )

    raw_data[YEAR_COLUMN] = (
        raw_data[YEAR_COLUMN].astype(int)
    )

    # --------------------------------------------------------
    # Validate numerical features
    # --------------------------------------------------------

    for feature in FEATURES:

        raw_data[feature] = pd.to_numeric(
            raw_data[feature],
            errors="coerce",
        )

        raw_data[feature] = raw_data[feature].replace(
            [np.inf, -np.inf],
            np.nan,
        )

    # --------------------------------------------------------
    # Validate feature ranges
    # --------------------------------------------------------

    feature_limits = {
        "Rainfall": (0, 1000),
        "Temperature": (-50, 65),
        "Humidity": (0, 100),
    }

    for feature, limits in feature_limits.items():

        minimum, maximum = limits

        invalid_values = raw_data[
            feature
        ].notna() & (
            (raw_data[feature] < minimum)
            |
            (raw_data[feature] > maximum)
        )

        if invalid_values.any():

            raise ValueError(
                f"{feature} contains values outside "
                f"the accepted prototype range "
                f"{minimum} to {maximum}."
            )

    # --------------------------------------------------------
    # Dataset quality information before row removal
    # --------------------------------------------------------

    original_row_count = len(raw_data)

    missingness = (
        raw_data[required_columns]
        .isna()
        .sum()
        .to_dict()
    )

    duplicate_count = int(
        raw_data.duplicated().sum()
    )

    # --------------------------------------------------------
    # Remove rows where every model feature is missing
    # --------------------------------------------------------

    raw_data = raw_data.dropna(
        subset=FEATURES,
        how="all",
    ).copy()

    if raw_data.empty:
        raise ValueError(
            "No usable records remain after feature validation."
        )

    # --------------------------------------------------------
    # Check supported class counts
    # --------------------------------------------------------

    class_counts = (
        raw_data[TARGET]
        .value_counts()
        .to_dict()
    )

    for disaster_class in SUPPORTED_CLASSES:

        count = int(
            class_counts.get(disaster_class, 0)
        )

        if count < MIN_CLASS_RECORDS:

            raise ValueError(
                f"Class '{disaster_class}' has only "
                f"{count} records. At least "
                f"{MIN_CLASS_RECORDS} are required."
            )

    # --------------------------------------------------------
    # Chronological validation requirements
    # --------------------------------------------------------

    unique_years = sorted(
        raw_data[YEAR_COLUMN].unique().tolist()
    )

    if len(unique_years) < 3:
        raise ValueError(
            "At least three distinct years are required "
            "for chronological validation."
        )

    raw_data = raw_data.sort_values(
        YEAR_COLUMN
    ).reset_index(drop=True)

    # --------------------------------------------------------
    # Dataset quality report
    # --------------------------------------------------------

    state_count = None

    if "State" in raw_data.columns:
        state_count = int(
            raw_data["State"].nunique()
        )

    quality_report = {
        "original_records": int(original_row_count),
        "usable_records": int(len(raw_data)),
        "removed_records": int(
            original_row_count - len(raw_data)
        ),
        "duplicate_records": duplicate_count,
        "missing_values": {
            key: int(value)
            for key, value in missingness.items()
        },
        "class_distribution": {
            key: int(value)
            for key, value in class_counts.items()
        },
        "year_range": {
            "start": int(min(unique_years)),
            "end": int(max(unique_years)),
            "unique_years": [
                int(year)
                for year in unique_years
            ],
        },
        "state_count": state_count,
        "features": FEATURES,
        "target": TARGET,
        "occurrence_validation": "passed",
    }

    logger.info(
        "Dataset validation completed successfully."
    )

    logger.info(
        "Class distribution: %s",
        class_counts,
    )

    return raw_data, quality_report


# ============================================================
# 5. CREATE RANDOM FOREST MODEL
# ============================================================

def create_model():

    model = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(
                    strategy="median"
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
        ]
    )

    return model


# ============================================================
# 6. CREATE MAJORITY CLASS BASELINE
# ============================================================

def create_baseline():

    baseline = Pipeline(
        steps=[
            (
                "imputer",
                SimpleImputer(
                    strategy="median"
                ),
            ),
            (
                "classifier",
                DummyClassifier(
                    strategy="most_frequent"
                ),
            ),
        ]
    )

    return baseline


# ============================================================
# 7. CALCULATE EVALUATION METRICS
# ============================================================

def calculate_metrics(
    y_true,
    y_pred,
):

    report = classification_report(
        y_true,
        y_pred,
        labels=SUPPORTED_CLASSES,
        output_dict=True,
        zero_division=0,
    )

    matrix = confusion_matrix(
        y_true,
        y_pred,
        labels=SUPPORTED_CLASSES,
    )

    metrics = {
        "accuracy": float(
            accuracy_score(y_true, y_pred)
        ),
        "balanced_accuracy": float(
            balanced_accuracy_score(y_true, y_pred)
        ),
        "macro_precision": float(
            precision_score(
                y_true,
                y_pred,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),
        "macro_recall": float(
            recall_score(
                y_true,
                y_pred,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),
        "macro_f1": float(
            f1_score(
                y_true,
                y_pred,
                labels=SUPPORTED_CLASSES,
                average="macro",
                zero_division=0,
            )
        ),
        "weighted_f1": float(
            f1_score(
                y_true,
                y_pred,
                labels=SUPPORTED_CLASSES,
                average="weighted",
                zero_division=0,
            )
        ),
        "confusion_matrix": matrix.tolist(),
        "classification_report": report,
    }

    return metrics


# ============================================================
# 8. CHRONOLOGICAL YEAR-BASED VALIDATION
# ============================================================

def evaluate_chronologically(data):

    logger.info(
        "Starting chronological model evaluation..."
    )

    years = np.array(
        sorted(data[YEAR_COLUMN].unique())
    )

    number_of_splits = min(
        MAX_VALIDATION_SPLITS,
        len(years) - 1,
    )

    if number_of_splits < 2:
        raise ValueError(
            "Not enough distinct years for chronological "
            "cross-validation."
        )

    splitter = TimeSeriesSplit(
        n_splits=number_of_splits
    )

    model_fold_results = []
    baseline_fold_results = []

    skipped_folds = []

    X = data[FEATURES]
    y = data[TARGET]

    for fold_number, (
        train_year_indices,
        validation_year_indices,
    ) in enumerate(
        splitter.split(years),
        start=1,
    ):

        train_years = years[
            train_year_indices
        ]

        validation_years = years[
            validation_year_indices
        ]

        train_data = data[
            data[YEAR_COLUMN].isin(train_years)
        ]

        validation_data = data[
            data[YEAR_COLUMN].isin(validation_years)
        ]

        X_train = train_data[FEATURES]
        y_train = train_data[TARGET]

        X_validation = validation_data[FEATURES]
        y_validation = validation_data[TARGET]

        training_classes = set(
            y_train.unique()
        )

        validation_classes = set(
            y_validation.unique()
        )

        # A classifier cannot learn classes absent from
        # its training portion.
        if len(training_classes) < 2:

            skipped_folds.append({
                "fold": fold_number,
                "reason": (
                    "Training data contained fewer than "
                    "two classes."
                ),
                "training_years": [
                    int(year)
                    for year in train_years
                ],
            })

            continue

        if len(validation_data) == 0:
            continue

        logger.info(
            "Evaluating fold %s | Train years: %s | "
            "Validation years: %s",
            fold_number,
            train_years.tolist(),
            validation_years.tolist(),
        )

        # ----------------------------------------------------
        # Random Forest
        # ----------------------------------------------------

        model = create_model()

        model.fit(
            X_train,
            y_train,
        )

        model_predictions = model.predict(
            X_validation
        )

        model_metrics = calculate_metrics(
            y_validation,
            model_predictions,
        )

        model_fold_results.append({
            "fold": fold_number,
            "training_years": [
                int(year)
                for year in train_years
            ],
            "validation_years": [
                int(year)
                for year in validation_years
            ],
            "training_records": int(len(train_data)),
            "validation_records": int(len(validation_data)),
            "metrics": model_metrics,
        })

        # ----------------------------------------------------
        # Majority-class baseline
        # ----------------------------------------------------

        baseline = create_baseline()

        baseline.fit(
            X_train,
            y_train,
        )

        baseline_predictions = baseline.predict(
            X_validation
        )

        baseline_metrics = calculate_metrics(
            y_validation,
            baseline_predictions,
        )

        baseline_fold_results.append({
            "fold": fold_number,
            "metrics": baseline_metrics,
        })

    if not model_fold_results:
        raise RuntimeError(
            "No valid chronological evaluation folds "
            "could be completed."
        )

    # --------------------------------------------------------
    # Aggregate fold metrics
    # --------------------------------------------------------

    metric_names = [
        "accuracy",
        "balanced_accuracy",
        "macro_precision",
        "macro_recall",
        "macro_f1",
        "weighted_f1",
    ]

    def aggregate_results(fold_results):

        aggregated = {}

        for metric_name in metric_names:

            values = [
                result["metrics"][metric_name]
                for result in fold_results
            ]

            aggregated[metric_name] = {
                "mean": float(np.mean(values)),
                "standard_deviation": float(
                    np.std(values)
                ),
            }

        return aggregated

    evaluation = {
        "validation_method": (
            "Expanding chronological validation "
            "using year-based TimeSeriesSplit"
        ),
        "total_folds": int(number_of_splits),
        "completed_folds": int(
            len(model_fold_results)
        ),
        "skipped_folds": skipped_folds,
        "random_forest": {
            "aggregate_metrics": aggregate_results(
                model_fold_results
            ),
            "fold_results": model_fold_results,
        },
        "majority_baseline": {
            "aggregate_metrics": aggregate_results(
                baseline_fold_results
            ),
            "fold_results": baseline_fold_results,
        },
    }

    logger.info(
        "Chronological evaluation completed."
    )

    return evaluation


# ============================================================
# 9. TRAIN FINAL MODEL
# ============================================================

def train_final_model(data):

    logger.info(
        "Training final Random Forest model..."
    )

    X = data[FEATURES]
    y = data[TARGET]

    model = create_model()

    model.fit(
        X,
        y,
    )

    logger.info(
        "Final model training completed."
    )

    return model


# ============================================================
# 10. VALIDATE FINAL MODEL
# ============================================================

def validate_saved_model(model):

    """
    Perform a basic sanity check before saving.

    This confirms:
        - The pipeline can make a prediction.
        - The predicted class is supported.
        - All supported classes exist in the classifier.
    """

    sample = pd.DataFrame(
        [[100.0, 30.0, 70.0]],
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

    classifier_classes = set(
        model.named_steps[
            "classifier"
        ].classes_
    )

    if classifier_classes != set(SUPPORTED_CLASSES):
        raise RuntimeError(
            "Model does not contain all supported classes. "
            f"Found: {classifier_classes}"
        )

    logger.info(
        "Model sanity check passed. Sample prediction: %s",
        predicted_class,
    )

    return predicted_class


# ============================================================
# 11. SAVE MODEL SAFELY
# ============================================================

def save_model(model):

    """
    Save using a temporary file and atomic replacement.

    This prevents a failed save from partially overwriting
    the previous model file.
    """

    MODEL_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temporary_path = MODEL_PATH.with_name(
        MODEL_PATH.stem + ".tmp"
    )

    try:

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

        if temporary_path.exists():
            temporary_path.unlink()

    logger.info(
        "Model saved successfully: %s",
        MODEL_PATH,
    )


# ============================================================
# 12. BUILD EVALUATION REPORT
# ============================================================

def build_report(
    data,
    quality_report,
    evaluation,
    sanity_prediction,
):

    class_distribution = (
        data[TARGET]
        .value_counts()
        .to_dict()
    )

    report = {
        "project": "AapdaSetu AI",

        "model": {
            "name": "Random Forest Classifier",
            "version": MODEL_VERSION,
            "features": FEATURES,
            "target": TARGET,
            "supported_classes": SUPPORTED_CLASSES,
            "sample_sanity_prediction": sanity_prediction,
        },

        "dataset": {
            "file": DATA_PATH.name,
            "quality": quality_report,
            "class_distribution": {
                key: int(value)
                for key, value in class_distribution.items()
            },
        },

        "evaluation": evaluation,

        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "pandas_version": pd.__version__,
            "numpy_version": np.__version__,
            "scikit_learn_version": sklearn.__version__,
            "joblib_version": joblib.__version__,
        },

        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),

        "limitations": [
            (
                "The dataset contains a limited number "
                "of records and geographic regions."
            ),
            (
                "Dataset provenance and label accuracy "
                "must be independently verified."
            ),
            (
                "Rainfall accumulation period and units "
                "must be documented."
            ),
            (
                "The model uses only rainfall, temperature "
                "and humidity."
            ),
            (
                "Chronological validation on this dataset "
                "does not establish real-world forecasting "
                "accuracy."
            ),
            (
                "The model currently supports only Flood, "
                "Cyclone and No recorded event."
            ),
            (
                "Earthquake, Landslide, Heatwave and Drought "
                "are not trained classification outputs."
            ),
            (
                "Earthquakes cannot be forecast using "
                "weather measurements."
            ),
            (
                "Model probabilities are not calibrated "
                "and must not be interpreted as official "
                "disaster risk probabilities."
            ),
            (
                "This project is an educational prototype "
                "and is not an official disaster warning "
                "or forecasting system."
            ),
        ],

        "future_development": {
            "earthquake": [
                "Earthquake magnitude",
                "Focal depth",
                "Epicentral distance",
                "Peak ground acceleration",
                "Peak ground velocity",
                "Seismic intensity and station observations",
            ],
            "flood": [
                "River water level",
                "Rainfall accumulation over defined periods",
                "Soil moisture",
                "Drainage and catchment information",
            ],
            "cyclone": [
                "Wind speed",
                "Atmospheric pressure",
                "Storm track",
                "Sea surface temperature",
            ],
            "landslide": [
                "Slope angle",
                "Soil moisture",
                "Antecedent rainfall",
                "Geological information",
            ],
            "heatwave": [
                "Maximum temperature",
                "Consecutive hot days",
                "Heat index",
            ],
            "drought": [
                "Rainfall deficit",
                "Soil moisture",
                "Vegetation condition",
                "Reservoir levels",
            ],
        },

        "production_readiness": {
            "status": "Educational prototype",
            "official_warning_capability": False,
            "independent_external_validation": False,
            "probability_calibration": False,
            "six_hazard_ml_training": False,
        },
    }

    return report


# ============================================================
# 13. SAVE EVALUATION REPORT
# ============================================================

def save_report(report):

    REPORT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with open(
        REPORT_PATH,
        "w",
        encoding="utf-8",
    ) as file:

        json.dump(
            report,
            file,
            indent=4,
            ensure_ascii=False,
        )

    logger.info(
        "Evaluation report saved: %s",
        REPORT_PATH,
    )


# ============================================================
# 14. MAIN TRAINING PIPELINE
# ============================================================

def main():

    print("\n")
    print("=" * 65)
    print("          AAPDASETU AI - MODEL TRAINING")
    print("=" * 65)

    # --------------------------------------------------------
    # Step 1: Load and validate dataset
    # --------------------------------------------------------

    data, quality_report = load_dataset()

    print("\nDATASET QUALITY")
    print("-" * 65)

    print(
        json.dumps(
            quality_report,
            indent=4,
        )
    )

    # --------------------------------------------------------
    # Step 2: Chronological evaluation
    # --------------------------------------------------------

    evaluation = evaluate_chronologically(
        data
    )

    print("\nCHRONOLOGICAL EVALUATION")
    print("-" * 65)

    print(
        json.dumps(
            evaluation["random_forest"][
                "aggregate_metrics"
            ],
            indent=4,
        )
    )

    print("\nMAJORITY CLASS BASELINE")
    print("-" * 65)

    print(
        json.dumps(
            evaluation["majority_baseline"][
                "aggregate_metrics"
            ],
            indent=4,
        )
    )

    # --------------------------------------------------------
    # Step 3: Train final model
    # --------------------------------------------------------

    final_model = train_final_model(
        data
    )

    # --------------------------------------------------------
    # Step 4: Validate model
    # --------------------------------------------------------

    sanity_prediction = validate_saved_model(
        final_model
    )

    # --------------------------------------------------------
    # Step 5: Save model
    # --------------------------------------------------------

    save_model(
        final_model
    )

    # --------------------------------------------------------
    # Step 6: Build and save evaluation report
    # --------------------------------------------------------

    report = build_report(
        data=data,
        quality_report=quality_report,
        evaluation=evaluation,
        sanity_prediction=sanity_prediction,
    )

    save_report(
        report
    )

    # --------------------------------------------------------
    # Step 7: Completion summary
    # --------------------------------------------------------

    print("\n")
    print("=" * 65)
    print("             TRAINING COMPLETED")
    print("=" * 65)

    print(
        f"\nDataset records: {len(data)}"
    )

    print(
        f"Supported classes: {SUPPORTED_CLASSES}"
    )

    print(
        f"Features: {FEATURES}"
    )

    print(
        f"Completed validation folds: "
        f"{evaluation['completed_folds']}"
    )

    print(
        f"\nModel saved at:\n{MODEL_PATH}"
    )

    print(
        f"\nEvaluation report saved at:\n{REPORT_PATH}"
    )

    print("\nImportant:")
    print(
        "This model is an educational prototype, "
        "not an official disaster forecasting system."
    )

    print("\n" + "=" * 65)


# ============================================================
# 15. SCRIPT ENTRY POINT
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        logger.exception(
            "MODEL TRAINING FAILED: %s",
            error,
        )

        raise
