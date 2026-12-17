from __future__ import annotations

import httpx
import pytest

from docs_agent import webhook
from docs_agent.esign_mock.app import create_app, document_hash
from docs_agent.esign_mock.client import ESignClient, SigningFailed
from docs_agent.simulate import SimClock, in_process_client


@pytest.fixture
def mock():
    got = []
    app = create_app(lambda body, headers: got.append((body, headers)) or 200, SimClock().time)
    return app, in_process_client(app, "http://esign.test"), got


def test_an_envelope_is_created_and_completing_it_sends_one_signed_delivery(mock, tmp_path):
    app, http, got = mock
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.7 fake")
    client = ESignClient(http)
    envelope = client.send_for_signature("TEST-ID-0001", pdf, "ada.wrenley@example.com")
    assert http.get(f"/envelopes/{envelope}").json()["status"] == "sent"
    assert client.complete(envelope)["webhook_status"] == 200
    ((body, headers),) = got
    now = SimClock().time()
    assert webhook.verify(webhook.load_secret(), headers, body, now) is None
    assert app.state.mock.envelopes[envelope].document_sha256 == document_hash(pdf.read_bytes())


def test_an_envelope_completes_once(mock, tmp_path):
    _app, http, _got = mock
    (tmp_path / "a.pdf").write_bytes(b"x")
    client = ESignClient(http)
    envelope = client.send_for_signature("TEST-ID-0001", tmp_path / "a.pdf", "a@example.org")
    client.complete(envelope, "declined")
    with pytest.raises(SigningFailed, match="409"):
        client.complete(envelope)


def test_the_mock_refuses_a_signer_off_the_example_domains(mock, tmp_path):
    _app, http, _got = mock
    (tmp_path / "a.pdf").write_bytes(b"x")
    with pytest.raises(SigningFailed, match="422"):
        ESignClient(http).send_for_signature("TEST-ID-0001", tmp_path / "a.pdf", "a@corp.test")


def test_an_unreachable_signing_service_is_one_clear_error(tmp_path):
    def down(request):
        raise httpx.ConnectError("refused")

    http = httpx.Client(transport=httpx.MockTransport(down), base_url="http://esign.test")
    (tmp_path / "a.pdf").write_bytes(b"x")
    with pytest.raises(SigningFailed, match="unreachable: ConnectError"):
        ESignClient(http).send_for_signature("TEST-ID-0001", tmp_path / "a.pdf", "a@example.com")
