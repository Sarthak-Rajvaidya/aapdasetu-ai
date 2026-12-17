from app.db.database import SessionLocal
from app.models.models import PredictionHistory

db = SessionLocal()

try:
    records = (
        db.query(PredictionHistory)
        .order_by(PredictionHistory.id.desc())
        .limit(5)
        .all()
    )

    print("\nLATEST PREDICTION HISTORY")
    print("=" * 40)

    if not records:
        print("No prediction records found.")

    for record in records:
        print("\nRecord ID:", record.id)
        print("Rainfall:", record.rainfall)
        print("Temperature:", record.temperature)
        print("Humidity:", record.humidity)
        print("Prediction:", record.predicted_label)
        print("Disaster Type:", record.disaster_type)
        print("Confidence:", record.model_confidence)
        print("Created At:", record.created_at)

finally:
    db.close()