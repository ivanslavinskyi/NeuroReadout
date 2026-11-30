"""Rebuild the static, code-authored social preview image. Requires Playwright and Chrome."""
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
HTML = '''<!doctype html><html><head><style>
*{box-sizing:border-box}body{margin:0;width:1200px;height:630px;background:#122239;color:#f5f8ff;font-family:Arial,sans-serif;padding:72px 80px;position:relative;overflow:hidden}
.brand{font-size:29px;display:flex;align-items:center;gap:15px;font-weight:700}.icon{width:50px;height:54px;border-radius:13px;background:#3979ed;display:grid;place-items:center;font-size:34px}.light{font-weight:400}.eyebrow{font-size:14px;letter-spacing:3px;color:#91b7f7;margin-top:70px;font-weight:700}h1{font-size:66px;line-height:1.16;letter-spacing:-2px;margin:20px 0 22px;max-width:850px}.sub{font-size:24px;color:#bdcce1}.line{height:7px;width:110px;background:#3979ed;position:absolute;bottom:55px}.circle{position:absolute;right:-150px;bottom:-310px;width:650px;height:650px;border:1px solid #314c72;border-radius:50%}.circle2{right:-200px;bottom:-260px}
</style></head><body><div class="brand"><span class="icon">N</span><span>Neuro<span class="light">Readout</span></span></div><div class="eyebrow">YOUR RESEARCH, IN FOCUS</div><h1>Neuroscience research,<br>made readable.</h1><div class="sub">Concise summaries. Original sources. Room to think.</div><div class="line"></div><div class="circle"></div><div class="circle circle2"></div></body></html>'''
if __name__ == '__main__':
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1200,'height':630},device_scale_factor=1)
        page.set_content(HTML)
        page.screenshot(path=str(ROOT/'static/social-card.png'))
        browser.close()
    print('Created static/social-card.png (1200 x 630)')
