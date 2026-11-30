"""Preview/apply revised built-in scopes without replacing editorial customizations."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import database, Category, UpdateJob
from topics import DEFINITIONS
from bulk import ACTIVE, JobConflict
from locking import pipeline_lock
from timeutils import utcnow

LEGACY = {
    'glioma': 'Research on glioma, glioblastoma, astrocytoma and oligodendroglioma: biology, diagnosis, treatment and outcomes. Include relevant models. Exclude other tumors without a substantive glioma focus.',
    'neurodegenerative': 'Research on neurodegenerative diseases, including Alzheimer, Parkinson, ALS and Huntington disease, their mechanisms, diagnosis and treatment. Dementia research qualifies when degeneration or its differential diagnosis is central. Exclude isolated delirium or incidental dementia history.',
    'neuroimaging': 'Brain or nervous-system imaging research and methods, including MRI, fMRI, PET and diffusion imaging. Imaging must be a substantive research method or subject, not an incidental clinical scan. Exclude imaging of unrelated organs and generic image processing without neural application.',
}


def update_scopes(db_store=database, apply=False):
    with pipeline_lock(db_store.path.with_suffix('.worker.lock')):
        with pipeline_lock(db_store.path.with_suffix('.pipeline.lock')):
            with db_store.session() as db:
                if apply:
                    db.connection().exec_driver_sql('BEGIN IMMEDIATE')
                    if db.query(UpdateJob).filter(UpdateJob.status.in_(ACTIVE)).first():
                        raise JobConflict('Finish or cancel the active job before changing topic defaults.')
                changes = [dict(id=c.id, name=c.name, before=c.scope_definition, after=DEFINITIONS[c.name])
                           for c in db.query(Category) if c.name in LEGACY and c.scope_definition == LEGACY[c.name]]
                if apply and changes:
                    folder = db_store.path.parent / 'scope-backups'
                    folder.mkdir(exist_ok=True)
                    destination = folder / (utcnow().strftime('%Y%m%dT%H%M%S%fZ') + '.json')
                    with destination.open('x', encoding='utf-8') as stream:
                        json.dump(changes, stream, ensure_ascii=False, indent=2)
                    for change in changes:
                        db.get(Category, change['id']).scope_definition = change['after']
                    db.commit()
                return changes


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    print(json.dumps(dict(applied=args.apply, changes=update_scopes(apply=args.apply)), indent=2))
