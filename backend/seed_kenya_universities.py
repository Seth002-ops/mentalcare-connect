from cache_service import delete_cache
from database import Base, SessionLocal, engine
from models import University, User
from university_catalog import KENYAN_UNIVERSITIES

UNIVERSITIES_CACHE_KEY = "mecac:cache:universities"


def seed_exact_kenyan_universities() -> int:
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        linked_users = db.query(User.id).filter(User.university_id.isnot(None)).first()
        if linked_users:
            raise RuntimeError(
                "University reseeding was stopped because users reference university records. "
                "Preserve or migrate those affiliations before rerunning."
            )

        db.query(University).delete(synchronize_session=False)
        db.add_all(
            [
                University(
                    name=name.strip(),
                    domain=domain.strip().lower(),
                    is_active=True,
                )
                for name, domain in KENYAN_UNIVERSITIES
            ]
        )
        db.commit()
        delete_cache(UNIVERSITIES_CACHE_KEY)
        return len(KENYAN_UNIVERSITIES)


if __name__ == "__main__":
    count = seed_exact_kenyan_universities()
    print(f"Success! Seeded {count} active Kenyan universities.")
