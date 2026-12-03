"""Public descriptions for catalogue pages, separate from collection rules."""

HOME_DESCRIPTION = (
    'Research on glioma, neurodegeneration, neuroimaging and epilepsy from PubMed and arXiv. '
    'Records include AI-generated summaries, available study details and links to the original sources.'
)

TOPIC_DESCRIPTIONS = {
    'glioma': (
        'Glioma biology, diagnosis, treatment, care and outcomes, including research on '
        'glioblastoma, astrocytoma and oligodendroglioma.'
    ),
    'neurodegenerative': (
        'Research on neurodegenerative diseases and dementia, including Alzheimer’s, Parkinson’s, '
        'ALS and Huntington’s disease. Mechanisms, diagnosis, treatment, rehabilitation and care.'
    ),
    'neuroimaging': (
        'Imaging of the brain and nervous system, including MRI, fMRI, PET and diffusion imaging. '
        'Studies of imaging methods, image analysis and clinical applications.'
    ),
    'epilepsy': (
        'Research on epilepsy and seizures, including mechanisms, diagnosis, treatment '
        'and the safety of epilepsy therapies.'
    ),
}


def feed_description(topic=None):
    if topic is None:
        return HOME_DESCRIPTION
    return TOPIC_DESCRIPTIONS.get(topic.name, (
        f'Research on {topic.display_name} from PubMed and arXiv, '
        'with AI-generated summaries, available study details and links to the original sources.'
    ))
