
from datetime import datetime
import math
from typing import List, Optional, Literal, Dict, Any

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    field_validator,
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
# AI DISASTER RISK PREDICTOR
# ============================================================

class PredictRequest(BaseModel):
    """
    Environmental input values for the trained
    binary environmental risk classification model.

    Model features:
        1. Rainfall
        2. Temperature
        3. Humidity

    Important:
        These inputs do not identify a specific disaster.
        The model produces a binary classification only.
    """

    rainfall: float = Field(
        ...,
        ge=0,
        le=1000,
        description="Rainfall in millimetres (0–1000 mm).",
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
        description="Relative humidity percentage (0–100%).",
        examples=[75.0],
    )

    @field_validator(
        "rainfall",
        "temperature",
        "humidity",
    )
    @classmethod
    def validate_finite_environmental_values(
        cls,
        value: float,
    ) -> float:
        if not math.isfinite(value):
            raise ValueError(
                "Environmental values must be finite numbers."
            )

        return value


class PredictResponse(BaseModel):
    """
    Response returned by AapdaSetu AI.

    The model prediction and environmental reference
    analysis are deliberately kept separate.

    prediction_label:
        0 = No elevated-risk pattern identified.
        1 = Elevated-risk pattern identified.

    model_confidence:
        Nullable because uncalibrated model probabilities
        must not be presented as real-world confidence.
    """

    prediction_label: Literal[0, 1] = Field(
        ...,
        description=(
            "Binary model output: 0 means no elevated-risk "
            "pattern identified; 1 means elevated-risk "
            "pattern identified."
        ),
    )

    disaster_type: str = Field(
        ...,
        description=(
            "Descriptive classification label. "
            "The current model does not identify "
            "specific disaster types."
        ),
    )

    model_confidence: Optional[float] = Field(
        default=None,
        ge=0,
        le=1,
        description=(
            "Optional model confidence value between 0 and 1. "
            "Null when a calibrated confidence value is unavailable."
        ),
    )

    risk_interpretation: str

    recommended_steps: List[str] = Field(
        default_factory=list
    )

    parameter_analysis: List[Dict[str, Any]] = Field(
        default_factory=list
    )

    rainfall_reference: List[Dict[str, Any]] = Field(
        default_factory=list
    )

    disclaimer: str = (
        "Educational assessment only. This application is "
        "not an official disaster warning or emergency "
        "forecasting system. Follow government and local "
        "authority advisories."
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
    """
    Single point used by the dashboard performance trend chart.
    """

    date: str
    score: int

    type: Literal[
        "quiz",
        "simulation",
    ]


class SimulationCapabilities(BaseModel):
    """
    Average simulation capability scores.
    """

    decision_accuracy: int
    response_time_score: int
    safety_awareness: int
    resource_management: int


class CapabilityScores(BaseModel):
    """
    Overall capability scores displayed on the dashboard.
    """

    knowledge: int
    decision_making: int
    emergency_response: int
    disaster_awareness: int


class ActivityHistoryPoint(BaseModel):
    """
    Daily learning activity used by the dashboard activity heatmap.
    """

    date: str
    count: int


class RecentActivityItem(BaseModel):
    """
    Recent quiz or simulation activity.
    """

    type: Literal[
        "quiz",
        "simulation",
    ]

    title: str
    score: int
    completed_at: datetime


class DashboardOut(BaseModel):
    # User
    name: str

    # Readiness
    readiness: ReadinessBreakdown

    # Course progress
    course_progress: List[CourseProgressOut] = Field(
        default_factory=list
    )

    # Recent attempts
    recent_simulations: list = Field(
        default_factory=list
    )

    recent_quizzes: list = Field(
        default_factory=list
    )

    # Analytics
    performance_trend: List[PerformanceTrendPoint] = Field(
        default_factory=list
    )

    simulation_capabilities: SimulationCapabilities

    capability_scores: CapabilityScores

    # Learning activity
    activity_history: List[ActivityHistoryPoint] = Field(
        default_factory=list
    )

    recent_activity: List[RecentActivityItem] = Field(
        default_factory=list
    )

    # Achievements
    achievements_unlocked: int
    achievements_total: int

    # Learning streak
    learning_streak_days: int

    # Recommendation
    recommended_training: Optional[str] = None
    recommendation_reason: Optional[str] = None
