from sqlalchemy import inspect, text

from app.database import Base, engine
from app import models


SCHEMA_ADDITIONS = {
    "users": {
        "firebase_uid": "VARCHAR(128)",
        "auth_provider": "VARCHAR(30) DEFAULT 'local'",
    },
    "company_profiles": {
        "logo_path": "VARCHAR(500)",
        "contact_email": "VARCHAR(255)",
        "hr_name": "VARCHAR(150)",
        "hr_email": "VARCHAR(255)",
        "hr_phone": "VARCHAR(20)",
        "updated_at": "DATETIME",
    },
    "internships": {
        "eligibility": "TEXT",
        "work_mode": "VARCHAR(50)",
    },
}


def ensure_schema_columns(target_engine=engine):
    """Add new columns to existing tables when running against a pre-existing DB."""
    inspector = inspect(target_engine)
    existing_tables = set(inspector.get_table_names())

    with target_engine.begin() as connection:
        for table_name, columns in SCHEMA_ADDITIONS.items():
            if table_name not in existing_tables:
                continue

            existing_columns = {
                col["name"]
                for col in inspector.get_columns(table_name)
            }

            for column_name, column_type in columns.items():
                if column_name not in existing_columns:
                    connection.execute(
                        text(
                            f"ALTER TABLE {table_name} "
                            f"ADD COLUMN {column_name} {column_type}"
                        )
                    )


def create_tables():
    try:
        Base.metadata.create_all(bind=engine)
        ensure_schema_columns(engine)

        print("Database tables created successfully!")

        for table_name in Base.metadata.tables:
            print(f"Created/verified: {table_name}")

    except Exception as error:
        print("Database initialization failed!")
        print(f"Error: {error}")
        raise


if __name__ == "__main__":
    create_tables()
