
"""
============================================================
AAPDASETU AI - DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
============================================================

Endpoint:
    POST /api/predict

Input features:
    1. Rainfall (mm)
    2. Temperature (Celsius)
    3. Humidity (%)

Model output:
    0 = No elevated risk detected
    1 = Elevated risk detected

IMPORTANT:
    The trained ML model performs binary classification.

    Disaster categories such as Flood, Heatwave and Storm
    are assigned using separate threshold-based educational
    logic, and only when the model predicts class 1.

    This application is not an official warning system.
============================================================
"""

import logging
import math
import pickle
from pathlib import Path
from typing import Optional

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


# ============================================================
# MODEL LOADING
# ============================================================

_model = None
_model_load_error = None


def load_model():
    """
    Load the trained ML model using the configured model path.

    The model must be a trusted, compatible estimator or
    scikit-learn pipeline with a predict() method.
    """

    global _model, _model_load_error

    try:
        model_path = Path(
            settings.ML_MODEL_PATH
        ).expanduser()

        if not model_path.is_file():
            raise FileNotFoundError(
                f"ML model file not found: {model_path}"
            )

        with model_path.open("rb") as model_file:
            loaded_model = pickle.load(model_file)

        if not callable(
            getattr(loaded_model, "predict", None)
        ):
            raise ValueError(
                "The loaded model does not implement predict()."
            )

        _model = loaded_model
        _model_load_error = None

        logger.info(
            "AapdaSetu ML model loaded successfully."
        )

    except Exception as exc:
        _model = None
        _model_load_error = str(exc)

        logger.exception(
            "Unable to load the AapdaSetu ML model."
        )


# Load model when the module is imported.
load_model()


# ============================================================
# PREPAREDNESS RECOMMENDATIONS
# ============================================================

_RECOMMENDATIONS = {
    "Flood": [
        "Monitor official rainfall and flood advisories.",
        "Identify safe evacuation routes and nearby higher ground.",
        "Keep drinking water, essential medicines and documents protected.",
        "Never walk or drive through floodwater.",
    ],

    "Heatwave": [
        "Stay hydrated and avoid strenuous outdoor activity during peak heat.",
        "Wear lightweight clothing and remain in a cool or shaded area.",
        "Check on children, older adults and vulnerable neighbours.",
        "Follow official heat-health advisories.",
    ],

    "Storm": [
        "Monitor official weather bulletins and local-authority instructions.",
        "Secure loose outdoor objects where it is safe to do so.",
        "Keep an emergency kit and charged communication devices ready.",
        "Avoid exposed areas during thunderstorms and severe weather.",
    ],

    "Elevated Environmental Risk": [
        "Monitor official weather and disaster-management advisories.",
        "Keep an emergency kit with water, food and essential medicines.",
        "Identify a safe location and possible evacuation routes.",
        "Follow instructions from local emergency authorities.",
    ],

    "Normal Conditions": [
        "No elevated risk was identified by the model for the supplied inputs.",
        "Continue monitoring official weather and disaster advisories.",
        "Review your emergency kit and family communication plan.",
        "Complete a disaster-preparedness training module.",
    ],
}


# ============================================================
# INPUT VALIDATION
# ============================================================

def validate_inputs(data: schemas.PredictRequest) -> dict:
    """
    Validate all environmental input values.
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
                detail=f"{field.capitalize()} must be a valid number.",
            )

        if not math.isfinite(numeric_value):
            raise HTTPException(
                status_code=422,
                detail=f"{field.capitalize()} must be finite.",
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
# PREPARE MODEL INPUT
# ============================================================

def create_model_input(values: dict) -> pd.DataFrame:
    """
    Create the DataFrame using the exact feature names
    and feature order expected by the trained model.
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
# ML MODEL PREDICTION
# ============================================================

def get_model_prediction(input_df: pd.DataFrame) -> int:
    """
    Execute binary classification.

    Expected:
        0 = No elevated risk
        1 = Elevated risk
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
            "Machine-learning prediction failed."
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
    Calculate the probability associated with the predicted class.

    Confidence is returned only if the model genuinely supports
    predict_proba() and exposes its class ordering.

    No artificial confidence is generated.
    """

    if not callable(
        getattr(_model, "predict_proba", None)
    ):
        return None

    classes = getattr(_model, "classes_", None)

    if classes is None:
        return None

    try:
        probabilities = _model.predict_proba(input_df)[0]

        class_list = list(classes)

        matching_indices = [
            index
            for index, class_value in enumerate(class_list)
            if float(class_value) == float(prediction)
        ]

        if len(matching_indices) != 1:
            return None

        probability_index = matching_indices[0]

        if probability_index >= len(probabilities):
            return None

        confidence = float(
            probabilities[probability_index]
        )

        if (
            not math.isfinite(confidence)
            or confidence < 0
            or confidence > 1
        ):
            return None

        return confidence

    except Exception:
        logger.warning(
            "Unable to calculate model confidence.",
            exc_info=True,
        )

        return None


# ============================================================
# ENVIRONMENTAL CATEGORY CLASSIFICATION
# ============================================================

def determine_environmental_category(
    values: dict,
    prediction: int,
) -> str:
    """
    Assign an educational environmental category.

    IMPORTANT CORRECTION:

    If the ML model predicts 0:
        Always return Normal Conditions.

    If the ML model predicts 1:
        Use environmental thresholds to assign a category.

    These thresholds are not a separate ML model and are
    not scientifically validated disaster forecasts.
    """

    # FIX: Never assign Flood, Heatwave or Storm
    # when the ML model predicts class 0.

    if prediction == 0:
        return "Normal Conditions"

    # Category assignment only for positive ML predictions.

    if values["rainfall"] > 100:
        return "Flood"

    if values["temperature"] > 40:
        return "Heatwave"

    if values["humidity"] > 85:
        return "Storm"

    return "Elevated Environmental Risk"


# ============================================================
# RISK INTERPRETATION
# ============================================================

def generate_interpretation(
    prediction: int,
    disaster_type: str,
) -> str:
    """
    Generate an explanation consistent with the ML prediction.
    """

    if prediction == 0:
        return (
            "The trained machine-learning model did not identify "
            "an elevated-risk pattern from the environmental inputs "
            "provided. This does not guarantee that conditions are "
            "safe. Continue monitoring official weather advisories."
        )

    if disaster_type == "Elevated Environmental Risk":
        return (
            "The trained machine-learning model identified an "
            "elevated-risk pattern. However, the supplied environmental "
            "inputs did not match one of the application's predefined "
            "environmental category thresholds."
        )

    return (
        "The trained machine-learning model identified an "
        f"elevated-risk pattern. Based on separate threshold-based "
        f"educational logic, the environmental category is "
        f"{disaster_type.lower()}. This is not a separate ML prediction "
        "or an official disaster warning."
    )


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

    Anonymous predictions are saved with user_id=None.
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
                "Prediction was generated, but its history "
                "could not be saved."
            ),
        ) from exc


# ============================================================
# PREDICTION API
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

    Processing flow:

        1. Check ML model availability.
        2. Validate environmental inputs.
        3. Prepare model features.
        4. Run binary ML prediction.
        5. Calculate genuine model confidence.
        6. Assign a consistent environmental category.
        7. Generate interpretation.
        8. Generate preparedness recommendations.
        9. Save prediction history.
        10. Return the validated API response.
    """

    # --------------------------------------------------------
    # 1. Check model availability
    # --------------------------------------------------------

    if _model is None:
        logger.error(
            "Prediction requested while the ML model is unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is currently unavailable. "
                "Please check the model file and configuration."
            ),
        )

    # --------------------------------------------------------
    # 2. Validate input
    # --------------------------------------------------------

    values = validate_inputs(data)

    # --------------------------------------------------------
    # 3. Prepare model features
    # --------------------------------------------------------

    input_df = create_model_input(values)

    # --------------------------------------------------------
    # 4. Run actual ML prediction
    # --------------------------------------------------------

    prediction = get_model_prediction(input_df)

    # --------------------------------------------------------
    # 5. Calculate model confidence
    # --------------------------------------------------------

    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # --------------------------------------------------------
    # 6. Determine consistent environmental category
    # --------------------------------------------------------

    disaster_type = determine_environmental_category(
        values,
        prediction,
    )

    # --------------------------------------------------------
    # 7. Generate risk interpretation
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        prediction,
        disaster_type,
    )

    # --------------------------------------------------------
    # 8. Get preparedness recommendations
    # --------------------------------------------------------

    recommended_steps = _RECOMMENDATIONS[
        disaster_type
    ]

    # --------------------------------------------------------
    # 9. Save prediction history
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
    # 10. Return API response
    # --------------------------------------------------------

    return schemas.PredictResponse(
        prediction_label=prediction,
        disaster_type=disaster_type,
        model_confidence=confidence,
        risk_interpretation=risk_interpretation,
        recommended_steps=recommended_steps,
    )
