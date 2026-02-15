import pytest

#Categories Endpoint Test
def test_tool_categories_endpoint(client):
    response = client.get("/tools/categories")

    assert response.status_code == 200

    data = response.json()
    assert "categories" in data
    assert "tags" in data
