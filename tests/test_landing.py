from app import create_app


def _client():
    app = create_app({"TESTING": True})
    return app.test_client()


def test_landing_page_renders_core_sections_and_ctas():
    client = _client()
    response = client.get("/")

    assert response.status_code == 200
    html = response.get_data(as_text=True)

    # Primary actions and placeholder routes
    assert "Report a lost item" in html
    assert "Report a found item" in html
    assert "/report/lost" in html
    assert "/report/found" in html

    # Core sections
    assert "How our AI agents work" in html
    assert "Tech stack" in html
    assert "Vision Agent" in html
    assert "Matcher Agent" in html
    assert "Verifier Agent" in html
    assert "Notifier Agent" in html

    # Accuracy & reference fixes
    assert "tryjuice.ai" not in html
    assert "AKHIL TECH" not in html
    assert "Hackerman" not in html
    assert 'role="tablist"' not in html
    assert 'role="tab"' not in html
    assert "Illustrative" in html


def test_report_lost_form_route():
    client = _client()
    response = client.get("/report/lost")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Report a lost item" in html
    assert "<form" in html


def test_report_found_form_route():
    client = _client()
    response = client.get("/report/found")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Report a found item" in html
    assert 'enctype="multipart/form-data"' in html

