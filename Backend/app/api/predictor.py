
"""
============================================================
AAPDASETU AI - MULTI-HAZARD PREDICTOR
File: Backend/app/api/predictor.py

ML model:
    Cyclone
    Flood
    No recorded event

The current ML model uses:
    Rainfall
    Temperature
    Humidity

Other hazards are assessed separately using the
availability of their relevant input measurements.

This is an educational prototype, not an official
disaster forecasting or warning system.
============================================================
"""

import logging
import math
import joblib
from pathlib import Path
from typing import Any, Dict, Optional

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

SUPPORTED_MODEL_CLASSES = {
    "Cyclone",
    "Flood",
    "No recorded event",
}


# ============================================================
# MODEL LOADING
# ============================================================

_model = None
_model_load_error = None


def load_model():
    """
    Load the trained multi-class model.

    The artifact must expose:
        predict()
        classes_

    The model is expected to use the three feature
    columns declared in FEATURE_COLUMNS.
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
                f"Model file not found: {model_path}"
            )

        with model_path.open("rb") as model_file:
            loaded_model = pickle.load(model_file)

        if not callable(
            getattr(loaded_model, "predict", None)
        ):
            raise ValueError(
                "The model does not implement predict()."
            )

        classes = getattr(
            loaded_model,
            "classes_",
            None,
        )

        if classes is None:
            raise ValueError(
                "The model does not expose classes_."
            )

        actual_classes = {
            str(value).strip()
            for value in classes
        }

        if not actual_classes.issubset(
            SUPPORTED_MODEL_CLASSES
        ):
            raise ValueError(
                "Unexpected model classes: "
                f"{actual_classes}"
            )

        model_features = getattr(
            loaded_model,
            "feature_names_in_",
            None,
        )

        if model_features is not None:
            if list(model_features) != FEATURE_COLUMNS:
                raise ValueError(
                    "Model feature names/order do not match "
                    f"{FEATURE_COLUMNS}. Found: "
                    f"{list(model_features)}"
                )

        _model = loaded_model
        _model_load_error = None

        logger.info(
            "AapdaSetu multi-class model loaded. "
            "Classes: %s",
            sorted(actual_classes),
        )

    except Exception as exc:
        _model = None
        _model_load_error = str(exc)

        logger.exception(
            "Failed to load AapdaSetu model."
        )


load_model()


# ============================================================
# RECOMMENDATIONS
# ============================================================

_RECOMMENDATIONS = {
    "Flood": [
        "Monitor official rainfall, river-level and flood advisories.",
        "Identify safe evacuation routes and nearby higher ground.",
        "Keep drinking water, essential medicines and documents protected.",
        "Never walk or drive through floodwater.",
    ],

    "Cyclone": [
        "Monitor official IMD cyclone bulletins and local-authority instructions.",
        "Keep an emergency kit, drinking water and essential medicines ready.",
        "Secure loose outdoor objects where it is safe to do so.",
        "Avoid beaches, coastal areas and exposed locations during official warnings.",
    ],

    "No recorded event": [
        "Continue monitoring official weather and disaster advisories.",
        "Keep an emergency kit and family communication plan ready.",
        "Review nearby evacuation routes and safe locations.",
        "Remember that the model result does not guarantee safe conditions.",
    ],

    "General Environmental Assessment": [
        "Monitor official weather and disaster-management advisories.",
        "Keep essential medicines, drinking water and emergency supplies ready.",
        "Check local environmental measurements regularly.",
        "Follow instructions issued by local emergency authorities.",
    ],
}


# ============================================================
# INPUT VALIDATION
# ============================================================

def validate_inputs(
    data: schemas.PredictRequest,
) -> Dict[str, float]:
    """
    Validate the three mandatory ML inputs.
    Additional optional fields are validated by Pydantic.
    """

    raw_values = {
        "rainfall": data.rainfall,
        "temperature": data.temperature,
        "humidity": data.humidity,
    }

    validated = {}

    for field, value in raw_values.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise HTTPException(
                status_code=422,
                detail=f"{field} must be a valid number.",
            )

        if not math.isfinite(number):
            raise HTTPException(
                status_code=422,
                detail=f"{field} must be finite.",
            )

        minimum, maximum = INPUT_LIMITS[field]

        if not minimum <= number <= maximum:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"{field} must be between "
                    f"{minimum} and {maximum}."
                ),
            )

        validated[field] = number

    return validated


# ============================================================
# MODEL INPUT
# ============================================================

def create_model_input(
    values: Dict[str, float],
) -> pd.DataFrame:
    """
    Create a DataFrame with the exact feature names
    and order used during model training.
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
# MULTI-CLASS ML PREDICTION
# ============================================================

def get_model_prediction(
    input_df: pd.DataFrame,
) -> str:
    """
    Return the actual string class from the model.

    Expected:
        Cyclone
        Flood
        No recorded event
    """

    try:
        raw_prediction = _model.predict(input_df)[0]

        prediction = str(
            raw_prediction
        ).strip()

        if prediction not in SUPPORTED_MODEL_CLASSES:
            raise ValueError(
                f"Unexpected model output: {prediction}"
            )

        return prediction

    except Exception as exc:
        logger.exception(
            "Multi-class model prediction failed."
        )

        raise HTTPException(
            status_code=500,
            detail=(
                "The machine-learning prediction "
                "could not be completed."
            ),
        ) from exc


# ============================================================
# MODEL PROBABILITY
# ============================================================

def get_model_confidence(
    input_df: pd.DataFrame,
    prediction: str,
) -> Optional[float]:
    """
    The current model has not been confirmed as calibrated.

    Therefore, do not present predict_proba() as a reliable
    real-world probability or calibrated confidence.

    Return None until a calibration procedure has been
    performed and evaluated.
    """

    return None


# ============================================================
# LEGACY NUMERIC LABEL
# ============================================================

def get_legacy_prediction_label(
    prediction: str,
) -> int:
    """
    Preserve the old API and database numeric field.

    0 = No recorded event
    1 = A recorded disaster class was selected
    """

    if prediction == "No recorded event":
        return 0

    return 1


# ============================================================
# GENERAL INTERPRETATION
# ============================================================

def generate_interpretation(
    prediction: str,
) -> str:

    if prediction == "No recorded event":
        return (
            "The trained multi-class model selected "
            "'No recorded event' for the supplied rainfall, "
            "temperature and humidity values. This does not "
            "mean that all disaster risks are absent. The "
            "model is based on a small historical dataset and "
            "does not establish real-world forecasting accuracy."
        )

    return (
        f"The trained multi-class model selected '{prediction}' "
        "from the supplied rainfall, temperature and humidity "
        "values. This is an exploratory historical-data "
        "classification, not confirmation that a disaster is "
        "occurring or will occur. Check official advisories."
    )


# ============================================================
# HAZARD ASSESSMENT HELPERS
# ============================================================

def make_assessment(
    hazard: str,
    available: bool,
    basis: str,
    message: str,
) -> schemas.HazardAssessment:

    if available:
        status = "Screening data available"
        level = "Requires local validation"
    else:
        status = "Insufficient data"
        level = "Not assessed"

    return schemas.HazardAssessment(
        hazard=hazard,
        status=status,
        screening_level=level,
        basis=basis,
        message=message,
        assessment_available=available,
    )


def generate_hazard_screening(
    data: schemas.PredictRequest,
    model_prediction: str,
) -> schemas.HazardScreening:
    """
    Generate six separate hazard assessments.

    This function does not invent probabilities or
    claim that the untrained hazards have ML predictions.
    """

    hazards = []

    # --------------------------------------------------------
    # 1. FLOOD
    # --------------------------------------------------------

    flood_inputs = []

    if data.rainfall_duration_hours is not None:
        flood_inputs.append(
            f"rainfall duration: "
            f"{data.rainfall_duration_hours} hours"
        )

    if data.river_level_m is not None:
        flood_inputs.append(
            f"river level: {data.river_level_m} m"
        )

    if data.soil_moisture_pct is not None:
        flood_inputs.append(
            f"soil moisture: {data.soil_moisture_pct}%"
        )

    flood_available = bool(flood_inputs)

    if flood_available:
        flood_basis = (
            "Additional flood-related measurements supplied: "
            + ", ".join(flood_inputs)
            + f". Rainfall accumulation supplied: {data.rainfall} mm."
        )

        flood_message = (
            "Flood-related observations are available for "
            "contextual screening. River gauge datum, rainfall "
            "period, catchment conditions and local flood "
            "thresholds are required for a meaningful risk level. "
            "The ML model's Flood class is a historical-data "
            "classification, not a flood warning."
        )
    else:
        flood_basis = (
            "Only general rainfall, temperature and humidity "
            "measurements are available."
        )

        flood_message = (
            "Provide rainfall accumulation duration, river level "
            "or soil moisture for a more informative flood "
            "screening. Rainfall alone cannot establish flood risk."
        )

    hazards.append(
        make_assessment(
            "Flood",
            flood_available,
            flood_basis,
            flood_message,
        )
    )

    # --------------------------------------------------------
    # 2. CYCLONE
    # --------------------------------------------------------

    cyclone_inputs = []

    if data.wind_speed_kmh is not None:
        cyclone_inputs.append(
            f"wind speed: {data.wind_speed_kmh} km/h"
        )

    if data.atmospheric_pressure_hpa is not None:
        cyclone_inputs.append(
            f"atmospheric pressure: "
            f"{data.atmospheric_pressure_hpa} hPa"
        )

    if data.sea_surface_temperature_c is not None:
        cyclone_inputs.append(
            f"sea surface temperature: "
            f"{data.sea_surface_temperature_c} °C"
        )

    if data.coastal_distance_km is not None:
        cyclone_inputs.append(
            f"coastal distance: {data.coastal_distance_km} km"
        )

    cyclone_available = (
        data.wind_speed_kmh is not None
        and data.atmospheric_pressure_hpa is not None
    )

    if cyclone_available:
        cyclone_basis = (
            "Wind and pressure observations supplied. "
            + "; ".join(cyclone_inputs)
        )

        cyclone_message = (
            "Wind and atmospheric pressure measurements are "
            "available for contextual screening. Cyclone "
            "identification and forecasting require official "
            "meteorological observations, storm location, "
            "movement and time-series data."
        )
    else:
        cyclone_basis = (
            "Supplied cyclone-related measurements: "
            + (
                "; ".join(cyclone_inputs)
                if cyclone_inputs
                else "none"
            )
        )

        cyclone_message = (
            "Wind speed and atmospheric pressure are both "
            "needed for this prototype's basic cyclone "
            "screening. Sea surface temperature and coastal "
            "distance provide additional context."
        )

    hazards.append(
        make_assessment(
            "Cyclone",
            cyclone_available,
            cyclone_basis,
            cyclone_message,
        )
    )

    # --------------------------------------------------------
    # 3. EARTHQUAKE
    # --------------------------------------------------------

    seismic_inputs = []

    if data.seismic_magnitude is not None:
        seismic_inputs.append(
            f"magnitude: {data.seismic_magnitude}"
        )

    if data.earthquake_depth_km is not None:
        seismic_inputs.append(
            f"depth: {data.earthquake_depth_km} km"
        )

    if data.epicentral_distance_km is not None:
        seismic_inputs.append(
            f"epicentral distance: "
            f"{data.epicentral_distance_km} km"
        )

    if data.pga_g is not None:
        seismic_inputs.append(
            f"PGA: {data.pga_g} g"
        )

    if data.pgv_cm_s is not None:
        seismic_inputs.append(
            f"PGV: {data.pgv_cm_s} cm/s"
        )

    earthquake_available = (
        data.seismic_magnitude is not None
        and (
            data.pga_g is not None
            or data.pgv_cm_s is not None
            or data.epicentral_distance_km is not None
        )
    )

    if earthquake_available:
        earthquake_basis = (
            "Observed seismic measurements: "
            + "; ".join(seismic_inputs)
        )

        earthquake_message = (
            "Seismic event and/or ground-motion measurements "
            "are available for preliminary impact screening. "
            "This does not predict a future earthquake. "
            "Reliable impact assessment also depends on local "
            "soil, building vulnerability and authoritative "
            "seismic information."
        )
    else:
        earthquake_basis = (
            "Supplied seismic measurements: "
            + (
                "; ".join(seismic_inputs)
                if seismic_inputs
                else "none"
            )
        )

        earthquake_message = (
            "Provide an observed event magnitude and at least "
            "one of PGA, PGV or epicentral distance for "
            "preliminary seismic impact screening. Weather "
            "measurements cannot predict earthquakes."
        )

    hazards.append(
        make_assessment(
            "Earthquake",
            earthquake_available,
            earthquake_basis,
            earthquake_message,
        )
    )

    # --------------------------------------------------------
    # 4. LANDSLIDE
    # --------------------------------------------------------

    landslide_inputs = []

    if data.slope_angle_degrees is not None:
        landslide_inputs.append(
            f"slope angle: {data.slope_angle_degrees} degrees"
        )

    if data.antecedent_rainfall_mm is not None:
        landslide_inputs.append(
            f"antecedent rainfall: "
            f"{data.antecedent_rainfall_mm} mm"
        )

    if data.soil_type:
        landslide_inputs.append(
            f"soil type: {data.soil_type}"
        )

    landslide_available = (
        data.slope_angle_degrees is not None
        and data.antecedent_rainfall_mm is not None
    )

    if landslide_available:
        landslide_basis = (
            "Terrain and prior rainfall observations: "
            + "; ".join(landslide_inputs)
        )

        landslide_message = (
            "Slope and antecedent rainfall observations are "
            "available for contextual landslide screening. "
            "Geology, drainage, land cover and locally validated "
            "rainfall thresholds are still required."
        )
    else:
        landslide_basis = (
            "Supplied landslide-related measurements: "
            + (
                "; ".join(landslide_inputs)
                if landslide_inputs
                else "none"
            )
        )

        landslide_message = (
            "Provide both slope angle and antecedent rainfall "
            "for the prototype's basic landslide screening. "
            "Soil type provides additional context."
        )

    hazards.append(
        make_assessment(
            "Landslide",
            landslide_available,
            landslide_basis,
            landslide_message,
        )
    )

    # --------------------------------------------------------
    # 5. HEATWAVE
    # --------------------------------------------------------

    heatwave_available = (
        data.maximum_temperature_c is not None
        and data.consecutive_hot_days is not None
    )

    if heatwave_available:
        heatwave_basis = (
            f"Maximum temperature: "
            f"{data.maximum_temperature_c} °C; "
            f"consecutive hot days: "
            f"{data.consecutive_hot_days}."
        )

        heatwave_message = (
            "Daily maximum temperature and duration information "
            "are available for contextual heatwave screening. "
            "Official heatwave classification requires the "
            "applicable regional and seasonal criteria."
        )
    else:
        heatwave_basis = (
            "Maximum temperature and/or consecutive hot-day "
            "information is missing."
        )

        heatwave_message = (
            "Provide daily maximum temperature and consecutive "
            "hot-day observations. A single temperature reading "
            "cannot establish a heatwave."
        )

    hazards.append(
        make_assessment(
            "Heatwave",
            heatwave_available,
            heatwave_basis,
            heatwave_message,
        )
    )

    # --------------------------------------------------------
    # 6. DROUGHT
    # --------------------------------------------------------

    drought_available = (
        data.rainfall_deficit_pct is not None
        and data.soil_moisture_pct is not None
    )

    if drought_available:
        drought_basis = (
            f"Rainfall deficit: "
            f"{data.rainfall_deficit_pct}%; "
            f"soil moisture: {data.soil_moisture_pct}%."
        )

        drought_message = (
            "Rainfall departure and soil moisture measurements "
            "are available for contextual drought screening. "
            "A meaningful drought assessment requires a defined "
            "reference period, regional normal and longer-term "
            "observations."
        )
    else:
        drought_basis = (
            "Rainfall deficit and/or soil moisture information "
            "is missing."
        )

        drought_message = (
            "Provide rainfall deficit against a documented "
            "long-term normal and soil moisture measurements. "
            "A single rainfall observation cannot establish drought."
        )

    hazards.append(
        make_assessment(
            "Drought",
            drought_available,
            drought_basis,
            drought_message,
        )
    )

    # --------------------------------------------------------
    # CONTEXTUAL ALERTS
    # --------------------------------------------------------

    alerts = []

    if model_prediction == "Flood":
        alerts.append(
            schemas.HazardAlert(
                hazard="Flood",
                severity="Model classification",
                message=(
                    "The exploratory ML model selected the Flood "
                    "class. This is not confirmation of an active "
                    "flood or an official warning. Check local "
                    "river levels and official flood advisories."
                ),
            )
        )

    elif model_prediction == "Cyclone":
        alerts.append(
            schemas.HazardAlert(
                hazard="Cyclone",
                severity="Model classification",
                message=(
                    "The exploratory ML model selected the Cyclone "
                    "class. This is not confirmation of an active "
                    "cyclone or an official warning. Check official "
                    "meteorological bulletins."
                ),
            )
        )

    assessed_count = sum(
        1 for item in hazards
        if item.assessment_available
    )

    insufficient_count = len(hazards) - assessed_count

    return schemas.HazardScreening(
        assessment_type="Multi-hazard contextual screening",
        hazards=hazards,
        alerts=alerts,
        hazards_assessed=assessed_count,
        hazards_requiring_more_data=insufficient_count,
        disclaimer=(
            "These assessments are educational screening results, "
            "not calibrated hazard probabilities or official "
            "government warnings. Follow official advisories."
        ),
    )


# ============================================================
# PARAMETER ANALYSIS
# ============================================================

def generate_parameter_analysis(
    data: schemas.PredictRequest,
) -> list:

    return [
        {
            "parameter": "Rainfall",
            "value": data.rainfall,
            "unit": "mm",
            "description": (
                "Rainfall accumulation supplied for model inference."
            ),
        },
        {
            "parameter": "Temperature",
            "value": data.temperature,
            "unit": "°C",
            "description": (
                "Ambient temperature supplied for model inference."
            ),
        },
        {
            "parameter": "Humidity",
            "value": data.humidity,
            "unit": "%",
            "description": (
                "Relative humidity supplied for model inference."
            ),
        },
        {
            "parameter": "Rainfall duration",
            "value": data.rainfall_duration_hours,
            "unit": "hours",
            "description": (
                "Optional rainfall accumulation period."
            ),
        },
        {
            "parameter": "Wind speed",
            "value": data.wind_speed_kmh,
            "unit": "km/h",
            "description": (
                "Optional cyclone-related observation."
            ),
        },
        {
            "parameter": "River level",
            "value": data.river_level_m,
            "unit": "m",
            "description": (
                "Optional river gauge measurement; interpret "
                "against the local gauge datum."
            ),
        },
        {
            "parameter": "Seismic magnitude",
            "value": data.seismic_magnitude,
            "unit": "magnitude",
            "description": (
                "Optional measurement of an observed seismic event."
            ),
        },
    ]


# ============================================================
# RAINFALL REFERENCE
# ============================================================

def generate_rainfall_reference(
    data: schemas.PredictRequest,
) -> list:
    """
    Return the supplied rainfall measurement transparently.

    No universal flood-risk threshold is inferred here.
    """

    return [
        {
            "parameter": "Rainfall accumulation",
            "value": data.rainfall,
            "unit": "mm",
        },
        {
            "parameter": "Accumulation duration",
            "value": data.rainfall_duration_hours,
            "unit": "hours",
        },
        {
            "interpretation": (
                "Rainfall values must be interpreted using "
                "the applicable local meteorological reference "
                "and accumulation period. They are not, by "
                "themselves, flood probabilities."
            ),
        },
    ]


# ============================================================
# DATABASE HISTORY
# ============================================================

def save_prediction_history(
    db: Session,
    current_user,
    values: Dict[str, float],
    prediction_label: int,
    disaster_type: str,
    confidence: Optional[float],
):
    """
    Preserve the existing PredictionHistory table structure.

    The database receives the legacy integer label.
    The multi-class string is stored in disaster_type.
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
            predicted_label=prediction_label,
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
    Generate a multi-class model result and six separate
    contextual hazard assessments.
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
                "The multi-class ML model is unavailable. "
                "Check the model file and Python environment."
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
    # 4. MULTI-CLASS PREDICTION
    # --------------------------------------------------------

    model_prediction = get_model_prediction(
        input_df
    )

    # --------------------------------------------------------
    # 5. LEGACY NUMERIC LABEL
    # --------------------------------------------------------

    prediction_label = get_legacy_prediction_label(
        model_prediction
    )

    # --------------------------------------------------------
    # 6. CONFIDENCE
    # --------------------------------------------------------

    confidence = get_model_confidence(
        input_df,
        model_prediction,
    )

    # --------------------------------------------------------
    # 7. GENERAL INTERPRETATION
    # --------------------------------------------------------

    risk_interpretation = generate_interpretation(
        model_prediction
    )

    # --------------------------------------------------------
    # 8. HAZARD SCREENING
    # --------------------------------------------------------

    hazard_screening = generate_hazard_screening(
        data,
        model_prediction,
    )

    # --------------------------------------------------------
    # 9. RECOMMENDATIONS
    # --------------------------------------------------------

    recommended_steps = _RECOMMENDATIONS.get(
        model_prediction,
        _RECOMMENDATIONS[
            "General Environmental Assessment"
        ],
    )

    # --------------------------------------------------------
    # 10. PARAMETER ANALYSIS
    # --------------------------------------------------------

    parameter_analysis = generate_parameter_analysis(
        data
    )

    rainfall_reference = generate_rainfall_reference(
        data
    )

    # --------------------------------------------------------
    # 11. DATABASE HISTORY
    # --------------------------------------------------------

    save_prediction_history(
        db=db,
        current_user=current_user,
        values=values,
        prediction_label=prediction_label,
        disaster_type=model_prediction,
        confidence=confidence,
    )

    # --------------------------------------------------------
    # 12. RESPONSE
    # --------------------------------------------------------

    return schemas.PredictResponse(
        prediction_label=prediction_label,
        model_prediction=model_prediction,
        disaster_type=model_prediction,
        model_confidence=confidence,
        risk_interpretation=risk_interpretation,
        recommended_steps=recommended_steps,
        parameter_analysis=parameter_analysis,
        rainfall_reference=rainfall_reference,
        hazard_screening=hazard_screening,
    )
