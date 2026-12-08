# backend/seed_config.py

import os
import sys

# Add current directory to path so we can import local modules
sys.path.append(os.getcwd())

from database import SessionLocal, engine
from models import Base, PlatformConfig


def seed_payment_config():
    # Ensure tables exist (creates them if they don't)
    Base.metadata.create_all(bind=engine)
    
    db = SessionLocal()
    try:
        # Check if config already exists
        existing_config = db.query(PlatformConfig).first()
        
        if existing_config:
            print("ℹ️ Payment configuration already exists.")
            print(f"   Mode: {'LIVE' if existing_config.is_production_mode else 'SIMULATION'}")
            return

        # Create Simulation Mode Config
        sim_config = PlatformConfig(
            is_production_mode=False,  # False = Simulation
            daraja_consumer_key=None,
            daraja_consumer_secret=None,
            daraja_passkey=None,
            daraja_short_code=None,
            daraja_env_url="https://sandbox.safaricom.co.ke"
        )
        
        db.add(sim_config)
        db.commit()
        print("✅ SUCCESS: Created SIMULATION MODE payment config.")
        print("   Users can now book sessions without real M-Pesa money.")
        
    except Exception as e:
        print(f"❌ ERROR seeding config: {e}")
        db.rollback()
    finally:
        db.close()

if __name__ == "__main__":
    seed_payment_config()