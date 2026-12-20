"""Real production browser panel + authenticated sidecar + mocked GitHub."""
import httpx
from playwright.sync_api import expect
from app.github.sync import GitHubSync
from github_tests.test_sync import Remote, CONTENT, COMMIT
from ssh_e2e.test_ssh_onboarding import native_backend, native_page
from e2e.test_studio import studio


def test_pull_then_upload_via_desktop_panel(tmp_path, studio, monkeypatch):
    remote = Remote()
    original = GitHubSync.__init__
    async_poll = GitHubSync.poll
    def mocked_init(self, root, **kwargs):
        original(self, root, transport=httpx.MockTransport(remote.handler))
    async def mocked_poll(self):
        self.device[3]=0  # avoid waiting in test; real poll interval tested separately
        return await async_poll(self)
    monkeypatch.setattr(GitHubSync,"__init__",mocked_init)
    monkeypatch.setattr(GitHubSync,"poll",mocked_poll)
    with native_backend(tmp_path) as backend, native_page(studio,backend) as page:
        ssh=page.get_by_role("dialog",name="SSH setup",exact=True)
        expect(ssh).to_be_visible()
        ssh.get_by_role("button",name="Finish setup",exact=True).click()
        expect(ssh).to_have_count(0)
        page.get_by_role("button",name="GitHub",exact=True).click()
        panel=page.get_by_role("dialog",name="GitHub repository sync",exact=True)
        panel.get_by_role("textbox",name="GitHub App public Client ID").fill("Iv1.testclient")
        panel.get_by_role("button",name="Connect GitHub").click()
        expect(panel.get_by_text("ABCD-1234",exact=True)).to_be_visible()
        panel.get_by_role("button",name="Check authorization").click()
        expect(panel.get_by_text("Connected as owner")).to_be_visible()
        panel.get_by_role("textbox",name="Repository owner",exact=True).fill("owner")
        panel.get_by_role("textbox",name="Repository",exact=True).fill("repo")
        panel.get_by_role("button",name="List repository files").click()
        expect(panel.get_by_text("hello.txt",exact=False)).to_be_visible()
        panel.get_by_role("textbox",name="File paths (one per line, up to 20)").fill("hello.txt")
        panel.get_by_role("button",name="Preview Pull").click()
        expect(panel.get_by_role("heading",name="Confirm download")).to_be_visible()
        target=backend.workspace/"projects/github/owner/repo/hello.txt"
        assert not target.exists()
        panel.get_by_role("button",name="Confirm Pull").click()
        expect(panel.get_by_text("Files downloaded to projects/github/owner/repo")).to_be_visible()
        assert target.read_bytes()==CONTENT
        target.write_text("changed by test")
        panel.get_by_role("textbox",name="Commit message (for upload)").fill("Update file")
        panel.get_by_role("button",name="Preview Upload").click()
        expect(panel.get_by_role("heading",name="Confirm commit and upload")).to_be_visible()
        assert not any(m=="PATCH" for m,_,_ in remote.events)
        panel.get_by_role("button",name="Confirm Commit & Push").click()
        expect(panel.get_by_text("GitHub commit: "+COMMIT)).to_be_visible()
        assert len([event for event in remote.events if event[0]=="PATCH"])==1
        assert remote.token not in page.locator("body").inner_text()


def test_chat_github_pr_requires_actual_approval(tmp_path,studio,monkeypatch):
    from app.config import ModelRouter,MockLLM
    from github_tests.test_agent import proposal
    from e2e.test_studio import submit,status
    class PRRemote(Remote):
        def handler(self, request):
            p=request.url.path
            if "/git/matching-refs/" in p:
                b=p.rsplit("/",1)[-1]
                return httpx.Response(200,json=[{"ref":"refs/heads/"+b,"object":{"sha": "a"*40 if b=="feature" else "b"*40}}])
            if p.endswith("/pulls"):
                assert request.method=="POST"
                self.events.append(("POST",p,None))
                return httpx.Response(201,json={"number":7,"title":"Offline PR","state":"open"})
            return super().handler(request)
    remote=PRRemote()
    original=GitHubSync.__init__
    async_poll=GitHubSync.poll
    def init(self,root,**kwargs): original(self,root,transport=httpx.MockTransport(remote.handler))
    async def poll(self):
        self.device[3]=0
        return await async_poll(self)
    monkeypatch.setattr(GitHubSync,"__init__",init)
    monkeypatch.setattr(GitHubSync,"poll",poll)
    plan=proposal("pr_create",head="feature",base="main",title="Offline PR",body="Review changes")
    with native_backend(tmp_path,ModelRouter(local=MockLLM([plan,plan]))) as backend, native_page(studio,backend) as page:
        page.get_by_role("dialog",name="SSH setup",exact=True).get_by_role("button",name="Finish setup").click()
        page.get_by_role("button",name="GitHub",exact=True).click()
        panel=page.get_by_role("dialog",name="GitHub repository sync",exact=True)
        panel.get_by_role("textbox",name="GitHub App public Client ID").fill("Iv1.testclient")
        panel.get_by_role("button",name="Connect GitHub").click()
        expect(panel.get_by_text("ABCD-1234",exact=True)).to_be_visible()
        panel.get_by_role("button",name="Check authorization").click()
        expect(panel.get_by_text("Connected as owner")).to_be_visible()
        panel.get_by_role("button",name="Close",exact=True).click()
        submit(page,"/github Create a pull request in owner/repo from feature to main")
        status(page,"awaiting approval")
        expect(page.get_by_role("region",name="Pending action")).to_contain_text("pr_create")
        assert not any(p.endswith("/pulls") for _,p,_ in remote.events)
        page.get_by_role("button",name="Reject action").click()
        status(page,"rejected")
        submit(page,"Create the pull request in owner/repo")
        # Prior approval consumes the socket capability; explicit resubmit after rotation.
        expect(page.get_by_text("Run not sent.",exact=False)).to_be_visible()
        expect(page.get_by_role("button",name="Connected",exact=True)).to_be_visible()
        submit(page,"Create the pull request in owner/repo")
        status(page,"awaiting approval")
        page.get_by_role("button",name="Approve action").click()
        status(page,"completed")
        expect(page.locator(".message-list")).to_contain_text("Offline PR")
        assert len([p for m,p,_ in remote.events if m=="POST" and p.endswith("/pulls")])==1
        assert remote.token not in page.locator("body").inner_text()
