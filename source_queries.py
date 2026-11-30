"""Small, explicit topic defaults and source-specific compilation of plain phrases."""
import re

QUERY_VERSION = '3'
TOPIC_QUERIES = {
    'glioma': 'glioma,glioblastoma,astrocytoma,oligodendroglioma',
    'neurodegenerative': 'Alzheimer,Parkinson,amyotrophic lateral sclerosis,Huntington disease,dementia',
    'neuroimaging': 'neuroimaging,brain imaging,functional magnetic resonance imaging,brain MRI,brain PET,diffusion tensor imaging',
    'epilepsy': 'epilepsy,epileptic seizure,antiepileptic,antiseizure',
}

# Applied only to unchanged built-in defaults; custom shared queries remain intact.
SOURCE_DEFAULTS = {
    'epilepsy': {
        'PubMed': '("epilepsy"[Title/Abstract] OR "epileptic seizure"[Title/Abstract] OR "Epilepsy"[MeSH Major Topic])',
        'arXiv': '(ti:epilepsy OR abs:epilepsy OR ti:"epileptic seizure" OR abs:"epileptic seizure")',
    },
    'neuroimaging': {
        'PubMed': '("neuroimaging"[Title/Abstract] OR (("brain"[Title/Abstract] OR "cerebral"[Title/Abstract]) AND ("MRI"[Title/Abstract] OR "PET"[Title/Abstract] OR "magnetic resonance imaging"[Title/Abstract] OR "diffusion tensor imaging"[Title/Abstract])))',
        'arXiv': '(ti:neuroimaging OR abs:neuroimaging OR ((ti:brain OR abs:brain OR ti:cerebral OR abs:cerebral) AND (ti:MRI OR abs:MRI OR ti:fMRI OR abs:fMRI OR ti:PET OR abs:PET OR ti:"diffusion imaging" OR abs:"diffusion imaging")))',
    },
}

def collection_queries(category, source):
    explicit = getattr(category, 'pubmed_queries' if source == 'PubMed' else 'arxiv_queries', '') or ''
    if explicit.strip():
        return [line.strip() for line in explicit.splitlines() if line.strip()]
    if category.search_queries == TOPIC_QUERIES.get(category.name) and source in SOURCE_DEFAULTS.get(category.name, {}):
        return [SOURCE_DEFAULTS[category.name][source]]
    return [q.strip() for q in category.search_queries.split(',') if q.strip()]


def source_query(source, query):
    # Explicit advanced queries remain under administrator control.
    if re.fullmatch(r'[\w\s-]+', query) and not re.search(r'\b(AND|OR|NOT)\b', query):
        if source == 'PubMed':
            return f'"{query}"[Title/Abstract]'
        return f'(ti:"{query}" OR abs:"{query}")'
    if source == 'arXiv' and not re.search(r'\b[a-zA-Z_]+:', query):
        return f'all:({query})'
    return query
