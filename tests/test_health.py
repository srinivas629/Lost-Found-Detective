from app import create_app


def test_health_route():
    app = create_app({"TESTING": True})
    client = app.test_client()

    for path in ("/health", "/healthz"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.get_json() == {"status": "ok"}

