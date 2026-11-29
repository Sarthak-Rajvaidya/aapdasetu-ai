
"""
============================================================
AAPDASETU AI — DISASTER RISK PREDICTOR
File: Backend/app/api/predictor.py
============================================================

API:
    POST /api/predict

Input:
    rainfall
    temperature
    humidity

ML model output:
    0 = No elevated risk detected
    1 = Elevated risk detected

Important:
    The ML model performs binary classification.
    The environmental disaster category is assigned separately
    using transparent threshold-based educational logic.

    This application does NOT provide official disaster warnings.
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
    Load the trained machine-learning model.

    The configured model must be a trusted,
    scikit-learn compatible estimator or pipeline.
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
                "Loaded model does not implement predict()."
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
            "Failed to load the AapdaSetu ML model."
        )


# Load the model when the router module is imported.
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

def create_model_input(
    values: dict,
) -> pd.DataFrame:
    """
    Prepare the input DataFrame using the exact feature
    names and order expected by the trained model.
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
# RUN ML PREDICTION
# ============================================================

def get_model_prediction(
    input_df: pd.DataFrame,
) -> int:
    """
    Run binary classification.

    Expected labels:
        0 = No elevated risk
        1 = Elevated risk
    """

    try:
        raw_prediction = _model.predict(input_df)[0]

        # Do not silently convert unexpected values such as 1.5.
        prediction_value = float(raw_prediction)

        if not math.isfinite(prediction_value):
            raise ValueError(
                "Model returned a non-finite prediction."
            )

        if prediction_value not in (0.0, 1.0):
            raise ValueError(
                f"Unexpected binary model output: {raw_prediction}"
            )

        return int(prediction_value)

    except Exception as exc:
        logger.exception(
            "Machine-learning prediction failed."
        )

        raise HTTPException(
            status_code=500,
            detail="The machine-learning prediction could not be completed.",
        ) from exc


# ============================================================
# MODEL CONFIDENCE
# ============================================================

def get_model_confidence(
    input_df: pd.DataFrame,
    prediction: int,
) -> Optional[float]:
    """
    Calculate the probability corresponding to the predicted class.

    Confidence is returned only if:
        - The estimator supports predict_proba().
        - The estimator exposes its class ordering.
        - A matching probability exists.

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
        probabilities = _model.predict_proba(
            input_df
        )[0]

        class_list = list(classes)

        matching_indices = []

        for index, class_value in enumerate(class_list):
            if float(class_value) == float(prediction):
                matching_indices.append(index)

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
# ENVIRONMENTAL CATEGORY
# ============================================================

def determine_environmental_category(
    values: dict,
    prediction: int,
) -> str:
    """
    Determine the educational environmental category.

    CRITICAL CORRECTION:

    If the ML model predicts 0, the category MUST be
    Normal Conditions.

    Threshold-based categorization is only performed
    when the ML model predicts 1.

    This category is not a separate ML prediction.
    """

    # --------------------------------------------------------
    # FIX: No elevated risk from the model means no disaster
    # category should be assigned by the threshold rules.
    # --------------------------------------------------------

    if prediction == 0:
        return "Normal Conditions"

    # --------------------------------------------------------
    # Educational category assignment for positive predictions.
    # --------------------------------------------------------

    if values["rainfall"] > 100:
        return "Flood"

    if values["temperature"] > 40:
        return "Heatwave"

    if values["humidity"] > 85:
        return "Storm"

    return "Elevated Environmental Risk"


# ============================================================
# INTERPRETATION
# ============================================================

def generate_interpretation(
    prediction: int,
    disaster_type: str,
) -> str:
    """
    Generate a consistent explanation for the ML result.
    """

    if prediction == 0:
        return (
            "The trained machine-learning model did not identify "
            "an elevated-risk pattern from the environmental inputs "
            "provided. This does not guarantee that conditions are safe. "
            "Continue monitoring official weather advisories."
        )

    if disaster_type == "Elevated Environmental Risk":
        return (
            "The trained machine-learning model identified an "
            "elevated-risk pattern. However, the supplied environmental "
            "inputs did not match one of the application's predefined "
            "category thresholds."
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
    Save the prediction using the existing PredictionHistory model.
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
# API ENDPOINT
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
    AapdaSetu AI disaster-risk prediction endpoint.

    Flow:
        1. Check model availability.
        2. Validate environmental inputs.
        3. Prepare model features.
        4. Run binary ML prediction.
        5. Calculate genuine model confidence.
        6. Determine a consistent educational category.
        7. Generate interpretation and recommendations.
        8. Save prediction history.
        9. Return validated response.
    """

    # 1. Model availability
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

    # 2. Validate inputs
    values = validate_inputs(data)

    # 3. Prepare features
    input_df = create_model_input(values)

    # 4. Actual ML prediction
    prediction = get_model_prediction(input_df)

    # 5. Genuine model confidence
    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # 6. Consistent category assignment
    disaster_type = determine_environmental_category(
        values,
        prediction,
    )

    # 7. Interpretation
    risk_interpretation = generate_interpretation(
        prediction,
        disaster_type,
    )

    # 8. Preparedness recommendations
    recommended_steps = _RECOMMENDATIONS[
        disaster_type
    ]

    # 9. Save history
    save_prediction_history(
        db=db,
        current_user=current_user,
        values=values,
        prediction=prediction,
        disaster_type=disaster_type,
        confidence=confidence,
    )

    # 10. API response
    return schemas.PredictResponse(
        prediction_label=prediction,
        disaster_type=disaster_type,
        model_confidence=confidence,
        risk_interpretation=risk_interpretation,
        recommended_steps=recommended_steps,
    )
