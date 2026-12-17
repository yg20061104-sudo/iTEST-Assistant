"""Launch only a local test page; no iTEST login or model requests."""
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from selenium import webdriver
from core.browser_session import SeleniumSession


if __name__ == "__main__":
    options = webdriver.EdgeOptions()
    options.add_argument("--headless=new")
    session = SeleniumSession("data:text/html,<title>iTEST Driver Check</title>",
                              driver_type="edge", option=options)
    try:
        assert session.driver.title == "iTEST Driver Check"
        started = time.monotonic()
        assert not session.click_optional("#missing-dialog", timeout=0.3)
        missing_elapsed = time.monotonic() - started
        assert missing_elapsed < 3, f"Optional prompt waited {missing_elapsed:.2f}s"
        html = """<title>Local optional prompt check</title><script>
        setTimeout(() => {const b=document.createElement('button'); b.id='local-prompt';
        b.textContent='Continue'; b.onclick=()=>document.body.dataset.closed='yes';
        document.body.appendChild(b);}, 150);</script><body></body>"""
        session.selenium_get("data:text/html;charset=utf-8," + quote(html))
        assert session.click_optional("#local-prompt", timeout=3)
        assert session.driver.execute_script("return document.body.dataset.closed") == "yes"
        # Reproduce the public SSO page's initially hidden form, plus a hidden duplicate.
        login_html = """<input name=username style='display:none'>
        <div id=form style='display:none'><input name=username value=OLD>
        <input name=password type=password><label class=help-block><input type=checkbox checked>Agree</label>
        <button id=login type=button onclick="document.body.dataset.login='clicked'">Log in</button></div>
        <script>setTimeout(()=>document.querySelector('#form').style.display='block',250)</script>"""
        session.selenium_get("data:text/html;charset=utf-8," + quote(login_html))
        session.fill_input("input[name='username']", "FAKE_USER", timeout=3)
        session.fill_input("input[name='password']", "FAKE_PASSWORD", timeout=3)
        session.ensure_checked(".help-block input[type='checkbox']", timeout=3)
        session.click_ready("#login", timeout=3)
        assert session.driver.execute_script("return document.body.dataset.login") == "clicked"
        assert session.driver.execute_script("return document.querySelector('#form input[name=username]').value") == "FAKE_USER"
        assert session.driver.execute_script("return document.querySelector('.help-block input').checked")
        caps = session.driver.capabilities
        print(json.dumps({"result": "EDGE_SMOKE_OK", "browser": caps.get("browserVersion"),
                          "driver": caps.get("msedge", {}).get("msedgedriverVersion"),
                          "missing_prompt_seconds": round(missing_elapsed, 2),
                          "delayed_prompt_clicked": True, "initially_hidden_login_form": "passed"}, ensure_ascii=False))
    finally:
        session.driver.quit()
