"""Rebuild the static, code-authored social preview image. Requires Playwright and Chrome."""
from pathlib import Path
import base64
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
HTML = '''<!doctype html><html><head><style>
@font-face{font-family:Manrope;src:url(data:font/woff2;base64,__REGULAR__) format('woff2');font-weight:400}
@font-face{font-family:Manrope;src:url(data:font/woff2;base64,__BOLD__) format('woff2');font-weight:800}
*{box-sizing:border-box}body{margin:0;width:1200px;height:630px;background:#f7f5ef;color:#25362f;font-family:Manrope,sans-serif;padding:65px 80px;overflow:hidden}
.brand{font-size:34px;display:flex;align-items:center;gap:17px;font-weight:400;letter-spacing:-1.4px}.brand img{width:68px;height:68px;object-fit:contain}.brand strong{font-weight:800}.eyebrow{font-size:13px;letter-spacing:2.7px;color:#356451;margin-top:58px;font-weight:800}h1{font-size:65px;line-height:1.17;letter-spacing:-2.5px;margin:18px 0 25px;font-weight:800}.sub{font-size:23px;line-height:1.7;color:#5d6b61}.footer{border-top:1px solid #dce1d8;margin-top:38px;padding-top:19px;font-size:14px;letter-spacing:.5px;color:#356451}
</style></head><body><div class="brand"><img src="data:image/png;base64,__MARK__" alt=""><span>Neuro<strong>Readout</strong></span></div><div class="eyebrow">PUBMED + ARXIV</div><h1>Neuroscience papers</h1><div class="sub">AI-generated summaries, study details and links to original sources.<br>Search, topic filters, paper comparison and reading lists.</div><div class="footer">Glioma · Neurodegeneration · Neuroimaging · Epilepsy</div></body></html>'''
if __name__ == '__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1200,'height':630},device_scale_factor=1)
        html = HTML
        for token, path in [('__REGULAR__','fonts/manrope-latin-400-normal.woff2'),('__BOLD__','fonts/manrope-latin-800-normal.woff2'),('__MARK__','brain-mark.png')]:
            html = html.replace(token, base64.b64encode((ROOT/'static'/path).read_bytes()).decode())
        page.set_content(html)
        page.evaluate('document.fonts.ready')
        page.screenshot(path=str(ROOT/'static/social-card.png'))
        browser.close()
    print('Created static/social-card.png (1200 x 630)')
