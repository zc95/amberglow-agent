"""示例使用真实地点目录，独立于气象快照和聊天生成服务。"""

import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_examples_follow_city_and_period():
    client = TestClient(app)
    for city, period, expected in [
        ("440300", "evening", "深圳周边城市的晚霞怎么样？"),
        ("320506", "morning", "吴中区周边城市的朝霞怎么样？"),
        ("苏州", "evening", "苏州周边城市的晚霞怎么样？"),
    ]:
        response = client.get("/api/chat/examples", params={"city": city, "period": period})
        assert response.status_code == 200
        rows = response.json()
        assert len({row["question"] for row in rows}) == len(rows) == 21
        assert [row["label"] for row in rows[:3]] == ["气象", "周边", "参数"]
        assert rows[1]["question"] == expected


@pytest.mark.parametrize(
    "params", [{}, {"city": "999999", "period": "morning"}, {"city": "440300", "period": "noon"}]
)
def test_invalid_example_parameters(params):
    assert TestClient(app).get("/api/chat/examples", params=params).status_code == 422
