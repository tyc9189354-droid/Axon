"""Offline browser tests of language preference and guarded signed update UI."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import os
import unittest

from playwright.sync_api import expect, sync_playwright


class PreferencesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dist = Path(__file__).resolve().parents[2] / "dist"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=dist))
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.playwright = sync_playwright().start()
        options = {"args": ["--no-proxy-server", "--disable-background-networking"]}
        if executable := os.environ.get("AXON_CHROMIUM_PATH"):
            options["executable_path"] = executable
        cls.browser = cls.playwright.chromium.launch(**options)
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def test_language_switch_and_reload(self):
        with self.browser.new_context(locale="zh-TW", viewport={"width": 1000, "height": 800}) as context:
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.origin+"/") else route.abort())
            page = context.new_page()
            page.goto(self.origin)
            expect(page.locator("html")).to_have_attribute("lang", "zh-TW")
            expect(page.get_by_role("button", name="傳送", exact=True)).to_be_visible()
            page.get_by_label("語言", exact=True).select_option("en")
            expect(page.get_by_role("button", name="Send", exact=True)).to_be_visible()
            page.reload()
            expect(page.get_by_label("Language", exact=True)).to_have_value("en")
            page.get_by_label("Language", exact=True).select_option("system")
            expect(page.get_by_role("button", name="傳送", exact=True)).to_be_visible()
            # A localized label does not translate or reset an in-progress draft.
            page.get_by_label("描述任務", exact=True).fill("keep this exact text")
            page.get_by_label("語言", exact=True).select_option("en")
            expect(page.get_by_label("Describe a task", exact=True)).to_have_value("keep this exact text")

    def test_signed_update_check_and_rejected_confirmation(self):
        with self.browser.new_context(locale="en-US") as context:
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.origin+"/") else route.abort())
            context.add_init_script("""
            globalThis.isTauri=true;
            globalThis.calls=[];
            window.__TAURI_INTERNALS__={invoke:async(command,args)=>{
                calls.push(command);
                if(command==='check_update')return {enabled:true,version:'0.9.0'};
                if(command==='backend_connection')throw Error('Offline mock');
                throw Error('Unexpected IPC');
            }};
            """)
            page=context.new_page()
            page.goto(self.origin)
            button=page.get_by_role("button",name="Updates",exact=True)
            expect(button).to_have_text("New release",timeout=10000)
            button.click()
            dialog=page.get_by_role("dialog",name="Updates",exact=True)
            expect(dialog).to_contain_text("Signed Axon 0.9.0 is available.")
            page.once("dialog", lambda confirmation:confirmation.dismiss())
            dialog.get_by_role("button",name="Install update",exact=True).click()
            self.assertNotIn("install_update",page.evaluate("calls"))
            dialog.get_by_label("Automatically check for updates").uncheck()
            page.reload()
            page.get_by_role("button",name="Updates",exact=True).click()
            expect(page.get_by_label("Automatically check for updates")).not_to_be_checked()
            self.assertNotIn("check_update",page.evaluate("calls"))
            page.get_by_role("button",name="Check for updates",exact=True).click()
            expect(page.get_by_role("dialog",name="Updates")).to_contain_text("Signed Axon 0.9.0 is available.")

    def test_unsigned_preview_only_opens_official_release(self):
        with self.browser.new_context(locale="en-US") as context:
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(self.origin+"/") else route.abort())
            context.add_init_script("""
            globalThis.isTauri=true;
            globalThis.calls=[];
            const base='http://127.0.0.1:54321';
            window.__TAURI_INTERNALS__={invoke:async(command,args)=>{
                calls.push(command);
                if(command==='check_update')return {enabled:false,version:null};
                if(command==='backend_connection')return {base_url:base,session_token:'local-test-token-at-least-sixteen'};
                throw Error('Unexpected IPC');
            }};
            const nativeFetch=window.fetch.bind(window);
            window.fetch=async(url,options)=>{
               if(typeof url!=='string'||!url.startsWith(base+'/'))return nativeFetch(url,options);
               const path=url.slice(base.length);calls.push(path);
               if(path==='/api/skills')return Response.json([]);
               if(path.startsWith('/api/threads/'))return new Response(null,{status:404});
               if(path==='/api/ssh/status')return Response.json({platform:'macos',initialized:true,completed:true,client_available:true,remote_public_key:null,github_public_key:null,remote_profile:null,server_status:'unknown'});
               if(path==='/api/releases/status')return Response.json({state:'available',tag:'v0.1.0-preview.g'+'a'.repeat(40)});
               if(path==='/api/releases/open'&&options.method==='POST'&&options.body===undefined)return Response.json({ok:true});
               return new Response(null,{status:404});
            };
            window.WebSocket=class {
              readyState=0;
              constructor(){setTimeout(()=>{this.readyState=1;this.onopen?.()},0)}
              send(){}
              close(){this.readyState=3;this.onclose?.()}
            };
            """)
            page=context.new_page()
            page.goto(self.origin)
            expect(page.get_by_role("button",name="Connected",exact=True)).to_be_visible()
            button=page.get_by_role("button",name="Updates",exact=True)
            expect(button).to_have_text("New release",timeout=10000)
            button.click()
            dialog=page.get_by_role("dialog",name="Updates",exact=True)
            expect(dialog).to_contain_text("This preview does not support verified automatic installation.")
            expect(dialog.get_by_role("button",name="Install update",exact=True)).to_have_count(0)
            dialog.get_by_role("button",name="Open official GitHub release",exact=True).click()
            page.wait_for_function("calls.includes('/api/releases/open')")
            self.assertNotIn("install_update",page.evaluate("calls"))
