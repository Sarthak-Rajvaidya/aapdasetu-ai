
"""
============================================================
AAPDASETU AI - DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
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

The model is binary. It does not independently identify
Flood, Heatwave, Storm, Cyclone or Earthquake.

ML predictions and environmental reference indicators
are deliberately reported separately.

Educational prototype only. Not an official warning system.
============================================================
"""

import logging
import math
from pathlib import Path
from typing import Optional

import joblib
import pandas as pd
import sklearn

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
# MODEL CONFIGURATION
# ============================================================

_model = None
_model_load_error = None


# ============================================================
# MODEL LOADING
# ============================================================

def load_model():
    """
    Load the saved model using joblib.

    IMPORTANT:
    The model must be loaded using a compatible scikit-learn
    version. The supplied model was reported as originating
    from scikit-learn 1.6.1.

    The current environment should therefore use 1.6.1
    unless the model is retrained with another version.
    """

    global _model, _model_load_error

    try:
        model_path = Path(
            settings.ML_MODEL_PATH
        ).expanduser()

        if not model_path.is_absolute():
            model_path = (
                Path(__file__).resolve().parents[2]
                / model_path
            )

        if not model_path.is_file():
            raise FileNotFoundError(
                f"ML model not found: {model_path}"
            )

        logger.info(
            "Loading model from: %s",
            model_path,
        )

        logger.info(
            "Current scikit-learn version: %s",
            sklearn.__version__,
        )

        # Always use joblib because the training script
        # generates the model using joblib.dump().
        loaded_model = joblib.load(model_path)

        if not callable(
            getattr(loaded_model, "predict", None)
        ):
            raise ValueError(
                "Loaded object does not implement predict()."
            )

        # Validate expected model features.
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

        # Verify the model can execute a prediction.
        test_input = pd.DataFrame(
            [[0.0, 25.0, 50.0]],
            columns=FEATURE_COLUMNS,
        )

        test_prediction = loaded_model.predict(
            test_input
        )

        if len(test_prediction) != 1:
            raise ValueError(
                "Model validation prediction failed."
            )

        prediction_value = float(test_prediction[0])

        if prediction_value not in (0.0, 1.0):
            raise ValueError(
                "Model does not return the expected "
                "binary classification output."
            )

        _model = loaded_model
        _model_load_error = None

        logger.info(
            "AapdaSetu ML model loaded and validated successfully."
        )

    except Exception as exc:

        _model = None
        _model_load_error = str(exc)

        logger.exception(
            "Failed to load AapdaSetu ML model."
        )


# Load model during module initialization.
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
IMD 24-hour accumulated rainfall reference categories.

These categories must only be applied to rainfall measured
over the specified 24-hour period.

The current prediction input does not collect duration,
so the application must not automatically classify
an input as 24-hour rainfall.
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
    Validate rainfall, temperature and humidity.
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
    Prepare the input DataFrame with the exact training
    feature names and feature order.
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
    Execute binary classification.

    0 = No elevated-risk pattern identified.
    1 = Elevated-risk pattern identified.
    """

    if _model is None:

        raise HTTPException(
            status_code=503,
            detail=(
                "ML model is unavailable. "
                "Check the model file and dependencies."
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

        if prediction_value not in (0.0, 1.0):

            raise ValueError(
                f"Unexpected model output: {raw_prediction}"
            )

        return int(prediction_value)

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "ML inference failed. "
            "Check model compatibility and feature inputs."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "ML inference failed. Check the backend "
                "terminal for the detailed error."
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
    Return None until probability calibration and
    independent validation have been completed.

    Raw Random Forest probabilities must not be presented
    as real-world disaster probabilities.
    """

    return None


# ============================================================
# BINARY RISK INTERPRETATION
# ============================================================

def determine_disaster_type(
    prediction: int,
) -> str:
    """
    The available ML model predicts binary occurrence only.

    It cannot identify a specific disaster type.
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
            "environmental inputs. This does not confirm "
            "a specific disaster or constitute an official "
            "emergency warning. Monitor official local "
            "advisories."
        )

    return (
        "The trained machine-learning model did not identify "
        "an elevated-risk pattern from the supplied inputs. "
        "This does not guarantee that conditions are safe. "
        "Continue monitoring official weather and "
        "disaster-management advisories."
    )


# ============================================================
# ENVIRONMENTAL PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    values: dict,
) -> list:
    """
    Generate the environmental indicator table.

    These are observations and interpretation notes,
    not unsupported universal hazard thresholds.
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
                "Rainfall accumulation duration has not "
                "been supplied. A valid comparison with "
                "24-hour reference categories cannot "
                "yet be made."
            ),
        },

        {
            "parameter": "Temperature",
            "value": temperature,
            "unit": "°C",
            "status": "Informational",
            "interpretation": (
                "Ambient temperature recorded. Heat-related "
                "risk requires location, exposure duration, "
                "humidity and relevant heat-health criteria."
            ),
        },

        {
            "parameter": "Humidity",
            "value": humidity,
            "unit": "%",
            "status": "Informational",
            "interpretation": (
                "Relative humidity recorded. Humidity alone "
                "does not establish a flood, storm or "
                "other disaster warning."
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
    Return the reference rainfall classification table.

    The input duration is unknown, so the input value
    is not assigned to a 24-hour category.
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
# PREDICTION ENDPOINT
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
    AapdaSetu AI prediction endpoint.

    Processing:

        1. Check model availability.
        2. Validate environmental inputs.
        3. Prepare model input.
        4. Execute binary ML prediction.
        5. Generate risk interpretation.
        6. Generate parameter analysis.
        7. Generate rainfall reference data.
        8. Generate preparedness recommendations.
        9. Save prediction history.
       10. Return structured API response.
    """

    # --------------------------------------------------------
    # 1. MODEL AVAILABILITY
    # --------------------------------------------------------

    if _model is None:

        logger.error(
            "ML model unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is unavailable. "
                "Check the model file and compatible "
                "scikit-learn version."
            ),
        )

    # --------------------------------------------------------
    # 2. INPUT VALIDATION
    # --------------------------------------------------------

    values = validate_inputs(data)

    # --------------------------------------------------------
    # 3. MODEL INPUT
    # --------------------------------------------------------

    input_df = create_model_input(values)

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
    # 7. INTERPRETATION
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
    # 12. API RESPONSE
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
