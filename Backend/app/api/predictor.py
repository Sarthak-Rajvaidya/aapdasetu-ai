
"""
============================================================
AAPDASETU AI - DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
============================================================

Endpoint:
    POST /api/predict

Input features:
    Rainfall
    Temperature
    Humidity

ML output:
    0 = No elevated-risk pattern identified
    1 = Elevated-risk pattern identified

IMPORTANT:
    The model performs binary classification only.

    It does not independently predict Flood, Heatwave,
    Storm, Cyclone, Earthquake or other disaster types.

    Environmental reference indicators are reported
    separately from the ML prediction.

    This application is an educational prototype,
    not an official emergency warning system.
============================================================
"""

import logging
import math
from pathlib import Path
from typing import Optional

import joblib
import pandas as pd

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import get_current_user_optional
from app.db.database import get_db
from app.models import models
from app.schemas import schemas


# ============================================================
# CONFIGURATION
# ============================================================

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api",
    tags=["predictor"],
)

FEATURE_COLUMNS = [
    "Rainfall",
    "Temperature",
    "Humidity",
]

INPUT_LIMITS = {
    "rainfall": (0.0, 1000.0),
    "temperature": (-50.0, 65.0),
    "humidity": (0.0, 100.0),
}

DISCLAIMER = (
    "Educational assessment only. Predictions are not "
    "official emergency warnings. Follow government and "
    "local-authority advisories."
)


# ============================================================
# MODEL LOADING
# ============================================================

_model = None
_model_load_error = None


def load_model():
    """
    Load the trained model from settings.ML_MODEL_PATH.

    The model must implement predict().

    The training script uses joblib.dump(), so joblib.load()
    is used here for consistent serialization.
    """

    global _model, _model_load_error

    try:
        model_path = Path(
            settings.ML_MODEL_PATH
        ).expanduser()

        if not model_path.is_file():
            raise FileNotFoundError(
                f"Model file not found: {model_path}"
            )

        loaded_model = joblib.load(model_path)

        if not callable(
            getattr(loaded_model, "predict", None)
        ):
            raise ValueError(
                "Loaded model does not implement predict()."
            )

        # Verify feature names when the estimator exposes them.
        model_features = getattr(
            loaded_model,
            "feature_names_in_",
            None,
        )

        if model_features is not None:
            actual_features = list(model_features)

            if actual_features != FEATURE_COLUMNS:
                raise ValueError(
                    "Model feature mismatch. "
                    f"Expected {FEATURE_COLUMNS}, "
                    f"received {actual_features}."
                )

        _model = loaded_model
        _model_load_error = None

        logger.info(
            "AapdaSetu ML model loaded successfully: %s",
            model_path,
        )

    except Exception as exc:
        _model = None
        _model_load_error = str(exc)

        logger.exception(
            "Failed to load AapdaSetu ML model."
        )


# Load model when this module is imported.
load_model()


# ============================================================
# PREPAREDNESS RECOMMENDATIONS
# ============================================================

_RECOMMENDATIONS = {
    "Normal Conditions": [
        "Continue monitoring official weather and disaster advisories.",
        "Keep an emergency kit containing drinking water and essential medicines.",
        "Review your family emergency communication plan.",
        "Identify nearby safe locations and emergency services.",
    ],

    "Elevated Environmental Risk": [
        "Monitor official weather and disaster-management advisories.",
        "Keep an emergency kit containing water, food and essential medicines.",
        "Identify safe locations and possible evacuation routes.",
        "Avoid unnecessary exposure to potentially hazardous conditions.",
        "Follow instructions from local emergency authorities.",
    ],
}


# ============================================================
# RAINFALL REFERENCE DATA
# ============================================================

"""
IMD rainfall classification for accumulated rainfall
over a 24-hour period.

These reference values are NOT automatically applied
to the user input because the existing API does not
collect a rainfall accumulation duration.

The input could represent hourly, daily or another
measurement period.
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
# INPUT VALIDATION
# ============================================================

def validate_inputs(
    data: schemas.PredictRequest,
) -> dict:
    """
    Validate environmental inputs before model inference.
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

        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be "
                    "a valid number."
                ),
            )

        if not math.isfinite(numeric_value):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be finite."
                ),
            )

        minimum, maximum = INPUT_LIMITS[field]

        if not minimum <= numeric_value <= maximum:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field.capitalize()} must be between "
                    f"{minimum} and {maximum}."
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
    Create a DataFrame using the exact training feature
    names and their expected order.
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
    Execute the trained binary classification model.

    Expected:
        0 = No elevated-risk pattern
        1 = Elevated-risk pattern
    """

    try:
        raw_prediction = _model.predict(input_df)[0]

        prediction_value = float(raw_prediction)

        if not math.isfinite(prediction_value):
            raise ValueError(
                "Model returned a non-finite prediction."
            )

        if prediction_value not in (0.0, 1.0):
            raise ValueError(
                f"Unexpected model output: {raw_prediction}"
            )

        return int(prediction_value)

    except Exception as exc:
        logger.exception(
            "ML prediction failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "The machine-learning prediction "
                "could not be completed."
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
    Do not report an uncalibrated Random Forest probability
    as real-world model confidence.

    Return None until a separate calibration and validation
    process has been completed.

    This prevents misleading confidence percentages
    such as the original 93% display.
    """

    return None


# ============================================================
# DISASTER CATEGORY INTERPRETATION
# ============================================================

def determine_disaster_type(
    prediction: int,
) -> str:
    """
    The current trained model is binary.

    It cannot independently identify a particular
    disaster category.

    Therefore, do not assign Flood, Heatwave or Storm
    using arbitrary single-variable thresholds.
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
    """
    Generate a message consistent with the actual
    binary ML prediction.
    """

    if prediction == 1:
        return (
            "The trained machine-learning model identified "
            "an elevated-risk pattern from the supplied "
            "environmental inputs. This is an educational "
            "assessment, not confirmation of a specific "
            "disaster or an official emergency warning. "
            "Monitor official local advisories."
        )

    return (
        "The trained machine-learning model did not identify "
        "an elevated-risk pattern from the environmental "
        "inputs provided. This does not guarantee that "
        "conditions are safe. Continue monitoring official "
        "weather and disaster-management advisories."
    )


# ============================================================
# ENVIRONMENTAL PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    values: dict,
) -> list:
    """
    Create structured parameter information for the
    frontend assessment table.

    No unsupported universal risk thresholds are invented.

    Rainfall duration is not currently collected.
    Temperature and humidity also require location-specific
    and hazard-specific context for meaningful risk thresholds.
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
                "Rainfall accumulation period is not supplied. "
                "A reliable comparison with 24-hour rainfall "
                "reference categories cannot be made."
            ),
        },
        {
            "parameter": "Temperature",
            "value": temperature,
            "unit": "°C",
            "status": "Informational",
            "interpretation": (
                "Ambient temperature recorded. Heat-related "
                "risk assessment also requires location, "
                "duration, humidity and relevant heat-health "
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
                "does not establish a storm, flood or other "
                "disaster warning."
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
    Return the rainfall reference categories.

    Because the current input does not specify its
    accumulation period, the input is not assigned
    to a 24-hour IMD category.

    The frontend can display this as a reference table.
    """

    rainfall_value = values["rainfall"]

    result = []

    for item in RAINFALL_REFERENCE:

        result.append({
            "category": item["category"],
            "minimum_mm": item["minimum_mm"],
            "maximum_mm": item["maximum_mm"],
            "measurement_period": item["measurement_period"],
            "applicability": (
                "Reference only - input duration unknown"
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
    Save prediction history using the existing
    PredictionHistory database model.

    Existing database field names are preserved.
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
            "Failed to save prediction history."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "Prediction history could not be saved."
            ),
        ) from exc


# ============================================================
# PREDICTION API ENDPOINT
# ============================================================

@router.post(
    "/predict",
    response_model=schemas.PredictResponse,
)
def predict(
    data: schemas.PredictRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(
        get_current_user_optional
    ),
):
    """
    Generate an educational disaster-risk assessment.

    Processing:

        1. Check model availability.
        2. Validate environmental inputs.
        3. Prepare model features.
        4. Run binary ML prediction.
        5. Keep confidence unreported until calibrated.
        6. Determine the binary risk interpretation.
        7. Generate parameter analysis.
        8. Generate rainfall reference information.
        9. Generate preparedness recommendations.
       10. Save prediction history.
       11. Return structured API response.
    """

    # --------------------------------------------------------
    # 1. CHECK MODEL AVAILABILITY
    # --------------------------------------------------------

    if _model is None:

        logger.error(
            "ML model unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is currently "
                "unavailable. Check the model file and "
                "configuration."
            ),
        )

    # --------------------------------------------------------
    # 2. VALIDATE INPUTS
    # --------------------------------------------------------

    values = validate_inputs(data)

    # --------------------------------------------------------
    # 3. PREPARE MODEL INPUT
    # --------------------------------------------------------

    input_df = create_model_input(values)

    # --------------------------------------------------------
    # 4. RUN ML PREDICTION
    # --------------------------------------------------------

    prediction = get_model_prediction(input_df)

    # --------------------------------------------------------
    # 5. CONFIDENCE
    # --------------------------------------------------------

    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # --------------------------------------------------------
    # 6. DETERMINE BINARY RISK CATEGORY
    # --------------------------------------------------------

    disaster_type = determine_disaster_type(
        prediction,
    )

    # --------------------------------------------------------
    # 7. GENERATE INTERPRETATION
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        prediction,
    )

    # --------------------------------------------------------
    # 8. ENVIRONMENTAL PARAMETER ANALYSIS
    # --------------------------------------------------------

    parameter_analysis = generate_parameter_analysis(
        values,
    )

    # --------------------------------------------------------
    # 9. RAINFALL REFERENCE TABLE
    # --------------------------------------------------------

    rainfall_reference = generate_rainfall_reference(
        values,
    )

    # --------------------------------------------------------
    # 10. PREPAREDNESS RECOMMENDATIONS
    # --------------------------------------------------------

    recommended_steps = _RECOMMENDATIONS[
        disaster_type
    ]

    # --------------------------------------------------------
    # 11. SAVE DATABASE HISTORY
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
    # 12. RETURN API RESPONSE
    # --------------------------------------------------------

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
