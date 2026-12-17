from app.db.database import SessionLocal
from app.models.models import PredictionHistory

db = SessionLocal()

try:
    test_record = PredictionHistory(
        user_id=None,
        rainfall=120.0,
        temperature=29.5,
        humidity=75.0,
        predicted_label=0,
        disaster_type="Database Integration Test",
        model_confidence=None,
    )

    db.add(test_record)
    db.commit()
    db.refresh(test_record)

    test_id = test_record.id

    print("\nINSERT SUCCESSFUL")
    print("Record ID:", test_id)

    saved_record = (
        db.query(PredictionHistory)
        .filter(PredictionHistory.id == test_id)
        .first()
    )

    assert saved_record is not None

    print("\nRETRIEVAL SUCCESSFUL")
    print("Rainfall:", saved_record.rainfall)
    print("Temperature:", saved_record.temperature)
    print("Humidity:", saved_record.humidity)
    print("Prediction:", saved_record.predicted_label)
    print("Confidence:", saved_record.model_confidence)

    assert saved_record.model_confidence is None

    db.delete(saved_record)
    db.commit()

    print("\nCLEANUP SUCCESSFUL")
    print("Temporary test record deleted.")

except Exception as error:
    db.rollback()
    print("\nDATABASE TEST FAILED")
    print(type(error).__name__, str(error))

finally:
    db.close()