
"""
AapdaSetu AI — Disaster Risk Predictor
File: Backend/app/api/predictor.py

Endpoint:
    POST /api/predict

Model:
    Binary classification (0 = no elevated risk, 1 = elevated risk)

Input features:
    Rainfall, Temperature, Humidity

Important:
    The ML model predicts the binary risk label.
    The optional disaster category is assigned using transparent
    environmental thresholds, NOT by the ML model itself.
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
    Load the trained ML model from the configured path.

    The model should be a trusted, previously trained
    scikit-learn compatible estimator or pipeline.
    """

    global _model, _model_load_error

    try:
        model_path = Path(settings.ML_MODEL_PATH).expanduser()

        if not model_path.is_file():
            raise FileNotFoundError(
                f"Configured ML model file does not exist: {model_path}"
            )

        with model_path.open("rb") as model_file:
            loaded_model = pickle.load(model_file)

        if not callable(getattr(loaded_model, "predict", None)):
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
            "Unable to load the AapdaSetu ML model."
        )


# Load once when this module is imported.
load_model()


# ============================================================
# RECOMMENDATIONS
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
        "Consider completing a disaster-preparedness training module.",
    ],
}


# ============================================================
# INPUT VALIDATION
# ============================================================

def validate_inputs(data: schemas.PredictRequest) -> dict:
    """
    Validate all model input values before inference.

    Returns a dictionary containing validated float values.
    """

    values = {
        "rainfall": data.rainfall,
        "temperature": data.temperature,
        "humidity": data.humidity,
    }

    validated = {}

    for field, value in values.items():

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
                detail=f"{field.capitalize()} must be a finite number.",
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

        validated[field] = numeric_value

    return validated


# ============================================================
# MODEL INFERENCE
# ============================================================

def create_model_input(values: dict) -> pd.DataFrame:
    """
    Build the DataFrame using the exact feature names and order
    expected by the trained model.
    """

    return pd.DataFrame(
        [[
            values["rainfall"],
            values["temperature"],
            values["humidity"],
        ]],
        columns=FEATURE_COLUMNS,
    )


def get_model_prediction(input_df: pd.DataFrame) -> int:
    """
    Run binary classification.

    Expected labels:
        0 = no elevated risk
        1 = elevated risk

    Confirm this mapping against the original training labels.
    """

    try:
        raw_prediction = _model.predict(input_df)[0]

        prediction = int(raw_prediction)

        if prediction not in (0, 1):
            raise ValueError(
                f"Unexpected model class: {raw_prediction}"
            )

        return prediction

    except Exception as exc:
        logger.exception("ML model prediction failed.")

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
    Return the probability associated with the predicted class.

    Confidence is returned only when the model genuinely
    exposes valid predict_proba() output.

    No artificial confidence value is generated.
    """

    if not callable(getattr(_model, "predict_proba", None)):
        return None

    try:
        probabilities = _model.predict_proba(input_df)[0]

        classes = getattr(_model, "classes_", None)

        if classes is not None:
            class_list = list(classes)

            matching_indices = [
                index
                for index, class_value in enumerate(class_list)
                if int(class_value) == prediction
            ]

            if not matching_indices:
                return None

            probability = float(
                probabilities[matching_indices[0]]
            )

        else:
            # Fallback for compatible binary estimators without
            # an exposed classes_ attribute.
            probability = float(max(probabilities))

        if (
            not math.isfinite(probability)
            or probability < 0
            or probability > 1
        ):
            return None

        return probability

    except Exception:
        logger.warning(
            "Model confidence could not be calculated.",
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
    Assign an educational environmental category.

    IMPORTANT:
    This is threshold-based categorization, not a separate
    ML classification.

    It is only used when the binary ML model predicts elevated risk.
    """

    if prediction == 0:
        return "Normal Conditions"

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
    Generate an interpretation that clearly distinguishes
    the model's binary prediction from the heuristic category.
    """

    if prediction == 0:
        return (
            "The trained machine-learning model did not identify "
            "elevated risk from the environmental inputs provided. "
            "This does not guarantee that conditions are safe."
        )

    if disaster_type == "Elevated Environmental Risk":
        return (
            "The trained machine-learning model identified an "
            "elevated-risk pattern. The supplied inputs did not "
            "match one of the application's simple environmental "
            "category thresholds."
        )

    return (
        "The trained machine-learning model identified an "
        f"elevated-risk pattern. The application's threshold-based "
        f"environmental assessment suggests a {disaster_type.lower()} "
        "category. This category is not a separate ML prediction "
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
    Persist the prediction using the existing PredictionHistory model.

    Anonymous predictions are saved with user_id=None.
    """

    try:
        history = models.PredictionHistory(
            user_id=current_user.id if current_user else None,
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
            "Unable to save prediction history."
        )

        raise HTTPException(
            status_code=500,
            detail="Prediction was generated, but its history could not be saved.",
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
    current_user: models.User = Depends(get_current_user_optional),
):
    """
    Generate an educational disaster-risk assessment.

    Request:
        rainfall
        temperature
        humidity

    Response:
        prediction_label
        disaster_type
        model_confidence
        risk_interpretation
        recommended_steps
    """

    # 1. Check model availability.
    if _model is None:
        logger.error(
            "Prediction requested while ML model is unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The machine-learning model is currently unavailable. "
                "Please check the model configuration and try again."
            ),
        )

    # 2. Validate request values.
    values = validate_inputs(data)

    # 3. Prepare model features.
    input_df = create_model_input(values)

    # 4. Run actual ML prediction.
    prediction = get_model_prediction(input_df)

    # 5. Calculate confidence only if supported.
    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    # 6. Determine the educational environmental category.
    disaster_type = determine_environmental_category(
        values,
        prediction,
    )

    # 7. Generate a transparent interpretation.
    risk_interpretation = generate_interpretation(
        prediction,
        disaster_type,
    )

    # 8. Retrieve relevant preparedness guidance.
    recommended_steps = _RECOMMENDATIONS.get(
        disaster_type,
        _RECOMMENDATIONS["Elevated Environmental Risk"],
    )

    # 9. Save prediction history.
    save_prediction_history(
        db=db,
        current_user=current_user,
        values=values,
        prediction=prediction,
        disaster_type=disaster_type,
        confidence=confidence,
    )

    # 10. Return the existing API response contract.
    return schemas.PredictResponse(
        prediction_label=prediction,
        disaster_type=disaster_type,
        model_confidence=confidence,
        risk_interpretation=risk_interpretation,
        recommended_steps=recommended_steps,
    )
