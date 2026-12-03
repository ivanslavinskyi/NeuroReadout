"""One bounded vocabulary for model definitions, validation and interface labels."""
from relevance import RELATION_RULES, EVIDENCE_CHECKS
TAXONOMY_VERSION = 10
# Stable IDs; revision 10 distinguishes simulated systems from predictive algorithms.
TAGS = {
    'study_design': {
        'randomized_trial': ('Randomized trial', 'Human intervention study with explicitly random allocation. Randomized laboratory animal experiments are experimental.'),
        'nonrandomized_trial': ('Non-randomized trial', 'Human interventional study with explicitly nonrandom allocation or an explicitly single-arm intervention. Within-subject, crossover, sham-controlled, single-session and pilot describe other design features, not allocation. If the source does not specify allocation and is not explicitly single-arm, use null for study_design and preserve the descriptive design in study_type. Do not infer allocation from silence.'),
        'observational': ('Observational study', 'Cohort, case-control, cross-sectional or other observational study of participants without investigator-assigned intervention. Includes analysis of existing human records, surveys or human-authored text to characterize people and their experiences; using an established text-analysis algorithm does not make the primary design computational.'),
        'systematic_review': ('Systematic review', 'A review explicitly identified as a systematic review, or describing systematic evidence search and study-selection methods, without quantitative meta-analysis. The phrase systematically examines/summarizes alone does not establish this design.'),
        'meta_analysis': ('Meta-analysis', 'Explicit quantitative pooling of results from multiple studies; takes precedence over systematic_review when both apply.'),
        'narrative_review': ('Narrative review', 'Explicit narrative/literature review. A practical guide, editorial or opinion is not automatically a review.'),
        'case_report': ('Case report / series', 'Descriptive report of one or several individual cases, without an analytic cohort design. Small sample size alone does not establish a case series: use observational for a systematically analyzed cohort.'),
        'experimental': ('Experimental study', 'Nonclinical laboratory/bench, animal, cell, tissue, specimen or assay experiment. Includes randomized animal experiments and procedures demonstrated with actual biological experimental observations. Algorithm development/benchmarking remains computational, even when evaluated experimentally on a hardware testbed.'),
        'computational': ('Computational study', 'Primary contribution is simulation, algorithm development or computational model evaluation. Applying an established model to characterize human experiences or associations remains observational; a new algorithm benchmark on human datasets is computational. Takes precedence over experimental for algorithm benchmarks on datasets, physical computers or edge-device testbeds; the word experimentally does not turn a computational benchmark into a biological experiment.'),
        'protocol': ('Study protocol', 'Prospective plan for a future study, with no results from that planned study. Takes precedence over the planned design. A laboratory procedure called a protocol is not automatically this design: use the demonstrated empirical design when actual observations are reported, or null for procedural guidance without a study.'),
    },
    'study_systems': {
        'human': ('Humans', 'Living human participants/patients or explicitly identified empirical data collected from humans are studied. Includes secondary clinical/imaging datasets and human-authored community posts, even without new recruitment. Keep interviews, posts, scans and people distinct in sample_size. A model described as human, human-like, cortex-like or compared with human organization does not alone establish empirical human observations; require source evidence of measured human data. Do not require a participant count when empirical data are explicit. Human-derived cultures or isolated specimens alone do not qualify.'),
        'animal': ('Animals', 'Living nonhuman animals are studied in vivo. A species mentioned only as the origin of isolated tissue does not qualify.'),
        'in_vitro': ('Cells / cultures in vitro', 'Cell cultures, cell lines, organoids or reconstructed biological systems studied outside an organism.'),
        'ex_vivo': ('Isolated tissues / organs ex vivo', 'Excised tissue or organs studied outside the body, retaining native tissue structure. Report the species in population.'),
        'in_silico': ('Computer models', 'An explicitly simulated subject, process or dynamical system is investigated, such as simulated neural activity or a synthetic network with simulated lesions. A trained predictive/segmentation model is an analysis method, not by itself a simulated study system. Model development, synthetic data augmentation, cross-validation or testing on datasets do not alone qualify. Use human only when empirical human observations are supported; otherwise leave systems empty rather than substituting in_silico for unknown data provenance. Computational study_design does not imply in_silico study_systems.'),
    },
    'methods': {
        'fmri': ('fMRI', 'Functional magnetic resonance imaging, explicitly used or centrally reviewed. Includes brain BOLD MRI with hypercapnia/CO2 challenges to measure cerebrovascular reactivity; a cognitive task or the literal abbreviation fMRI is not required. Cardiac perfusion MRI does not qualify.'),
        'structural_mri': ('Structural MRI', 'Structural/anatomical MRI; generic MRI without an identifiable structural purpose is insufficient.'),
        'diffusion_mri': ('Diffusion MRI', 'Diffusion MRI, diffusion tensor imaging or diffusion-based tractography.'),
        'pet': ('PET', 'Positron emission tomography; unrelated uses of the word pet do not qualify.'),
        'eeg': ('EEG', 'Electroencephalography, including video-EEG and computational analysis, decoding or clinical reporting of existing EEG recordings. New electrode acquisition is not required; an EEG reporting algorithm uses EEG. Prefer this specific ID over redundant electrophysiology.'),
        'meg': ('MEG', 'Magnetoencephalography.'),
        'electrophysiology': ('Electrophysiology', 'Direct recording of electrical activity in cells, tissue or organisms, including ECG. Movement/flow imaging alone does not qualify.'),
        'sequencing': ('Sequencing', 'DNA/RNA or other molecular sequencing. Measuring gene expression alone does not establish sequencing.'),
        'histology': ('Histology', 'Microscopic tissue examination or histopathological scoring; imaging tissue motion alone is insufficient.'),
        'behavioral_testing': ('Behavioral testing', 'Tasks/assays measuring behavior, cognition, learning or motor behavior of living humans/animals. Cellular movement, ciliary beating, fluid flow and material behavior are NOT behavioral tests.'),
        'clinical_assessment': ('Clinical assessment', 'Clinical evaluation of human participants/patients, including examination or clinical diagnostic scales. A guide addressed to clinicians alone does not qualify.'),
        'machine_learning': ('Machine learning', 'Explicit machine-learning model training/evaluation. Ordinary regression or statistical association analysis alone does not qualify.'),
        'computational_modeling': ('Computational modeling', 'Explicit simulation or mathematical/computational modeling of a system; routine statistical adjustment alone does not qualify.'),
        'brain_stimulation': ('Brain stimulation', 'Direct electrical, magnetic or other stimulation of the brain, not drug administration or generic cellular stimulation.'),
    },
    'conditions': {
        'glioma': ('Glioma', 'Glioma, glioblastoma, astrocytoma or oligodendroglioma is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'alzheimer': ("Alzheimer's disease", 'Alzheimer disease is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'parkinson': ("Parkinson's disease", 'Parkinson disease is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'als': ('Amyotrophic lateral sclerosis', 'Amyotrophic lateral sclerosis is a central research subject; unrelated expansions of ALS do not qualify.'),
        'huntington': ("Huntington's disease", 'Huntington disease is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'dementia': ('Dementia', 'Dementia defines a studied syndrome or disease-specific care/caregiver population; do not add it automatically whenever Alzheimer disease is tagged.'),
        'epilepsy': ('Epilepsy', 'Epilepsy/seizures are substantively studied, including diagnosis, monitoring, treatment, treatment safety, complications or a separately analyzed risk/outcome. Includes seizure mechanisms and interventions in explicit animal status-epilepticus models; clinical recruitment is not required. An implemented diagnostic seizure-analysis component can qualify within an evaluated clinical system, without inventing separately reported performance. Incidental history, future capabilities or a disease label used only for recording access/unrelated controls do not qualify.'),
        'stroke': ('Stroke', 'Stroke diagnosis, differential diagnosis, mechanism, treatment or outcomes are central, rather than merely an initially excluded diagnosis.'),
        'multiple_sclerosis': ('Multiple sclerosis', 'Multiple sclerosis is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'traumatic_brain_injury': ('Traumatic brain injury', 'Traumatic brain injury is explicitly studied, monitored or treated, or defines a disease-specific care population. This includes a supported component of a broader study; a method-focused study can still substantively study that disease.'),
        'chronic_pain': ('Chronic pain', 'Source-supported chronic/persistent pain is substantively studied. Respect an explicit acute or subacute designation: do not relabel it chronic merely because pain persisted, or infer chronicity from a duration threshold. Incidental pain symptoms do not qualify.'),
    },
}
FACETS = {group: {id: tag[0] for id, tag in tags.items()} for group, tags in TAGS.items()}
DEFINITIONS = {group: {id: tag[1] for id, tag in tags.items()} for group, tags in TAGS.items()}
GROUP_RULES = {
    'study_design': 'Choose the primary design explicitly supported by the abstract, or null. Do not force unrepresented publication types into the nearest design.',
    'study_systems': 'Select only systems actually studied, explicitly planned in a protocol, or central to the reviewed evidence. Origin species alone is not an in-vivo system. When more than three systems apply, prioritize systems supporting the main findings and preserve other supported systems in population. Empty array if unknown/unrepresented.',
    'methods': 'Select up to three central methods actually used, explicitly planned in a protocol, or central to a review. Prefer a supported specific method (EEG/MEG) over redundant broad electrophysiology, unless distinct electrical techniques are also substantively used. Include the centrally evaluated intervention such as rTMS/brain_stimulation. Background mentions, recommendations and possible future applications do not qualify. A modality only discussed in a preference survey is not a method used by that survey. Do not approximate an unrepresented method with the nearest ID; use an empty array.',
    'conditions': 'Select up to two central conditions, including conditions whose diagnosis, monitoring, treatment or safety is directly studied or substantively reviewed. Assess this vocabulary independently of topic IDs: a clearly studied condition can have a tag even when there is no topic named after it. For a trial treating a named condition or a cohort monitoring that condition, INCLUDE its available tag even if findings are negative, inconclusive or absent. A negative finding never removes the condition studied. Check central conditions named in the title, research question and population against this vocabulary before leaving the array empty. Do not omit a supported central tag merely because the paper primarily studies a method. Never infer a disease from a method/medication or tag incidental history. Empty only if no represented condition is substantively supported.\n' + RELATION_RULES,
}
LIMITS = {'study_systems': 3, 'methods': 3, 'conditions': 2}
FILTER_FACETS = {'study_design': 'study_design', 'study_system': 'study_systems', 'method': 'methods', 'condition': 'conditions'}
FOLLOW_FIELDS = {'q', 'qv', 'keyword', 'category_id', 'source', *FILTER_FACETS}


def facet_description(group):
    guidance = EVIDENCE_CHECKS + '\n' if group == 'conditions' else ''
    return guidance + GROUP_RULES[group] + '\n' + '\n'.join(f'{id} ({label}): {definition}' for id, (label, definition) in TAGS[group].items())


def facet_defaults():
    return {'study_design': None, **{key: [] for key in LIMITS}}
