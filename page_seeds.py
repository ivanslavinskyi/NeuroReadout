"""Initial published CMS pages, preserving the approved site copy at schema 10.

Migration consumes this data once. It is not a live template or an instruction
to replace subsequent editorial changes.
"""
from pathlib import Path


AUTHOR_PORTRAIT_NAME = 'b038fcf1d51722ccb2ef0436263951ea.jpg'
AUTHOR_PORTRAIT = '/page-media/' + AUTHOR_PORTRAIT_NAME
SEED_MEDIA = {AUTHOR_PORTRAIT_NAME: Path(__file__).resolve().parent / 'page_assets' / AUTHOR_PORTRAIT_NAME}


def text(value, href=None):
    node = {'type': 'text', 'text': value}
    if href:
        node['marks'] = [{'type': 'link', 'attrs': {'href': href}}]
    return node


def paragraph(*values):
    return {'type': 'paragraph', 'content': [text(value) if isinstance(value, str) else value for value in values]}


def heading(value):
    return {'type': 'heading', 'attrs': {'level': 2}, 'content': [text(value)]}


def page(title, slug, description, nav_label, order, *blocks):
    return dict(title=title, slug=slug, description=description,
                document={'type': 'doc', 'content': list(blocks)},
                nav_label=nav_label, nav_order=order, show_in_footer=True)


AUTHOR_BLOCKS = [
    heading('Author'),
    {'type': 'image', 'attrs': {'src': AUTHOR_PORTRAIT, 'alt': 'Ivan Slavinskyi',
                              'width': 128, 'height': 128, 'align': 'left'}},
    {'type': 'heading', 'attrs': {'level': 3}, 'content': [text('Ivan Slavinskyi')]},
    paragraph('Full-stack developer. Creator and maintainer of NeuroReadout.'),
    paragraph(text('GitHub repository', 'https://github.com/ivanslavinskyi/NeuroReadout'), ' · ',
              text('LinkedIn', 'https://www.linkedin.com/in/ivan-slavinskyi-41975a213/')),
]


PAGE_SEEDS = [
    page('About', 'about',
         'NeuroReadout covers glioma, neurodegeneration, neuroimaging and epilepsy, using PubMed and arXiv records with AI-generated summaries.',
         'About', 10,
         paragraph('A searchable catalogue of neuroscience papers from PubMed and arXiv.'),
         paragraph('NeuroReadout covers glioma, neurodegeneration, neuroimaging and epilepsy. Each paper has source references, an AI-generated summary and study details drawn from the available source text.'),
         paragraph('You can filter and compare papers, export citations, and save reading lists, searches and notes in your browser.'),
         paragraph(text('Sources and summaries', '/methodology/')),
         *AUTHOR_BLOCKS),
    page('Sources and summaries', 'methodology',
         'Where publication records come from, how summaries are generated, and the limits of coverage and source text.',
         'Sources and summaries', 20,
         heading('Sources'),
         paragraph('Publication metadata and abstracts come from PubMed and arXiv. When a standard abstract is unavailable, a labelled alternative abstract or plain-language summary may be used. Authors, dates and identifiers come from the source record. Citations use the original scientific title.'),
         paragraph('arXiv entries are labelled as preprints. PubMed inclusion does not establish peer review or study quality.'),
         heading('Summaries and study details'),
         paragraph('AI generates a title, summary and study details from the available source text. Summaries are not routinely reviewed by a person. Missing details are left unspecified; a blank limitations field does not mean the study has no limitations.'),
         heading('Coverage and updates'),
         paragraph('Coverage is limited to selected topics and source queries. It is not an exhaustive literature search. Source corrections and retractions may appear with a delay.'),
         heading('Reading and citing'),
         paragraph('Abstracts can omit methods or limitations, and generated summaries can contain errors. Check the original publication before citing a finding. Summaries are not medical advice.')),
    page('Contact', 'contact',
         'Contact NeuroReadout with questions or corrections. Include the article link and original source when reporting an error.',
         'Contact', 30,
         paragraph('For questions or corrections, email ', text('contact@neuroreadout.com', 'mailto:contact@neuroreadout.com'), '.'),
         paragraph('When reporting an error, include the NeuroReadout article link, the original source and the detail to correct.')),
    page('Privacy', 'privacy',
         'How NeuroReadout uses browser storage, administrator sessions and external services.',
         'Privacy', 40,
         heading('Browser storage'),
         paragraph('No account is needed to browse. Saved papers, searches, collections, notes, reading and view history, comparison selections and display preferences are stored in your browser. They do not sync between devices. A library backup transfers papers, searches, reading marks, notes and collections. Clearing browser data removes local records.'),
         heading('Sessions and logs'),
         paragraph('The application stores hashed session identifiers and short-lived login attempt records. Hosting infrastructure may log IP addresses and access times.'),
         heading('External services'),
         paragraph('Source titles and available abstracts or alternative source texts are sent to the OpenAI API to generate summaries, with response storage disabled. The application does not send public search queries or reading lists to the model. Linked source sites have their own privacy policies.'),
         paragraph('Data questions: ', text('contact@neuroreadout.com', 'mailto:contact@neuroreadout.com'), '.')),
    page('Terms of use', 'terms',
         'Terms for using NeuroReadout, including summary accuracy, source rights and service availability.',
         'Terms', 50,
         paragraph('NeuroReadout provides publication records and automatically generated summaries. Summaries may be incomplete or inaccurate and are not medical advice or a substitute for professional judgment.'),
         paragraph("Check findings, bibliographic details and citations against the original publication. Source articles remain subject to their authors' and publishers' rights and terms. NeuroReadout links to source records and does not republish full papers."),
         paragraph('Availability, completeness and timeliness are not guaranteed. Do not abuse the service or bypass access controls. ', text('Contact us', '/contact/'), ' about errors or rights concerns.')),
]
