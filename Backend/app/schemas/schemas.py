
from datetime import datetime
import math
from typing import List, Optional, Literal, Dict, Any

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)


# ============================================================
# AUTHENTICATION
# ============================================================

class UserCreate(BaseModel):
    user_id: str = Field(..., min_length=3, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    email: Optional[EmailStr] = None
    age: Optional[int] = Field(None, ge=0, le=120)

    role: Literal["student", "elderly"] = "student"

    password: str = Field(
        ...,
        min_length=8,
        max_length=128,
    )

    @field_validator("user_id")
    @classmethod
    def user_id_no_spaces(cls, value: str) -> str:
        value = value.strip()

        if " " in value:
            raise ValueError("user_id cannot contain spaces")

        return value.lower()


class UserLogin(BaseModel):
    user_id: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    user_id: str
    name: str
    email: Optional[str] = None
    age: Optional[int] = None
    role: str
    created_at: datetime
    profile_image: Optional[str] = None

    class Config:
        from_attributes = True


class UserUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    age: Optional[int] = Field(None, ge=0, le=120)
    profile_image: Optional[str] = None


# ============================================================
# COURSES
# ============================================================

class CourseProgressUpdate(BaseModel):
    progress: int = Field(..., ge=0, le=100)

    viewed_sections: List[str] = Field(
        default_factory=list
    )


class CourseProgressOut(BaseModel):
    course_slug: str
    progress: int
    completed: bool

    viewed_sections: List[str] = Field(
        default_factory=list
    )


# ============================================================
# QUIZ
# ============================================================

class QuizAnswer(BaseModel):
    question_index: int = Field(..., ge=0)
    selected_option: int = Field(..., ge=0)


class QuizSubmission(BaseModel):
    answers: List[QuizAnswer] = Field(
        default_factory=list
    )

    time_taken_seconds: int = Field(
        default=0,
        ge=0,
    )


class QuizResultOut(BaseModel):
    score: int = Field(..., ge=0, le=100)
    correct_count: int = Field(..., ge=0)
    total_questions: int = Field(..., ge=0)

    weak_topics: List[str] = Field(
        default_factory=list
    )

    recommended_course: Optional[str] = None


# ============================================================
# SIMULATIONS
# ============================================================

class SimulationDecision(BaseModel):
    step_id: str = Field(..., min_length=1)
    option_id: str = Field(..., min_length=1)

    time_taken_seconds: float = Field(
        default=0,
        ge=0,
    )

    @field_validator("time_taken_seconds")
    @classmethod
    def validate_decision_time(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError(
                "time_taken_seconds must be a finite number"
            )

        return value


class SimulationSubmission(BaseModel):
    decisions: List[SimulationDecision] = Field(
        default_factory=list
    )

    total_time_seconds: int = Field(
        default=0,
        ge=0,
    )


class SimulationResultOut(BaseModel):
    score: int = Field(..., ge=0, le=100)

    decision_accuracy: int = Field(
        ...,
        ge=0,
        le=100,
    )

    response_time_score: int = Field(
        ...,
        ge=0,
        le=100,
    )

    safety_awareness: int = Field(
        ...,
        ge=0,
        le=100,
    )

    resource_management: int = Field(
        ...,
        ge=0,
        le=100,
    )

    correct_decisions: int = Field(..., ge=0)
    total_decisions: int = Field(..., ge=0)

    mistakes: List[str] = Field(
        default_factory=list
    )

    critical_mistake: Optional[str] = None
    recommended_training: Optional[str] = None
    ai_feedback: Optional[str] = None

    new_achievements: List[str] = Field(
        default_factory=list
    )


# ============================================================
# MULTI-HAZARD PREDICTOR - REQUEST MODELS
# ============================================================

class PredictRequest(BaseModel):
    """
    Multi-hazard environmental assessment request.

    The original three fields remain mandatory:

        rainfall
        temperature
        humidity

    All additional hazard-specific measurements are optional.

    IMPORTANT:
        Optional inputs do not automatically produce
        validated predictions. Each hazard requires an
        appropriate trained model or a clearly identified
        contextual assessment method.
    """

    # --------------------------------------------------------
    # GENERAL ENVIRONMENTAL INPUTS
    # --------------------------------------------------------

    rainfall: float = Field(
        ...,
        ge=0,
        le=1000,
        description="Rainfall accumulation in millimetres.",
        examples=[120.0],
    )

    temperature: float = Field(
        ...,
        ge=-50,
        le=65,
        description="Ambient temperature in degrees Celsius.",
        examples=[32.0],
    )

    humidity: float = Field(
        ...,
        ge=0,
        le=100,
        description="Relative humidity percentage.",
        examples=[75.0],
    )

    rainfall_duration_hours: Optional[int] = Field(
        default=None,
        description=(
            "Rainfall accumulation period in hours. "
            "Supported values: 1, 3, 6, 12, 24."
        ),
    )

    # --------------------------------------------------------
    # LOCATION INPUTS
    # --------------------------------------------------------

    state: Optional[str] = Field(
        default=None,
        max_length=100,
        description="Indian state or region.",
    )

    district: Optional[str] = Field(
        default=None,
        max_length=100,
        description="District or local administrative area.",
    )

    location: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Location or observation station name.",
    )

    latitude: Optional[float] = Field(
        default=None,
        ge=-90,
        le=90,
        description="Geographical latitude.",
    )

    longitude: Optional[float] = Field(
        default=None,
        ge=-180,
        le=180,
        description="Geographical longitude.",
    )

    # --------------------------------------------------------
    # FLOOD ASSESSMENT INPUTS
    # --------------------------------------------------------

    river_level_m: Optional[float] = Field(
        default=None,
        ge=0,
        le=100,
        description=(
            "Observed river or water level in metres. "
            "Must be interpreted against the local gauge datum."
        ),
    )

    soil_moisture_pct: Optional[float] = Field(
        default=None,
        ge=0,
        le=100,
        description="Measured soil moisture percentage.",
    )

    # --------------------------------------------------------
    # CYCLONE ASSESSMENT INPUTS
    # --------------------------------------------------------

    wind_speed_kmh: Optional[float] = Field(
        default=None,
        ge=0,
        le=500,
        description="Observed wind speed in kilometres per hour.",
    )

    atmospheric_pressure_hpa: Optional[float] = Field(
        default=None,
        ge=800,
        le=1100,
        description="Observed atmospheric pressure in hPa.",
    )

    sea_surface_temperature_c: Optional[float] = Field(
        default=None,
        ge=-5,
        le=45,
        description="Sea surface temperature in degrees Celsius.",
    )

    coastal_distance_km: Optional[float] = Field(
        default=None,
        ge=0,
        le=20000,
        description="Distance from the coast in kilometres.",
    )

    # --------------------------------------------------------
    # EARTHQUAKE / SEISMIC INPUTS
    # --------------------------------------------------------

    seismic_magnitude: Optional[float] = Field(
        default=None,
        ge=-2,
        le=10,
        description=(
            "Magnitude of an observed seismic event. "
            "Not a prediction of a future earthquake."
        ),
    )

    earthquake_depth_km: Optional[float] = Field(
        default=None,
        ge=0,
        le=1000,
        description="Observed earthquake focal depth in kilometres.",
    )

    epicentral_distance_km: Optional[float] = Field(
        default=None,
        ge=0,
        le=20000,
        description="Distance from the observed earthquake epicentre.",
    )

    pga_g: Optional[float] = Field(
        default=None,
        ge=0,
        le=10,
        description=(
            "Observed peak ground acceleration in units of g."
        ),
    )

    pgv_cm_s: Optional[float] = Field(
        default=None,
        ge=0,
        le=1000,
        description=(
            "Observed peak ground velocity in centimetres per second."
        ),
    )

    # --------------------------------------------------------
    # LANDSLIDE ASSESSMENT INPUTS
    # --------------------------------------------------------

    slope_angle_degrees: Optional[float] = Field(
        default=None,
        ge=0,
        le=90,
        description="Measured terrain slope angle in degrees.",
    )

    antecedent_rainfall_mm: Optional[float] = Field(
        default=None,
        ge=0,
        le=5000,
        description=(
            "Accumulated rainfall over a documented prior period."
        ),
    )

    soil_type: Optional[str] = Field(
        default=None,
        max_length=100,
        description="Observed or mapped soil type.",
    )

    # --------------------------------------------------------
    # HEATWAVE ASSESSMENT INPUTS
    # --------------------------------------------------------

    maximum_temperature_c: Optional[float] = Field(
        default=None,
        ge=-50,
        le=65,
        description="Observed daily maximum temperature.",
    )

    consecutive_hot_days: Optional[int] = Field(
        default=None,
        ge=0,
        le=365,
        description="Number of consecutive unusually hot days.",
    )

    # --------------------------------------------------------
    # DROUGHT ASSESSMENT INPUTS
    # --------------------------------------------------------

    rainfall_deficit_pct: Optional[float] = Field(
        default=None,
        ge=-100,
        le=100,
        description=(
            "Rainfall departure from the relevant long-term "
            "normal, expressed as a percentage."
        ),
    )

    # --------------------------------------------------------
    # VALIDATION
    # --------------------------------------------------------

    @field_validator(
        "rainfall",
        "temperature",
        "humidity",
        "latitude",
        "longitude",
        "river_level_m",
        "soil_moisture_pct",
        "wind_speed_kmh",
        "atmospheric_pressure_hpa",
        "sea_surface_temperature_c",
        "coastal_distance_km",
        "seismic_magnitude",
        "earthquake_depth_km",
        "epicentral_distance_km",
        "pga_g",
        "pgv_cm_s",
        "slope_angle_degrees",
        "antecedent_rainfall_mm",
        "maximum_temperature_c",
        "rainfall_deficit_pct",
        mode="before",
    )
    @classmethod
    def validate_finite_measurements(cls, value):
        if value is None:
            return value

        numeric_value = float(value)

        if not math.isfinite(numeric_value):
            raise ValueError(
                "Measurement values must be finite numbers."
            )

        return numeric_value

    @field_validator("rainfall_duration_hours")
    @classmethod
    def validate_rainfall_duration(
        cls,
        value: Optional[int],
    ) -> Optional[int]:

        if value is not None and value not in {1, 3, 6, 12, 24}:
            raise ValueError(
                "Rainfall duration must be 1, 3, 6, 12 or 24 hours."
            )

        return value

    @field_validator("soil_type")
    @classmethod
    def validate_soil_type(
        cls,
        value: Optional[str],
    ) -> Optional[str]:

        if value is None:
            return None

        value = value.strip()

        if not value:
            return None

        return value

    @field_validator(
        "state",
        "district",
        "location",
    )
    @classmethod
    def clean_location_fields(
        cls,
        value: Optional[str],
    ) -> Optional[str]:

        if value is None:
            return None

        value = value.strip()

        return value or None

    @model_validator(mode="after")
    def validate_coordinate_pair(self):
        if (
            self.latitude is not None
            and self.longitude is None
        ):
            raise ValueError(
                "Longitude is required when latitude is supplied."
            )

        if (
            self.longitude is not None
            and self.latitude is None
        ):
            raise ValueError(
                "Latitude is required when longitude is supplied."
            )

        return self


# ============================================================
# MULTI-HAZARD PREDICTOR - RESPONSE MODELS
# ============================================================

class HazardAssessment(BaseModel):
    """
    Assessment for one specific hazard.

    status:
        Human-readable assessment status.

    screening_level:
        Descriptive screening category, not automatically
        a calibrated probability or official warning.

    assessment_available:
        True only when the current assessment method has
        enough information to produce its stated result.
    """

    hazard: str = Field(
        ...,
        min_length=1,
        max_length=100,
    )

    status: str = Field(
        ...,
        min_length=1,
        max_length=150,
    )

    screening_level: str = Field(
        ...,
        min_length=1,
        max_length=150,
    )

    basis: str = ""

    message: str = ""

    assessment_available: bool = False


class HazardAlert(BaseModel):
    """
    Contextual alert generated from an assessment.

    This is not an official government emergency warning.
    """

    hazard: str = Field(
        ...,
        min_length=1,
        max_length=100,
    )

    severity: str = Field(
        ...,
        min_length=1,
        max_length=100,
    )

    message: str = Field(
        ...,
        min_length=1,
    )


class HazardScreening(BaseModel):
    """
    Structured multi-hazard screening response.
    """

    assessment_type: str = (
        "Contextual hazard screening"
    )

    hazards: List[HazardAssessment] = Field(
        default_factory=list
    )

    alerts: List[HazardAlert] = Field(
        default_factory=list
    )

    hazards_assessed: int = Field(
        default=0,
        ge=0,
    )

    hazards_requiring_more_data: int = Field(
        default=0,
        ge=0,
    )

    disclaimer: str = (
        "Contextual assessment only. Not an official warning."
    )



class PredictResponse(BaseModel):
    """
    Multi-hazard prediction response.

    prediction_label is retained for legacy compatibility:
        0 = No recorded event
        1 = Model selected a recorded disaster class

    model_prediction contains the actual multi-class
    machine-learning output.
    """

    prediction_label: Literal[0, 1] = Field(
        ...,
        description="Legacy numeric compatibility field.",
    )

    model_prediction: Optional[str] = Field(
        default=None,
        description=(
            "Actual model class: Cyclone, Flood, "
            "or No recorded event."
        ),
    )

    disaster_type: str = Field(
        ...,
        min_length=1,
        max_length=100,
    )

    model_confidence: Optional[float] = Field(
        default=None,
        ge=0,
        le=1,
    )

    risk_interpretation: str = Field(
        ...,
        min_length=1,
    )

    recommended_steps: List[str] = Field(
        default_factory=list,
    )

    parameter_analysis: List[Dict[str, Any]] = Field(
        default_factory=list,
    )

    rainfall_reference: List[Dict[str, Any]] = Field(
        default_factory=list,
    )

    hazard_screening: Optional[HazardScreening] = Field(
        default=None,
    )

    disclaimer: str = (
        "Educational multi-hazard assessment only. This "
        "application is not an official disaster warning "
        "or emergency forecasting system. Follow government "
        "and local-authority advisories."
    )


    # --------------------------------------------------------
    # GENERAL ASSESSMENT
    # --------------------------------------------------------

    risk_interpretation: str = Field(
        ...,
        min_length=1,
    )

    recommended_steps: List[str] = Field(
        default_factory=list
    )

    parameter_analysis: List[Dict[str, Any]] = Field(
        default_factory=list
    )

    rainfall_reference: List[Dict[str, Any]] = Field(
        default_factory=list
    )

    # --------------------------------------------------------
    # NEW STRUCTURED MULTI-HAZARD RESPONSE
    # --------------------------------------------------------

    hazard_screening: Optional[HazardScreening] = Field(
        default=None,
        description=(
            "Separate hazard assessments and contextual alerts. "
            "Will be populated by the updated predictor endpoint."
        ),
    )

    disclaimer: str = (
        "Educational multi-hazard assessment only. This "
        "application is not an official disaster warning or "
        "emergency forecasting system. Follow government and "
        "local-authority advisories."
    )


# ============================================================
# AI ASSISTANT
# ============================================================

class ChatRequest(BaseModel):
    message: str = Field(
        ...,
        min_length=1,
        max_length=2000,
    )

    session_id: Optional[int] = None

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError(
                "Message cannot be empty."
            )

        return value


class ChatSourceOut(BaseModel):
    title: str
    disaster_type: str


class ChatResponse(BaseModel):
    session_id: int
    reply: str

    sources: List[ChatSourceOut] = Field(
        default_factory=list
    )

    provider: str


# ============================================================
# DASHBOARD
# ============================================================

class ReadinessBreakdown(BaseModel):
    overall: int
    knowledge: int
    decision_making: int
    emergency_response: int
    disaster_awareness: int


class PerformanceTrendPoint(BaseModel):
    date: str
    score: int

    type: Literal[
        "quiz",
        "simulation",
    ]


class SimulationCapabilities(BaseModel):
    decision_accuracy: int
    response_time_score: int
    safety_awareness: int
    resource_management: int


class CapabilityScores(BaseModel):
    knowledge: int
    decision_making: int
    emergency_response: int
    disaster_awareness: int


class ActivityHistoryPoint(BaseModel):
    date: str
    count: int


class RecentActivityItem(BaseModel):
    type: Literal[
        "quiz",
        "simulation",
    ]

    title: str
    score: int
    completed_at: datetime


class DashboardOut(BaseModel):
    name: str

    readiness: ReadinessBreakdown

    course_progress: List[CourseProgressOut] = Field(
        default_factory=list
    )

    recent_simulations: list = Field(
        default_factory=list
    )

    recent_quizzes: list = Field(
        default_factory=list
    )

    performance_trend: List[PerformanceTrendPoint] = Field(
        default_factory=list
    )

    simulation_capabilities: SimulationCapabilities

    capability_scores: CapabilityScores

    activity_history: List[ActivityHistoryPoint] = Field(
        default_factory=list
    )

    recent_activity: List[RecentActivityItem] = Field(
        default_factory=list
    )

    achievements_unlocked: int
    achievements_total: int

    learning_streak_days: int

    recommended_training: Optional[str] = None
    recommendation_reason: Optional[str] = None
