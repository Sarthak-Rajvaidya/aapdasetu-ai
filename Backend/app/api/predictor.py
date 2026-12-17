
"""
============================================================
AAPDASETU AI - DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
Version: 2.0.0
============================================================

Endpoint:
    POST /api/predict

Features:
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
    It does not independently identify specific disasters.

    It is an educational prototype, not an official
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

MODEL_VERSION = "2.0.0"

INPUT_LIMITS = {
    "rainfall": (0.0, 1000.0),
    "temperature": (-50.0, 65.0),
    "humidity": (0.0, 100.0),
}

DISCLAIMER = (
    "Educational assessment only. This system does not "
    "provide official disaster warnings or guarantee safety. "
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
# RECOMMENDATIONS
# ============================================================

_RECOMMENDATIONS = {

    "Normal Conditions": [
        "Continue monitoring official weather and "
        "disaster-management advisories.",

        "Keep an emergency kit containing drinking water, "
        "food and essential medicines.",

        "Review your family emergency communication plan.",

        "Identify nearby safe locations and emergency services.",

        "Do not interpret this model result as confirmation "
        "that the area is safe.",
    ],

    "Elevated Environmental Risk": [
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
Reference rainfall categories for 24-hour accumulated rainfall.

The current API accepts rainfall in mm but does not collect
the accumulation period.

Therefore, these categories are informational references
only and are NOT applied automatically to user input.

Verify the applicable IMD reference definitions before
using these categories in a public-facing warning system.
"""

RAINFALL_REFERENCE = [

    {
        "category": "Very Light Rain",
        "minimum_mm": 0.1,
        "maximum_mm": 2.4,
        "measurement_period": "24 hours",
    },

    {
        "category": "Light Rain",
        "minimum_mm": 2.5,
        "maximum_mm": 15.5,
        "measurement_period": "24 hours",
    },

    {
        "category": "Moderate Rain",
        "minimum_mm": 15.6,
        "maximum_mm": 64.4,
        "measurement_period": "24 hours",
    },

    {
        "category": "Heavy Rain",
        "minimum_mm": 64.5,
        "maximum_mm": 115.5,
        "measurement_period": "24 hours",
    },

    {
        "category": "Very Heavy Rain",
        "minimum_mm": 115.6,
        "maximum_mm": 204.4,
        "measurement_period": "24 hours",
    },

    {
        "category": "Extremely Heavy Rain",
        "minimum_mm": 204.5,
        "maximum_mm": None,
        "measurement_period": "24 hours",
    },

]


# ============================================================
# MODEL PATH RESOLUTION
# ============================================================

def resolve_model_path() -> Path:
    """
    Resolve the configured model path.

    Relative paths are resolved from the Backend directory.

    The default model produced by train_model.py is:

        Backend/app/ml/disaster_model.pkl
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
    Validate the loaded model before making it available.

    Checks:
        1. predict() exists.
        2. Expected feature names are present.
        3. Expected binary classes are present.
        4. Sample inference executes successfully.
        5. Model output is binary.
    """

    if not callable(
        getattr(loaded_model, "predict", None)
    ):
        raise ValueError(
            "Loaded model does not implement predict()."
        )

    # Check feature names.
    model_features = getattr(
        loaded_model,
        "feature_names_in_",
        None,
    )

    if model_features is None:
        raise ValueError(
            "Model does not contain feature_names_in_. "
            "Retrain the model using the updated training pipeline."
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

    # Check model classes.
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

    # Sample inference.
    sample_input = pd.DataFrame(
        [[
            100.0,
            30.0,
            70.0,
        ]],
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

    if not math.isfinite(prediction_value):
        raise ValueError(
            "Model returned a non-finite prediction."
        )

    if prediction_value not in EXPECTED_MODEL_CLASSES:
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
    Load the trained Random Forest pipeline using joblib.

    The model was trained using scikit-learn 1.8.0.

    A version mismatch is treated as a model-loading error
    rather than silently accepting an incompatible artifact.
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
                f"installed {current_version}. "
                "Install the training version or retrain "
                "the model using the installed version."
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

        # Capture and reject scikit-learn persistence warnings.
        # This prevents silently loading an artifact created
        # using another scikit-learn version.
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

        _model_load_error = str(
            exc
        )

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
    Validate environmental inputs.

    Rainfall:
        0 to 1000 mm

    Temperature:
        -50 to 65 Celsius

    Humidity:
        0 to 100 percent

    These are broad application input limits, not
    disaster-risk thresholds.
    """

    raw_values = {

        "rainfall": data.rainfall,

        "temperature": data.temperature,

        "humidity": data.humidity,

    }

    validated_values = {}

    for field, value in raw_values.items():

        try:

            numeric_value = float(
                value
            )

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

        if not math.isfinite(
            numeric_value
        ):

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
# MODEL INPUT PREPARATION
# ============================================================

def create_model_input(
    values: dict,
) -> pd.DataFrame:
    """
    Create model input with exact feature names and order.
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
                "Check the backend model configuration."
            ),
        )

    try:

        raw_prediction = _model.predict(
            input_df
        )[0]

        prediction_value = float(
            raw_prediction
        )

        if not math.isfinite(
            prediction_value
        ):
            raise ValueError(
                "Model returned a non-finite prediction."
            )

        if prediction_value not in EXPECTED_MODEL_CLASSES:
            raise ValueError(
                f"Unexpected prediction: {raw_prediction}"
            )

        return int(
            prediction_value
        )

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
    Do not expose an uncalibrated probability as confidence.

    Random Forest predict_proba() outputs are not automatically
    calibrated estimates of real-world disaster probability.

    Confidence remains None until calibration and independent
    validation are established.
    """

    return None


# ============================================================
# BINARY RISK INTERPRETATION
# ============================================================

def determine_disaster_type(
    prediction: int,
) -> str:
    """
    The model cannot identify a specific disaster type.

    The existing response field disaster_type is retained
    for compatibility with the current frontend.
    """

    if prediction == 1:
        return "Elevated Environmental Risk"

    return "Normal Conditions"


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
# ENVIRONMENTAL PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    values: dict,
) -> list:
    """
    Provide descriptive environmental parameter information.

    No unsupported universal disaster thresholds are used.
    """

    rainfall = values["rainfall"]

    temperature = values["temperature"]

    humidity = values["humidity"]

    return [

        {
            "parameter": "Rainfall",

            "value": rainfall,

            "unit": "mm",

            "status": "Duration Required",

            "interpretation": (
                "Rainfall accumulation duration has not been "
                "provided. A valid comparison with 24-hour "
                "rainfall reference categories cannot yet "
                "be established."
            ),
        },

        {
            "parameter": "Temperature",

            "value": temperature,

            "unit": "°C",

            "status": "Informational",

            "interpretation": (
                "Ambient temperature recorded. Heat-related "
                "risk assessment requires location, exposure "
                "duration, humidity and appropriate "
                "heat-health criteria."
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
# RAINFALL REFERENCE ANALYSIS
# ============================================================

def generate_rainfall_reference(
    values: dict,
) -> list:
    """
    Return rainfall reference categories.

    The input duration is unknown.

    Therefore, the input rainfall is not assigned to
    a 24-hour rainfall category.
    """

    rainfall_value = values["rainfall"]

    result = []

    for item in RAINFALL_REFERENCE:

        result.append({

            "category": item["category"],

            "minimum_mm": item["minimum_mm"],

            "maximum_mm": item["maximum_mm"],

            "measurement_period": (
                item["measurement_period"]
            ),

            "applicability": (
                "Reference only - input duration unknown."
            ),

            "input_value_mm": rainfall_value,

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

    Database failures are rolled back and logged.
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

    current_user = Depends(
        get_current_user_optional
    ),

):
    """
    AapdaSetu AI prediction endpoint.

    Processing:

        1. Check model availability.
        2. Validate input.
        3. Prepare model features.
        4. Execute ML inference.
        5. Generate interpretation.
        6. Generate parameter analysis.
        7. Generate rainfall reference.
        8. Generate preparedness recommendations.
        9. Save prediction history.
       10. Return structured response.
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
    # 2. INPUT VALIDATION
    # --------------------------------------------------------

    values = validate_inputs(
        data
    )

    # --------------------------------------------------------
    # 3. MODEL INPUT
    # --------------------------------------------------------

    input_df = create_model_input(
        values
    )

    # --------------------------------------------------------
    # 4. ML PREDICTION
    # --------------------------------------------------------

    prediction = get_model_prediction(
        input_df
    )

    # --------------------------------------------------------
    # 5. MODEL CONFIDENCE
    # --------------------------------------------------------

    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # --------------------------------------------------------
    # 6. RISK CATEGORY
    # --------------------------------------------------------

    disaster_type = determine_disaster_type(
        prediction
    )

    # --------------------------------------------------------
    # 7. RISK INTERPRETATION
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        prediction
    )

    # --------------------------------------------------------
    # 8. PARAMETER ANALYSIS
    # --------------------------------------------------------

    parameter_analysis = generate_parameter_analysis(
        values
    )

    # --------------------------------------------------------
    # 9. RAINFALL REFERENCE
    # --------------------------------------------------------

    rainfall_reference = generate_rainfall_reference(
        values
    )

    # --------------------------------------------------------
    # 10. RECOMMENDATIONS
    # --------------------------------------------------------

    recommended_steps = _RECOMMENDATIONS[
        disaster_type
    ]

    # --------------------------------------------------------
    # 11. DATABASE HISTORY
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
    # 12. RESPONSE
    # --------------------------------------------------------

    logger.info(
        "Prediction completed successfully. "
        "Prediction=%s ModelVersion=%s",
        prediction,
        MODEL_VERSION,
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
