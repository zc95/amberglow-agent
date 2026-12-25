import json

from fastapi.testclient import TestClient


def read_forecast(client: TestClient, url: str) -> dict:
    """通过测试客户端请求指定预报地址，校验事件流并读取最后的快照。"""
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    assert "snapshot" in events[-1]
    return events[-1]
