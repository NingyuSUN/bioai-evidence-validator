import asyncio

import httpx
import pytest

from acmg_triage.connectors import AsyncPublicData, PublicData, Requests, fixture_transport, parse


@pytest.mark.parametrize(
    ("request_fn", "domain", "path", "payload"),
    [
        (
            lambda: Requests.vep("NM_000257.4:c.1208G>A"),
            "rest.ensembl.org",
            "/vep/human/hgvs/",
            [{"allele_string": "C/T"}],
        ),
        (
            lambda: Requests.clinvar(123),
            "eutils.ncbi.nlm.nih.gov",
            "/entrez/eutils/esummary.fcgi",
            {"result": {"uids": ["123"]}},
        ),
        (
            lambda: Requests.gnomad("13-20189547-C-T"),
            "gnomad.broadinstitute.org",
            "/api",
            {"data": {"variant": None}},
        ),
        (
            lambda: Requests.europe_pmc("TITLE_ABS:hearing loss"),
            "www.ebi.ac.uk",
            "/europepmc/webservices/rest/search",
            {"resultList": {"result": []}},
        ),
    ],
)
def test_provider_requests_and_offline_replay(request_fn, domain, path, payload):
    request = request_fn()
    assert request.url.host == domain and request.url.path.startswith(path)
    transport = fixture_transport({(request.method, str(request.url), request.content): payload})
    with httpx.Client(transport=transport) as client:
        assert PublicData(client).fetch(request) == payload
        with pytest.raises(LookupError):
            PublicData(client).fetch(Requests.europe_pmc("unregistered request"))

    async def replay():
        async with httpx.AsyncClient(transport=transport) as client:
            return await AsyncPublicData(client).fetch(request_fn())

    assert asyncio.run(replay()) == payload


def test_provider_parameters_and_errors():
    import json

    assert dict(Requests.clinvar(123).url.params) == {
        "db": "clinvar",
        "retmode": "json",
        "id": "123",
    }
    assert Requests.europe_pmc("a & b").url.params["query"] == "a & b"
    assert b"%3E" in Requests.vep("NM_000001.1:c.1A>G").url.raw_path
    req = Requests.gnomad("13-20189547-C-T")
    body = json.loads(req.content)
    assert (
        req.method == "POST"
        and "gnomad_r4" in body["query"]
        and body["variables"] == {"id": "13-20189547-C-T"}
    )
    with pytest.raises(ValueError, match="positive"):
        Requests.clinvar(0)
    with pytest.raises(ValueError, match="application error"):
        parse(httpx.Response(200, request=req, json={"errors": [{"message": "unknown dataset"}]}))
    with pytest.raises(httpx.HTTPStatusError):
        parse(httpx.Response(429, request=req))
    with pytest.raises(ValueError, match="object or array"):
        parse(httpx.Response(200, request=req, json=42))
