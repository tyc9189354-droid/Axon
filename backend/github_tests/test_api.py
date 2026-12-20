from fastapi.testclient import TestClient
from app.main import create_app
from app.models.router import ModelRouter, MockLLM

TOKEN="github-api-test-token"
AUTH={"Authorization":"Bearer "+TOKEN}
URL="/api/github/action"


def app_for(tmp_path,desktop):
    kwargs={"ssh_setup_root":tmp_path/"ssh"} if desktop else {}
    return create_app(router=ModelRouter(local=MockLLM(["not called"])),
                      workspace_root=tmp_path/"workspace",session_token=TOKEN,**kwargs)


def test_api_is_desktop_only(tmp_path):
    with TestClient(app_for(tmp_path,False)) as client:
        assert client.post(URL,headers=AUTH,json={"action":"status"}).status_code==404


def test_requires_auth_origin_and_exact_fields(tmp_path):
    with TestClient(app_for(tmp_path,True)) as client:
        assert client.post(URL,json={"action":"status"}).status_code==401
        assert client.post(URL,headers={**AUTH,"Origin":"https://evil.test"},json={"action":"status"}).status_code==403
        assert client.post(URL,headers=AUTH,json={"action":"status","token":"bad"}).status_code==400
        assert client.post(URL,headers=AUTH,json={"action":"apply","approval":"bogus"}).status_code==409
        result=client.post(URL,headers=AUTH,json={"action":"status"})
        assert result.json()=={"connected":False,"login":None}
        assert result.headers["cache-control"]=="no-store"
