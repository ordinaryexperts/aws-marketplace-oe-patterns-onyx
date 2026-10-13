"""
Level 2b: end-to-end indexing. Creates a web connector for a single small page, waits for
the indexing run to finish, and confirms documents landed in the search index (which lives
in the Amazon OpenSearch Service domain). Slow: a few minutes on a fresh stack because the
embedding model servers warm up on first use.

Marked `slow`; runs with `make test-integration-all` or `pytest test_indexing.py`.
"""

import time

import pytest

# A small, stable public page. "single" indexes only this URL (no crawl).
TEST_URL = "https://docs.onyx.app/"
CONNECTOR_NAME = "oe-integration-web-single"


@pytest.mark.slow
class TestOnyxIndexing:

    def _indexing_status(self, admin_session, api_url):
        """Flatten the per-source groups ({source, indexing_statuses: [...]}) into one list."""
        r = admin_session.post(f"{api_url}/manage/admin/connector/indexing-status", json={}, timeout=60)
        assert r.status_code == 200, f"indexing-status returned {r.status_code}: {r.text[:300]}"
        body = r.json()
        groups = body if isinstance(body, list) else [body]
        flat = []
        for g in groups:
            flat.extend(g.get("indexing_statuses", []) if isinstance(g, dict) and "indexing_statuses" in g else [g])
        return flat

    def test_web_connector_indexes_into_opensearch(self, admin_session, api_url, config):
        existing = [s for s in self._indexing_status(admin_session, api_url) if s.get("name") == CONNECTOR_NAME]
        if not existing:
            payload = {
                "name": CONNECTOR_NAME,
                "source": "web",
                "input_type": "load_state",
                "connector_specific_config": {"base_url": TEST_URL, "web_connector_type": "single"},
                "refresh_freq": None,
                "prune_freq": None,
                "indexing_start": None,
                "access_type": "public",
                "groups": [],
            }
            r = admin_session.post(f"{api_url}/manage/admin/connector-with-mock-credential", json=payload, timeout=60)
            assert r.status_code == 200, f"create connector failed {r.status_code}: {r.text[:400]}"

        deadline = time.time() + 15 * 60
        last = None
        while time.time() < deadline:
            matches = [s for s in self._indexing_status(admin_session, api_url) if s.get("name") == CONNECTOR_NAME]
            assert matches, "connector disappeared from indexing-status"
            last = matches[0]
            docs = last.get("docs_indexed") or (last.get("latest_index_attempt") or {}).get("total_docs_indexed") or 0
            status = last.get("last_finished_status") or last.get("last_status") or last.get("cc_pair_status")
            if docs and docs > 0 and str(status).lower() in ("success", "completed_with_errors", "active"):
                break
            if str(last.get("last_status") or "").lower() == "failed":
                pytest.fail(f"indexing failed: {last}")
            time.sleep(15)
        else:
            pytest.fail(f"indexing did not complete in 15 minutes; last status: {last}")

        docs = last.get("docs_indexed") or (last.get("latest_index_attempt") or {}).get("total_docs_indexed")
        assert docs and docs > 0, f"no documents indexed: {last}"

    def test_search_finds_the_indexed_page(self, admin_session, api_url):
        """Search proves the chunks are retrievable from the OpenSearch domain (hybrid search)."""
        r = admin_session.post(f"{api_url}/search", json={"query": "Onyx documentation getting started"}, timeout=120)
        assert r.status_code == 200, f"/api/search returned {r.status_code}: {r.text[:300]}"
        results = r.json().get("results", [])
        assert results, "search returned no results"
        hay = " ".join(str(d.get(k, "")) for d in results for k in ("link", "document_id", "semantic_identifier"))
        assert "docs.onyx.app" in hay, f"indexed page not among results: {results[:2]}"
