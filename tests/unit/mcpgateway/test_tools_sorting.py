import pytest


def extract_tools(data):
    return data["tools"] if isinstance(data, dict) and "tools" in data else data


# General Order
def test_sort_by_name(client):
    response = client.get("/tools?sort_by=name&sort_order=asc")

    assert response.status_code == 200

    tools = extract_tools(response.json())
    names = [t["name"] for t in tools]

    assert names == sorted(names)


# Descending Order
def test_sort_descending(client):
    response = client.get("/tools?sort_by=created_at&sort_order=desc")

    assert response.status_code == 200

    tools = extract_tools(response.json())
    dates = [t["created_at"] for t in tools]

    assert dates == sorted(dates, reverse=True)


# Schema Flag
def test_include_schema(client):
    response = client.get("/tools?include_schema=true")

    assert response.status_code == 200

    tools = extract_tools(response.json())

    if tools:  # prevents failure if DB empty
        tool = tools[0]
        assert "input_schema" in tool
        assert "output_schema" in tool
