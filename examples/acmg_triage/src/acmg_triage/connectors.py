"""Public API requests with caller-owned HTTPX transports. Evaluation never calls these."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

GNOMAD_QUERY = """
query Variant($id: String!) {
  variant(variantId: $id, dataset: gnomad_r4) {
    variant_id
    exome { populations { id ac an } }
    genome { populations { id ac an } }
  }
}"""


class Requests:
    """The same request definitions serve synchronous, asynchronous and fixture clients."""

    @staticmethod
    def vep(hgvs: str) -> httpx.Request:
        return httpx.Request(
            "GET",
            "https://rest.ensembl.org/vep/human/hgvs/" + quote(hgvs, safe=""),
            headers={"Accept": "application/json"},
        )

    @staticmethod
    def clinvar(variation_id: int) -> httpx.Request:
        if variation_id < 1:
            raise ValueError("ClinVar Variation ID must be positive")
        return httpx.Request(
            "GET",
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
            params={"db": "clinvar", "retmode": "json", "id": variation_id},
        )

    @staticmethod
    def gnomad(variant_id: str) -> httpx.Request:
        """gnomAD v4 GRCh38 ID, e.g. 13-20189547-C-T."""
        return httpx.Request(
            "POST",
            "https://gnomad.broadinstitute.org/api",
            json={"query": GNOMAD_QUERY, "variables": {"id": variant_id}},
        )

    @staticmethod
    def europe_pmc(query: str) -> httpx.Request:
        return httpx.Request(
            "GET",
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": query, "format": "json", "resultType": "core"},
        )


def parse(response: httpx.Response) -> dict[str, Any] | list[Any]:
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict) and (payload.get("errors") or payload.get("error")):
        raise ValueError(f"Remote application error: {payload}")
    if not isinstance(payload, dict | list):
        raise ValueError("Expected a JSON object or array")
    return payload


class PublicData:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def fetch(self, request: httpx.Request) -> dict[str, Any] | list[Any]:
        return parse(self.client.send(request))


class AsyncPublicData:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client

    async def fetch(self, request: httpx.Request) -> dict[str, Any] | list[Any]:
        return parse(await self.client.send(request))


def fixture_transport(fixtures: Mapping[tuple[str, str, bytes], Any]) -> httpx.MockTransport:
    """Replay exact method, URL (including parameters) and body. Misses always fail closed."""

    def replay(request: httpx.Request) -> httpx.Response:
        key = (request.method, str(request.url), request.content)
        if key not in fixtures:
            raise LookupError(f"No offline fixture for {request.method} {request.url}")
        return httpx.Response(200, json=fixtures[key])

    return httpx.MockTransport(replay)
