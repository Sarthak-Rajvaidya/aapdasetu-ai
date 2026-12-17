
"""
============================================================
AAPDASETU AI - DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
Version: 2.1.0
============================================================

Endpoint:
    POST /api/predict

Current model features:
    Rainfall
    Temperature
    Humidity

Model output:
    0 = No elevated-risk pattern identified
    1 = Elevated-risk pattern identified

Model:
    RandomForestClassifier Pipeline

Training:
    Backend/app/ml/train_model.py

Model artifact:
    Backend/app/ml/disaster_model.pkl

IMPORTANT:
    This is a binary environmental classification model.
    It does not identify specific disasters.

    Rainfall duration is prepared as optional API context.
    It is NOT currently a trained model feature.

    This is an educational prototype, not an official
    emergency warning or forecasting system.
============================================================
"""

import logging
import math
import warnings

from pathlib import Path
from typing import Optional

import joblib
import pandas as pd
import sklearn

from fastapi import APIRouter, Depends, HTTPException
from sklearn.exceptions import InconsistentVersionWarning
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import get_current_user_optional
from app.db.database import get_db
from app.models import models
from app.schemas import schemas


# ============================================================
# LOGGING AND ROUTER
# ============================================================

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api",
    tags=["predictor"],
)


# ============================================================
# MODEL CONFIGURATION
# ============================================================

FEATURE_COLUMNS = [
    "Rainfall",
    "Temperature",
    "Humidity",
]

EXPECTED_MODEL_CLASSES = {0, 1}

EXPECTED_SKLEARN_VERSION = "1.8.0"

MODEL_VERSION = "2.1.0"

INPUT_LIMITS = {
    "rainfall": (0.0, 1000.0),
    "temperature": (-50.0, 65.0),
    "humidity": (0.0, 100.0),
}

ALLOWED_RAINFALL_DURATIONS = {
    1, 3, 6, 12, 24
}

DISCLAIMER = (
    "Educational assessment only. This system does not "
    "provide official disaster warnings or guarantee safety. "
    "The model uses a limited environmental dataset. "
    "Follow government and local-authority advisories."
)


# ============================================================
# MODEL STATE
# ============================================================

_model = None

_model_load_error = None

_model_path = None

_model_status = "not_loaded"


# ============================================================
# RESULT LABELS
# ============================================================

NO_ELEVATED_RISK = (
    "No Elevated-Risk Pattern Identified"
)

ELEVATED_RISK = (
    "Elevated Environmental Risk"
)


# ============================================================
# RECOMMENDATIONS
# ============================================================

_RECOMMENDATIONS = {

    0: [
        "Continue monitoring official weather and "
        "disaster-management advisories.",

        "Keep an emergency kit containing drinking water, "
        "food and essential medicines.",

        "Review your family emergency communication plan.",

        "Identify nearby safe locations and emergency services.",

        "Do not interpret this model result as confirmation "
        "that the area is safe.",
    ],

    1: [
        "Monitor official weather and disaster-management "
        "advisories frequently.",

        "Keep an emergency kit containing water, food, "
        "flashlights and essential medicines.",

        "Identify nearby safe locations and possible "
        "evacuation routes.",

        "Avoid unnecessary exposure to potentially hazardous "
        "environmental conditions.",

        "Follow instructions from local emergency authorities.",

        "Contact emergency services if an immediate threat "
        "is observed.",
    ],
}


# ============================================================
# RAINFALL REFERENCE INFORMATION
# ============================================================

"""
Informational 24-hour rainfall reference categories.

These categories are not model decision thresholds.

They are used only for contextual display when the user
explicitly supplies a 24-hour rainfall measurement period.

Verify official IMD definitions before using these values
in a public-facing warning system.
"""

RAINFALL_REFERENCE = [

    {
        "category": "Very Light Rain",
        "minimum_mm": 0.1,
        "maximum_mm": 2.4,
    },

    {
        "category": "Light Rain",
        "minimum_mm": 2.5,
        "maximum_mm": 15.5,
    },

    {
        "category": "Moderate Rain",
        "minimum_mm": 15.6,
        "maximum_mm": 64.4,
    },

    {
        "category": "Heavy Rain",
        "minimum_mm": 64.5,
        "maximum_mm": 115.5,
    },

    {
        "category": "Very Heavy Rain",
        "minimum_mm": 115.6,
        "maximum_mm": 204.4,
    },

    {
        "category": "Extremely Heavy Rain",
        "minimum_mm": 204.5,
        "maximum_mm": None,
    },

]


# ============================================================
# MODEL PATH RESOLUTION
# ============================================================

def resolve_model_path() -> Path:
    """
    Resolve the configured model path.

    Relative paths are resolved from the Backend directory.
    """

    configured_path = getattr(
        settings,
        "ML_MODEL_PATH",
        None,
    )

    if not configured_path:
        raise RuntimeError(
            "ML_MODEL_PATH is not configured."
        )

    path = Path(
        configured_path
    ).expanduser()

    if not path.is_absolute():

        backend_directory = (
            Path(__file__).resolve().parents[2]
        )

        path = backend_directory / path

    return path.resolve()


# ============================================================
# MODEL VALIDATION
# ============================================================

def validate_loaded_model(loaded_model):
    """
    Validate the trained model before making it available.
    """

    if not callable(
        getattr(loaded_model, "predict", None)
    ):
        raise ValueError(
            "Loaded model does not implement predict()."
        )

    model_features = getattr(
        loaded_model,
        "feature_names_in_",
        None,
    )

    if model_features is None:
        raise ValueError(
            "Model feature names are unavailable. "
            "Retrain using the expected training pipeline."
        )

    actual_features = list(
        model_features
    )

    if actual_features != FEATURE_COLUMNS:
        raise ValueError(
            "Model feature mismatch. "
            f"Expected {FEATURE_COLUMNS}, "
            f"received {actual_features}."
        )

    model_classes = getattr(
        loaded_model,
        "classes_",
        None,
    )

    if model_classes is None:
        raise ValueError(
            "Model class information is unavailable."
        )

    actual_classes = {
        int(value)
        for value in model_classes
    }

    if actual_classes != EXPECTED_MODEL_CLASSES:
        raise ValueError(
            "Unexpected model classes. "
            f"Expected {EXPECTED_MODEL_CLASSES}, "
            f"received {actual_classes}."
        )

    sample_input = pd.DataFrame(
        [[100.0, 30.0, 70.0]],
        columns=FEATURE_COLUMNS,
    )

    sample_prediction = loaded_model.predict(
        sample_input
    )

    if len(sample_prediction) != 1:
        raise ValueError(
            "Model sanity check returned an invalid output."
        )

    prediction_value = float(
        sample_prediction[0]
    )

    if (
        not math.isfinite(prediction_value)
        or prediction_value not in EXPECTED_MODEL_CLASSES
    ):
        raise ValueError(
            f"Unexpected model prediction: {prediction_value}"
        )

    logger.info(
        "Model validation completed. Features=%s Classes=%s",
        actual_features,
        actual_classes,
    )


# ============================================================
# MODEL LOADING
# ============================================================

def load_model():
    """
    Load the trained model and validate its compatibility.
    """

    global _model
    global _model_load_error
    global _model_path
    global _model_status

    _model = None
    _model_load_error = None
    _model_status = "loading"

    try:

        current_version = sklearn.__version__

        logger.info(
            "AapdaSetu model initialization started."
        )

        logger.info(
            "Installed scikit-learn version: %s",
            current_version,
        )

        if current_version != EXPECTED_SKLEARN_VERSION:
            raise RuntimeError(
                "Incompatible scikit-learn version. "
                f"Expected {EXPECTED_SKLEARN_VERSION}, "
                f"installed {current_version}."
            )

        model_path = resolve_model_path()

        _model_path = model_path

        if not model_path.is_file():
            raise FileNotFoundError(
                f"Model file not found: {model_path}"
            )

        logger.info(
            "Loading model: %s",
            model_path,
        )

        with warnings.catch_warnings(record=True) as caught:

            warnings.simplefilter("always")

            loaded_model = joblib.load(
                model_path
            )

        incompatible_warnings = [
            warning
            for warning in caught
            if issubclass(
                warning.category,
                InconsistentVersionWarning,
            )
        ]

        if incompatible_warnings:
            raise RuntimeError(
                "The model artifact was created with a "
                "different scikit-learn version. "
                "Retrain the model using the current environment."
            )

        validate_loaded_model(
            loaded_model
        )

        _model = loaded_model

        _model_status = "ready"

        _model_load_error = None

        logger.info(
            "AapdaSetu ML model loaded successfully."
        )

        logger.info(
            "Model version: %s",
            MODEL_VERSION,
        )

    except Exception as exc:

        _model = None

        _model_status = "unavailable"

        _model_load_error = str(exc)

        logger.exception(
            "AapdaSetu ML model loading failed."
        )


# ============================================================
# MODEL INITIALIZATION
# ============================================================

load_model()


# ============================================================
# INPUT VALIDATION
# ============================================================

def validate_inputs(
    data: schemas.PredictRequest,
) -> dict:
    """
    Validate the three existing model inputs.
    """

    raw_values = {
        "rainfall": data.rainfall,
        "temperature": data.temperature,
        "humidity": data.humidity,
    }

    validated_values = {}

    for field, value in raw_values.items():

        try:
            numeric_value = float(value)

        except (
            TypeError,
            ValueError,
            OverflowError,
        ):

            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be "
                    "a valid numeric value."
                ),
            )

        if not math.isfinite(numeric_value):

            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be "
                    "a finite number."
                ),
            )

        minimum, maximum = INPUT_LIMITS[field]

        if not minimum <= numeric_value <= maximum:

            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be "
                    f"between {minimum} and {maximum}."
                ),
            )

        validated_values[field] = numeric_value

    return validated_values


# ============================================================
# OPTIONAL RAINFALL DURATION
# ============================================================

def get_rainfall_duration(
    data: schemas.PredictRequest,
) -> Optional[int]:
    """
    Read optional rainfall duration.

    The current PredictRequest schema may not contain this
    field yet. getattr() preserves backward compatibility.

    Supported values:
        1, 3, 6, 12, 24 hours

    This value is contextual only. It is not a model feature.
    """

    raw_duration = getattr(
        data,
        "rainfall_duration_hours",
        None,
    )

    if raw_duration is None:
        return None

    try:
        duration = int(raw_duration)

    except (
        TypeError,
        ValueError,
        OverflowError,
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Rainfall duration must be a valid "
                "number of hours."
            ),
        )

    if duration not in ALLOWED_RAINFALL_DURATIONS:
        raise HTTPException(
            status_code=422,
            detail=(
                "Rainfall duration must be one of "
                "1, 3, 6, 12 or 24 hours."
            ),
        )

    return duration


# ============================================================
# MODEL INPUT PREPARATION
# ============================================================

def create_model_input(
    values: dict,
) -> pd.DataFrame:
    """
    Prepare the exact three features used during training.

    Do not add rainfall duration until the model has been
    retrained with that feature.
    """

    return pd.DataFrame(
        [[
            values["rainfall"],
            values["temperature"],
            values["humidity"],
        ]],
        columns=FEATURE_COLUMNS,
    )


# ============================================================
# ML PREDICTION
# ============================================================

def get_model_prediction(
    input_df: pd.DataFrame,
) -> int:
    """
    Execute binary ML prediction.

    0 = No elevated-risk pattern identified.
    1 = Elevated-risk pattern identified.
    """

    if _model is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is unavailable. "
                "Check backend model configuration."
            ),
        )

    try:

        raw_prediction = _model.predict(
            input_df
        )[0]

        prediction_value = float(
            raw_prediction
        )

        if not math.isfinite(prediction_value):
            raise ValueError(
                "Model returned a non-finite prediction."
            )

        if prediction_value not in EXPECTED_MODEL_CLASSES:
            raise ValueError(
                f"Unexpected prediction: {raw_prediction}"
            )

        return int(prediction_value)

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "ML inference failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Prediction could not be completed. "
                "Check backend logs."
            ),
        ) from exc


# ============================================================
# MODEL CONFIDENCE
# ============================================================

def get_model_confidence(
    input_df: pd.DataFrame,
    prediction: int,
) -> Optional[float]:
    """
    Confidence is intentionally unavailable.

    Uncalibrated Random Forest probabilities must not be
    presented as real-world disaster probabilities.

    Keep None until appropriate calibration and independent
    evaluation have been performed.
    """

    return None


# ============================================================
# BINARY RISK LABEL
# ============================================================

def determine_disaster_type(
    prediction: int,
) -> str:
    """
    Retain the existing disaster_type response field
    for frontend compatibility.

    This classifier does not identify specific disasters.
    """

    if prediction == 1:
        return ELEVATED_RISK

    return NO_ELEVATED_RISK


# ============================================================
# RISK INTERPRETATION
# ============================================================

def generate_interpretation(
    prediction: int,
) -> str:

    if prediction == 1:

        return (
            "The trained machine-learning model identified "
            "an elevated-risk pattern from the supplied "
            "environmental inputs. This result does not "
            "confirm a specific disaster or constitute an "
            "official emergency warning. Monitor verified "
            "local weather and disaster-management advisories."
        )

    return (
        "The trained machine-learning model did not identify "
        "an elevated-risk pattern from the supplied inputs. "
        "This result does not guarantee that conditions are "
        "safe or that a disaster cannot occur. Continue "
        "monitoring official weather and disaster-management "
        "advisories."
    )


# ============================================================
# RAINFALL REFERENCE CLASSIFICATION
# ============================================================

def classify_24_hour_rainfall(
    rainfall: float,
) -> Optional[str]:
    """
    Find the matching informational 24-hour rainfall band.
    """

    for item in RAINFALL_REFERENCE:

        minimum = item["minimum_mm"]
        maximum = item["maximum_mm"]

        if rainfall < minimum:
            continue

        if maximum is None or rainfall <= maximum:
            return item["category"]

    if rainfall == 0:
        return "No Rainfall Recorded"

    return None


# ============================================================
# ENVIRONMENTAL PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    values: dict,
    rainfall_duration_hours: Optional[int] = None,
) -> list:
    """
    Generate contextual descriptions.

    No arbitrary universal disaster thresholds are applied.
    """

    rainfall = values["rainfall"]
    temperature = values["temperature"]
    humidity = values["humidity"]

    # Rainfall interpretation depends on measurement duration.

    if rainfall_duration_hours == 24:

        rainfall_category = classify_24_hour_rainfall(
            rainfall
        )

        rainfall_status = (
            rainfall_category or "Reference unavailable"
        )

        rainfall_interpretation = (
            "The supplied rainfall is reported over 24 hours. "
            "Its category is an informational reference only "
            "and is not an official local warning or model "
            "prediction."
        )

    elif rainfall_duration_hours is not None:

        rainfall_status = "Duration recorded"

        rainfall_interpretation = (
            f"Rainfall was measured over "
            f"{rainfall_duration_hours} hour(s). "
            "The available reference categories in this "
            "prototype are for 24-hour accumulation and "
            "cannot be directly applied."
        )

    else:

        rainfall_status = "Duration unknown"

        rainfall_interpretation = (
            "Rainfall accumulation duration is not available. "
            "A meaningful comparison with 24-hour rainfall "
            "reference categories cannot be established."
        )

    return [

        {
            "parameter": "Rainfall",
            "value": rainfall,
            "unit": "mm",
            "status": rainfall_status,
            "interpretation": rainfall_interpretation,
        },

        {
            "parameter": "Temperature",
            "value": temperature,
            "unit": "°C",
            "status": "Informational",
            "interpretation": (
                "Ambient temperature recorded. Heat-related "
                "risk assessment requires location, exposure "
                "duration, humidity and suitable heat-health "
                "criteria."
            ),
        },

        {
            "parameter": "Humidity",
            "value": humidity,
            "unit": "%",
            "status": "Informational",
            "interpretation": (
                "Relative humidity recorded. Humidity alone "
                "does not establish a flood, cyclone, storm "
                "or other disaster warning."
            ),
        },

    ]


# ============================================================
# RAINFALL REFERENCE RESPONSE
# ============================================================

def generate_rainfall_reference(
    values: dict,
    rainfall_duration_hours: Optional[int] = None,
) -> list:
    """
    Return reference categories without treating them as
    model decision thresholds.
    """

    result = []

    for item in RAINFALL_REFERENCE:

        result.append({

            "category": item["category"],

            "minimum_mm": item["minimum_mm"],

            "maximum_mm": item["maximum_mm"],

            "measurement_period": "24 hours",

            "applicability": (
                "Informational 24-hour reference only."
                if rainfall_duration_hours == 24
                else "Not directly comparable: input duration "
                     "is not 24 hours or is unknown."
            ),

            "input_value_mm": values["rainfall"],

        })

    return result


# ============================================================
# DATABASE HISTORY
# ============================================================

def save_prediction_history(
    db: Session,
    current_user,
    values: dict,
    prediction: int,
    disaster_type: str,
    confidence: Optional[float],
):
    """
    Save prediction history using the existing database model.
    """

    try:

        history = models.PredictionHistory(

            user_id=(
                current_user.id
                if current_user is not None
                else None
            ),

            rainfall=values["rainfall"],

            temperature=values["temperature"],

            humidity=values["humidity"],

            predicted_label=prediction,

            disaster_type=disaster_type,

            model_confidence=confidence,

        )

        db.add(history)

        db.commit()

        db.refresh(history)

        return history

    except SQLAlchemyError as exc:

        db.rollback()

        logger.exception(
            "Prediction history database operation failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "The prediction was generated, but its "
                "history could not be saved."
            ),
        ) from exc


# ============================================================
# PREDICTION ENDPOINT
# ============================================================

@router.post(
    "/predict",
    response_model=schemas.PredictResponse,
)
def predict(

    data: schemas.PredictRequest,

    db: Session = Depends(get_db),

    current_user=Depends(
        get_current_user_optional
    ),

):
    """
    AapdaSetu AI prediction endpoint.

    Processing:

        1. Check model availability.
        2. Validate environmental inputs.
        3. Read optional rainfall duration.
        4. Prepare trained model features.
        5. Execute ML inference.
        6. Generate risk interpretation.
        7. Generate parameter analysis.
        8. Generate rainfall references.
        9. Generate recommendations.
       10. Save prediction history.
       11. Return structured response.
    """

    # --------------------------------------------------------
    # 1. MODEL AVAILABILITY
    # --------------------------------------------------------

    if _model is None:

        logger.error(
            "Prediction rejected because model is unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is currently "
                "unavailable. Check model configuration "
                "and dependency compatibility."
            ),
        )

    # --------------------------------------------------------
    # 2. ENVIRONMENTAL INPUT VALIDATION
    # --------------------------------------------------------

    values = validate_inputs(
        data
    )

    # --------------------------------------------------------
    # 3. OPTIONAL RAINFALL DURATION
    # --------------------------------------------------------

    rainfall_duration_hours = get_rainfall_duration(
        data
    )

    # --------------------------------------------------------
    # 4. MODEL INPUT PREPARATION
    # --------------------------------------------------------

    input_df = create_model_input(
        values
    )

    # --------------------------------------------------------
    # 5. ML PREDICTION
    # --------------------------------------------------------

    prediction = get_model_prediction(
        input_df
    )

    # --------------------------------------------------------
    # 6. MODEL CONFIDENCE
    # --------------------------------------------------------

    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # --------------------------------------------------------
    # 7. RESULT LABEL
    # --------------------------------------------------------

    disaster_type = determine_disaster_type(
        prediction
    )

    # --------------------------------------------------------
    # 8. RISK INTERPRETATION
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        prediction
    )

    # --------------------------------------------------------
    # 9. PARAMETER ANALYSIS
    # --------------------------------------------------------

    parameter_analysis = generate_parameter_analysis(
        values,
        rainfall_duration_hours,
    )

    # --------------------------------------------------------
    # 10. RAINFALL REFERENCE
    # --------------------------------------------------------

    rainfall_reference = generate_rainfall_reference(
        values,
        rainfall_duration_hours,
    )

    # --------------------------------------------------------
    # 11. RECOMMENDATIONS
    # --------------------------------------------------------

    recommended_steps = _RECOMMENDATIONS[
        prediction
    ]

    # --------------------------------------------------------
    # 12. DATABASE HISTORY
    # --------------------------------------------------------

    save_prediction_history(
        db=db,
        current_user=current_user,
        values=values,
        prediction=prediction,
        disaster_type=disaster_type,
        confidence=confidence,
    )

    # --------------------------------------------------------
    # 13. RESPONSE
    # --------------------------------------------------------

    logger.info(
        "Prediction completed. "
        "Prediction=%s ModelVersion=%s "
        "RainfallDuration=%s",
        prediction,
        MODEL_VERSION,
        rainfall_duration_hours,
    )

    return schemas.PredictResponse(

        prediction_label=prediction,

        disaster_type=disaster_type,

        model_confidence=confidence,

        risk_interpretation=risk_interpretation,

        recommended_steps=recommended_steps,

        parameter_analysis=parameter_analysis,

        rainfall_reference=rainfall_reference,

        disclaimer=DISCLAIMER,

    )
