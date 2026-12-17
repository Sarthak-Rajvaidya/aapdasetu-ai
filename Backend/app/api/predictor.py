
"""
============================================================
AAPDASETU AI - MULTI-HAZARD ASSESSMENT API
File: Backend/app/api/predictor.py
Version: 3.0.0
============================================================

Endpoint:
    POST /api/predict

Current legacy ML model:
    Rainfall
    Temperature
    Humidity

Legacy model output:
    0 = No elevated-risk pattern identified
    1 = Elevated-risk pattern identified

New assessment layer:
    - Rainfall intensity screening
    - Flood-related rainfall advisory
    - Extreme temperature measurement flag
    - Cyclone data availability assessment
    - Earthquake data availability assessment
    - Landslide data availability assessment
    - Drought data availability assessment

IMPORTANT:
    The existing Random Forest model is still binary.
    It does NOT predict six disaster categories.

    The new screening layer provides contextual advisories.
    It does not claim that a disaster will occur.

    Earthquake assessment requires seismic observations.
    Rainfall, temperature and humidity cannot predict
    earthquake occurrence.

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

MODEL_VERSION = "3.0.0"

LEGACY_MODEL_VERSION = "2.1.0"

INPUT_LIMITS = {
    "rainfall": (0.0, 1000.0),
    "temperature": (-50.0, 65.0),
    "humidity": (0.0, 100.0),
}

ALLOWED_RAINFALL_DURATIONS = {
    1, 3, 6, 12, 24
}

DISCLAIMER = (
    "Educational multi-hazard screening prototype only. "
    "The legacy machine-learning model is a binary "
    "environmental-pattern classifier and does not predict "
    "specific disasters. Contextual advisories are not "
    "official emergency warnings. Insufficient data means "
    "a hazard cannot be assessed, not that it is absent. "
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
# LEGACY MODEL LABELS
# ============================================================

NO_ELEVATED_RISK = (
    "No Elevated-Risk Pattern Identified"
)

ELEVATED_RISK = (
    "Elevated Environmental Risk"
)


# ============================================================
# RAINFALL REFERENCE
# ============================================================

"""
Informational 24-hour rainfall categories.

These are rainfall-intensity categories, not flood
probability thresholds.

They are applicable only when the supplied rainfall
measurement represents a 24-hour accumulation.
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
    """Resolve the configured model path."""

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
    """Validate the existing binary model."""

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

    actual_features = list(model_features)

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
        "Legacy model validated. Features=%s Classes=%s",
        actual_features,
        actual_classes,
    )


# ============================================================
# MODEL LOADING
# ============================================================

def load_model():
    """Load and validate the legacy binary model."""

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
            "AapdaSetu initialization started."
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
                "Model artifact was created with a different "
                "scikit-learn version. Retrain the model."
            )

        validate_loaded_model(
            loaded_model
        )

        _model = loaded_model
        _model_status = "ready"
        _model_load_error = None

        logger.info(
            "Legacy binary model loaded successfully. "
            "Model version=%s",
            LEGACY_MODEL_VERSION,
        )

    except Exception as exc:

        _model = None
        _model_status = "unavailable"
        _model_load_error = str(exc)

        logger.exception(
            "Model loading failed."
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
    """Validate the existing environmental inputs."""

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
# RAINFALL DURATION
# ============================================================

def get_rainfall_duration(
    data: schemas.PredictRequest,
) -> Optional[int]:
    """
    Read optional rainfall duration.

    Contextual information only.
    It is not currently a trained model feature.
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
            detail="Rainfall duration must be a valid number.",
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
    """Prepare the three legacy model features."""

    return pd.DataFrame(
        [[
            values["rainfall"],
            values["temperature"],
            values["humidity"],
        ]],
        columns=FEATURE_COLUMNS,
    )


# ============================================================
# LEGACY ML PREDICTION
# ============================================================

def get_model_prediction(
    input_df: pd.DataFrame,
) -> int:
    """Execute the existing binary classification model."""

    if _model is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "The legacy machine-learning model is "
                "unavailable. Check backend configuration."
            ),
        )

    try:

        raw_prediction = _model.predict(
            input_df
        )[0]

        prediction_value = float(
            raw_prediction
        )

        if (
            not math.isfinite(prediction_value)
            or prediction_value not in EXPECTED_MODEL_CLASSES
        ):
            raise ValueError(
                f"Unexpected prediction: {raw_prediction}"
            )

        return int(prediction_value)

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "Legacy ML inference failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "The legacy model could not complete "
                "its classification."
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
    Do not expose uncalibrated model probabilities.

    The binary model is not validated as a real-world
    disaster forecasting model.
    """

    return None


# ============================================================
# LEGACY MODEL LABEL
# ============================================================

def determine_disaster_type(
    prediction: int,
) -> str:
    """Return the legacy binary classification label."""

    if prediction == 1:
        return ELEVATED_RISK

    return NO_ELEVATED_RISK


# ============================================================
# RAINFALL CLASSIFICATION
# ============================================================

def classify_24_hour_rainfall(
    rainfall: float,
) -> Optional[str]:
    """Classify rainfall using the 24-hour reference."""

    if rainfall == 0:
        return "No Rainfall Recorded"

    for item in RAINFALL_REFERENCE:

        minimum = item["minimum_mm"]
        maximum = item["maximum_mm"]

        if rainfall < minimum:
            continue

        if maximum is None or rainfall <= maximum:
            return item["category"]

    return None


# ============================================================
# MULTI-HAZARD SCREENING
# ============================================================

def generate_hazard_screening(
    values: dict,
    rainfall_duration_hours: Optional[int],
) -> dict:
    """
    Generate contextual hazard screening.

    This function does not claim to predict a disaster.

    It uses only information currently supplied to the API.
    Hazard assessments requiring unavailable inputs are
    explicitly marked as insufficient data.
    """

    rainfall = values["rainfall"]
    temperature = values["temperature"]
    humidity = values["humidity"]

    hazards = []

    alerts = []

    # --------------------------------------------------------
    # 1. FLOOD-RELATED RAINFALL SCREENING
    # --------------------------------------------------------

    if rainfall_duration_hours == 24:

        rainfall_category = classify_24_hour_rainfall(
            rainfall
        )

        if rainfall >= 204.5:

            flood_status = "Heavy rainfall advisory"

            flood_level = "High rainfall concern"

            flood_message = (
                "The supplied 24-hour rainfall is in the "
                "extremely-heavy-rainfall category. This "
                "indicates a significant rainfall concern. "
                "Actual flood occurrence depends on river "
                "levels, drainage, soil saturation, terrain "
                "and local conditions."
            )

            alerts.append({
                "hazard": "Flood",
                "severity": "High rainfall concern",
                "message": flood_message,
            })

        elif rainfall >= 115.6:

            flood_status = "Very heavy rainfall advisory"

            flood_level = "Elevated rainfall concern"

            flood_message = (
                "The supplied 24-hour rainfall is in the "
                "very-heavy-rainfall category. Monitor local "
                "waterlogging, drainage and river conditions. "
                "This does not confirm flooding."
            )

            alerts.append({
                "hazard": "Flood",
                "severity": "Elevated rainfall concern",
                "message": flood_message,
            })

        elif rainfall >= 64.5:

            flood_status = "Heavy rainfall observation"

            flood_level = "Rainfall monitoring"

            flood_message = (
                "Heavy rainfall has been reported. Continue "
                "monitoring local drainage, water levels and "
                "official weather advisories."
            )

        else:

            flood_status = "No heavy-rainfall trigger"

            flood_level = "No rainfall advisory from this input"

            flood_message = (
                "The supplied 24-hour rainfall does not cross "
                "the heavy-rainfall reference category. This "
                "does not rule out flooding from other causes."
            )

        hazards.append({
            "hazard": "Flood",
            "status": flood_status,
            "screening_level": flood_level,
            "basis": (
                f"{rainfall} mm rainfall over 24 hours; "
                f"reference category: {rainfall_category}."
            ),
            "message": flood_message,
            "assessment_available": True,
        })

    else:

        hazards.append({
            "hazard": "Flood",
            "status": "Insufficient rainfall context",
            "screening_level": "Not assessed",
            "basis": (
                "A 24-hour rainfall measurement is required "
                "for the available rainfall reference."
            ),
            "message": (
                "Rainfall duration is unknown or is not "
                "24 hours. River level, soil moisture and "
                "drainage information are also unavailable. "
                "Flood occurrence cannot be assessed."
            ),
            "assessment_available": False,
        })

    # --------------------------------------------------------
    # 2. CYCLONE SCREENING
    # --------------------------------------------------------

    hazards.append({
        "hazard": "Cyclone",
        "status": "Insufficient data",
        "screening_level": "Not assessed",
        "basis": (
            "Wind speed, atmospheric pressure, coastal "
            "location, sea conditions and storm-track "
            "observations were not supplied."
        ),
        "message": (
            "Rainfall, temperature and humidity alone cannot "
            "establish cyclone development or landfall risk. "
            "Meteorological and location-specific observations "
            "are required."
        ),
        "assessment_available": False,
    })

    # --------------------------------------------------------
    # 3. EARTHQUAKE SCREENING
    # --------------------------------------------------------

    hazards.append({
        "hazard": "Earthquake",
        "status": "Seismic data required",
        "screening_level": "Not assessed",
        "basis": (
            "No seismic event, station or ground-motion "
            "measurements were supplied."
        ),
        "message": (
            "Weather measurements cannot predict earthquakes. "
            "Seismic event detection and ground-shaking "
            "assessment require seismic observations such as "
            "magnitude, depth, epicentral distance and "
            "ground-motion measurements."
        ),
        "assessment_available": False,
    })

    # --------------------------------------------------------
    # 4. LANDSLIDE SCREENING
    # --------------------------------------------------------

    hazards.append({
        "hazard": "Landslide",
        "status": "Terrain data required",
        "screening_level": "Not assessed",
        "basis": (
            "Slope, soil type, geology, terrain and "
            "antecedent rainfall history were not supplied."
        ),
        "message": (
            "Rainfall can contribute to landslide conditions, "
            "but local slope, geology, soil saturation and "
            "historical rainfall are needed for meaningful "
            "assessment."
        ),
        "assessment_available": False,
    })

    # --------------------------------------------------------
    # 5. HEATWAVE SCREENING
    # --------------------------------------------------------

    if temperature >= 50:

        heat_status = "Extreme temperature reading"

        heat_level = "Urgent measurement verification"

        heat_message = (
            "The reported temperature is exceptionally high. "
            "Verify the sensor, measurement location and "
            "observation source immediately. This reading "
            "alone does not establish an official heatwave."
        )

        alerts.append({
            "hazard": "Temperature",
            "severity": "Verify extreme reading",
            "message": heat_message,
        })

    else:

        heat_status = "Temperature recorded"

        heat_level = "Insufficient heatwave context"

        heat_message = (
            "A heatwave assessment requires location-specific "
            "temperature history, consecutive hot days, "
            "humidity and applicable regional criteria."
        )

    hazards.append({
        "hazard": "Heatwave",
        "status": heat_status,
        "screening_level": heat_level,
        "basis": (
            f"Reported ambient temperature: {temperature} °C; "
            f"relative humidity: {humidity}%."
        ),
        "message": heat_message,
        "assessment_available": False,
    })

    # --------------------------------------------------------
    # 6. DROUGHT SCREENING
    # --------------------------------------------------------

    hazards.append({
        "hazard": "Drought",
        "status": "Historical climate data required",
        "screening_level": "Not assessed",
        "basis": (
            "Long-term rainfall deficit, soil moisture and "
            "historical climate observations were not supplied."
        ),
        "message": (
            "Drought is a longer-term condition. A single "
            "rainfall, temperature and humidity measurement "
            "cannot establish drought risk."
        ),
        "assessment_available": False,
    })

    return {
        "assessment_type": "Contextual hazard screening",
        "hazards": hazards,
        "alerts": alerts,
        "hazards_assessed": sum(
            1 for item in hazards
            if item["assessment_available"]
        ),
        "hazards_requiring_more_data": sum(
            1 for item in hazards
            if not item["assessment_available"]
        ),
        "disclaimer": (
            "These are contextual screening results, not "
            "validated six-hazard ML predictions."
        ),
    }


# ============================================================
# RISK INTERPRETATION
# ============================================================

def generate_interpretation(
    prediction: int,
    screening: dict,
) -> str:
    """
    Combine the legacy model result with hazard screening.

    The binary ML output is explicitly kept separate from
    the contextual hazard assessments.
    """

    if prediction == 1:

        legacy_result = (
            "The existing binary environmental model "
            "identified an elevated-risk pattern."
        )

    else:

        legacy_result = (
            "The existing binary environmental model did "
            "not identify an elevated-risk pattern. This "
            "does not establish that conditions are safe."
        )

    alerts = screening["alerts"]

    if alerts:

        alert_text = " ".join(
            item["message"]
            for item in alerts
        )

    else:

        alert_text = (
            "No additional rainfall or extreme-temperature "
            "screening alert was generated from the supplied "
            "measurements."
        )

    return (
        f"{legacy_result} "
        f"Separate hazard screening: {alert_text} "
        "Cyclone, earthquake, landslide, heatwave and drought "
        "assessments require additional hazard-specific data "
        "where indicated. These results are not official "
        "warnings. Follow local-authority advisories."
    )


# ============================================================
# PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    values: dict,
    rainfall_duration_hours: Optional[int] = None,
) -> list:
    """Generate transparent descriptions of supplied inputs."""

    rainfall = values["rainfall"]
    temperature = values["temperature"]
    humidity = values["humidity"]

    if rainfall_duration_hours == 24:

        rainfall_category = classify_24_hour_rainfall(
            rainfall
        )

        rainfall_status = (
            rainfall_category or "Reference unavailable"
        )

        rainfall_interpretation = (
            "The supplied rainfall is reported over 24 hours. "
            "This category describes rainfall intensity; it "
            "does not confirm flood occurrence."
        )

    elif rainfall_duration_hours is not None:

        rainfall_status = "Duration recorded"

        rainfall_interpretation = (
            f"Rainfall was measured over "
            f"{rainfall_duration_hours} hour(s). The "
            "available reference categories apply to "
            "24-hour accumulation only."
        )

    else:

        rainfall_status = "Duration unknown"

        rainfall_interpretation = (
            "Rainfall duration is unavailable. A comparison "
            "with 24-hour rainfall reference categories "
            "cannot be established."
        )

    if temperature >= 50:

        temperature_status = "Verify extreme reading"

        temperature_interpretation = (
            "The reported temperature is exceptionally high. "
            "Verify the measurement source and sensor. "
            "An official heatwave assessment requires "
            "location and temperature history."
        )

    else:

        temperature_status = "Informational"

        temperature_interpretation = (
            "Ambient temperature recorded. Heat-related "
            "assessment requires regional criteria and "
            "temperature history."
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
            "parameter": "Rainfall Duration",
            "value": (
                rainfall_duration_hours
                if rainfall_duration_hours is not None
                else "Not supplied"
            ),
            "unit": "hours",
            "status": (
                "Recorded"
                if rainfall_duration_hours is not None
                else "Missing"
            ),
            "interpretation": (
                "Measurement period is used for contextual "
                "rainfall screening, not as a trained model "
                "feature."
            ),
        },
        {
            "parameter": "Temperature",
            "value": temperature,
            "unit": "°C",
            "status": temperature_status,
            "interpretation": temperature_interpretation,
        },
        {
            "parameter": "Humidity",
            "value": humidity,
            "unit": "%",
            "status": "Informational",
            "interpretation": (
                "Relative humidity recorded. Humidity alone "
                "cannot establish a cyclone, flood, drought "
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
    """Return the informational rainfall reference."""

    result = []

    for item in RAINFALL_REFERENCE:

        result.append({
            "category": item["category"],
            "minimum_mm": item["minimum_mm"],
            "maximum_mm": item["maximum_mm"],
            "measurement_period": "24 hours",
            "applicability": (
                "Informational 24-hour reference."
                if rainfall_duration_hours == 24
                else (
                    "Not directly comparable: input duration "
                    "is not 24 hours or is unknown."
                )
            ),
            "input_value_mm": values["rainfall"],
        })

    return result


# ============================================================
# RECOMMENDATIONS
# ============================================================

def generate_recommendations(
    screening: dict,
) -> list:
    """Generate recommendations based on available screening."""

    recommendations = []

    for alert in screening["alerts"]:

        if alert["hazard"] == "Flood":

            recommendations.extend([
                "Monitor official rainfall, river-level and "
                "local flood advisories.",

                "Avoid walking or driving through floodwater.",

                "Move away from overflowing rivers, drains "
                "and low-lying areas if local authorities "
                "issue an evacuation instruction.",
            ])

        elif alert["hazard"] == "Temperature":

            recommendations.extend([
                "Verify the temperature reading using a "
                "reliable weather station.",

                "Avoid unnecessary heat exposure while "
                "the extreme reading is being verified.",

                "Follow official heat-health advisories.",
            ])

    recommendations.extend([
        "Keep drinking water, essential medicines, "
        "a flashlight and emergency contacts available.",

        "Follow official government and local-authority "
        "instructions.",

        "Do not interpret missing hazard data or a "
        "no-alert result as confirmation of safety.",
    ])

    # Remove duplicate recommendations while preserving order.

    return list(dict.fromkeys(recommendations))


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
    """Save the legacy prediction using the existing DB model."""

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
                "The assessment was generated, but its "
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
    current_user=Depends(get_current_user_optional),
):
    """
    AapdaSetu AI assessment endpoint.

    Current processing:

        1. Check legacy model availability.
        2. Validate environmental inputs.
        3. Read rainfall measurement duration.
        4. Prepare legacy model input.
        5. Execute binary ML classification.
        6. Generate six-hazard contextual screening.
        7. Generate risk interpretation.
        8. Generate parameter analysis.
        9. Generate rainfall reference.
       10. Generate recommendations.
       11. Save legacy prediction history.
       12. Return backward-compatible response.

    NOTE:
        The current response schema is retained for
        compatibility. The complete structured hazard
        results will be exposed after the schemas.py update.
    """

    # --------------------------------------------------------
    # 1. MODEL AVAILABILITY
    # --------------------------------------------------------

    if _model is None:

        logger.error(
            "Legacy model unavailable: %s",
            _model_load_error,
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "The existing binary model is unavailable. "
                "Check model configuration and dependencies."
            ),
        )

    # --------------------------------------------------------
    # 2. INPUT VALIDATION
    # --------------------------------------------------------

    values = validate_inputs(
        data
    )

    # --------------------------------------------------------
    # 3. RAINFALL DURATION
    # --------------------------------------------------------

    rainfall_duration_hours = get_rainfall_duration(
        data
    )

    # --------------------------------------------------------
    # 4. MODEL INPUT
    # --------------------------------------------------------

    input_df = create_model_input(
        values
    )

    # --------------------------------------------------------
    # 5. LEGACY BINARY MODEL
    # --------------------------------------------------------

    prediction = get_model_prediction(
        input_df
    )

    confidence = get_model_confidence(
        input_df,
        prediction,
    )

    disaster_type = determine_disaster_type(
        prediction
    )

    # --------------------------------------------------------
    # 6. MULTI-HAZARD SCREENING
    # --------------------------------------------------------

    screening = generate_hazard_screening(
        values,
        rainfall_duration_hours,
    )

    # --------------------------------------------------------
    # 7. INTERPRETATION
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        prediction,
        screening,
    )

    # --------------------------------------------------------
    # 8. PARAMETER ANALYSIS
    # --------------------------------------------------------

    parameter_analysis = generate_parameter_analysis(
        values,
        rainfall_duration_hours,
    )

    # --------------------------------------------------------
    # 9. RAINFALL REFERENCE
    # --------------------------------------------------------

    rainfall_reference = generate_rainfall_reference(
        values,
        rainfall_duration_hours,
    )

    # --------------------------------------------------------
    # 10. RECOMMENDATIONS
    # --------------------------------------------------------

    recommended_steps = generate_recommendations(
        screening
    )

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
        "Assessment completed. "
        "LegacyPrediction=%s "
        "RainfallDuration=%s "
        "ScreeningAlerts=%s "
        "ModelVersion=%s",
        prediction,
        rainfall_duration_hours,
        len(screening["alerts"]),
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
