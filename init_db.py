"""Explicit database migration, optional initial topics and admin password reset."""
import argparse
import getpass
import os
from sqlalchemy import delete
from auth import hash_password
from database import database, Category, AdminUser, AdminSession
from source_queries import TOPIC_QUERIES
INITIAL = [
    ('glioma', 'Glioma Research', 'glioma,glioblastoma,GBM,brain tumor,astrocytoma', '#ef4444'),
    ('neurodegenerative', 'Neurodegenerative Diseases', 'neurodegenerative,Alzheimer,Parkinson,ALS,dementia,Huntington', '#8b5cf6'),
    ('neuroimaging', 'Brain Imaging / Neuroimaging', 'neuroimaging,brain imaging,fMRI,MRI brain,PET brain,diffusion tensor', '#3b82f6'),
    ('epilepsy', 'Epilepsy', 'epilepsy,seizure,anticonvulsant,epileptic,antiepileptic', '#10b981'),
]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', action='store_true', help='Create missing initial topics explicitly')
    parser.add_argument('--admin', action='store_true', help='Create/reset admin; revoke all existing sessions')
    args = parser.parse_args()
    database.migrate()
    with database.session() as db:
        if args.seed:
            for name, display, queries, color in INITIAL:
                if not db.query(Category).filter_by(name=name).first():
                    db.add(Category(name=name, display_name=display, search_queries=TOPIC_QUERIES[name], color=color))
        if args.admin:
            username = os.getenv('ADMIN_USERNAME', 'admin')
            password = os.getenv('ADMIN_PASSWORD') or getpass.getpass('New admin password (12+ characters): ')
            hashed = hash_password(password)
            user = db.query(AdminUser).filter_by(username=username).first()
            if user:
                user.password_hash = hashed
            else:
                db.add(AdminUser(username=username, password_hash=hashed))
            db.execute(delete(AdminSession))
        db.commit()
    print('Database ready. Existing article IDs and summaries preserved.')

if __name__ == '__main__':
    main()
