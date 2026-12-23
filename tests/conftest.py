"""Shared test helpers: a fake internet so tests never touch the network."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import web3_job_scraper as w  # noqa: E402


class FakeResponse:
    def __init__(self, url, text="", data=None, status=200):
        self.url = url
        self.text = text if data is None else json.dumps(data)
        self._data = data
        self.status_code = status

    def json(self):
        return self._data if self._data is not None else json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeWeb:
    """Maps URLs to canned responses and records every URL requested."""

    def __init__(self):
        self.pages = {}
        self.requested = []
        self.posts = {}
        self.posted = []

    def add_json(self, url, data):
        self.pages[url] = FakeResponse(url, data=data)

    def add_html(self, url, text, final_url=None):
        self.pages[url] = FakeResponse(final_url or url, text=text)

    def ashby_ad(self, slug, job_id, text, published=None):
        """Real Ashby: the public board feed lists every ad with its text,
        the per-job API answers 401 (not served here)."""
        board_url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
        board = self.pages.get(board_url)
        jobs = board.json()["jobs"] if board else []
        jobs = [j for j in jobs if j["id"] != job_id]
        post = {"id": job_id, "title": "x", "descriptionPlain": text}
        if published:
            post["publishedAt"] = published
        jobs.append(post)
        self.add_json(board_url, {"jobs": jobs})

    def greenhouse_ad(self, slug, job_id, text):
        self.add_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}",
                      {"content": f"<p>{text}</p>"})

    def lever_ad(self, slug, job_id, text):
        self.add_json(f"https://api.lever.co/v0/postings/{slug}/{job_id}", {"description": text})

    def jsonld_page(self, url, description, company=None, date_posted=None, extra_html="", title="x"):
        ld = {"@context": "https://schema.org", "@type": "JobPosting",
              "title": title, "description": f"<p>{description}</p>"}
        if company:
            ld["hiringOrganization"] = {"@type": "Organization", "name": company}
        if date_posted:
            ld["datePosted"] = date_posted
        self.add_html(url, f"<html><head><script type='application/ld+json'>{json.dumps(ld)}"
                           f"</script></head><body>{extra_html}</body></html>")

    def getro_job_page(self, url, description, org_name, apply_url=""):
        data = {"props": {"pageProps": {"job": {
            "title": "x", "description": f"<p>{description}</p>", "url": apply_url,
            "organization": {"name": org_name}}}}}
        self.add_html(url, "<html><script id=\"__NEXT_DATA__\" type=\"application/json\">"
                           f"{json.dumps(data)}</script></html>")

    def add_post(self, url, answer):
        """A search that answers POSTs: answer(body) gives the JSON reply."""
        self.posts[url] = answer

    def getro_board(self, origin, cid, companies, jobs_by_org=None, ignore_filter=False):
        """A Getro job board: its page (with the board's id), its company
        search (12 a page, like the real one) and its job search."""
        data = {"props": {"pageProps": {"network": {"id": cid}}}}
        page = f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'
        self.add_html(f"{origin}/jobs", page)
        for org in (jobs_by_org or {}):
            self.add_html(f"{origin}/jobs?organization.id={org}", page)

        def companies_search(body):
            n = body["page"]
            return {"results": {"companies": companies[n * 12:(n + 1) * 12], "count": len(companies)}}

        def jobs_search(body):
            wanted = (body.get("filters") or {}).get("organization.id") or []
            jobs = [j for org, js in (jobs_by_org or {}).items() for j in js
                    if ignore_filter or org in wanted]
            n, per = body["page"], body["hitsPerPage"]
            return {"results": {"jobs": jobs[n * per:(n + 1) * per], "count": len(jobs)}}

        self.add_post(f"https://api.getro.com/api/v2/collections/{cid}/search/companies", companies_search)
        self.add_post(f"https://api.getro.com/api/v2/collections/{cid}/search/jobs", jobs_search)

    def get(self, url, timeout=15):
        self.requested.append(url)
        return self.pages.get(url)

    def raw_get(self, url, headers=None, timeout=None, **kw):
        """Stand-in for requests.get: unknown URLs answer 404."""
        self.requested.append(url)
        return self.pages.get(url) or FakeResponse(url, text="", status=404)

    def raw_post(self, url, json=None, headers=None, timeout=None, **kw):
        """Stand-in for requests.post: unknown URLs answer 404."""
        self.posted.append((url, json))
        answer = self.posts.get(url)
        return FakeResponse(url, data=answer(json or {})) if answer else FakeResponse(url, text="", status=404)


@pytest.fixture(autouse=True)
def built_in_blocklist(monkeypatch):
    """Each test starts with the built-in block list, not one a test set."""
    monkeypatch.setattr(w, "BLOCKLIST", None)
    # And with no Patch column read and nothing routed yet (the Patch split).
    monkeypatch.setattr(w, "PATCHES", None)
    monkeypatch.setattr(w, "SOLANA_BOARD_KEYS", set())
    monkeypatch.setattr(w, "JAY_TAKEN", set())
    monkeypatch.setattr(w, "JAY_NOT_JAYS", set())
    monkeypatch.setattr(w, "PATCH_SPLIT_FROM", "")
    monkeypatch.setattr(w, "JAY_RUST_FOR_HUGO", set())


@pytest.fixture
def web(monkeypatch):
    fake = FakeWeb()
    monkeypatch.setattr(w, "get", fake.get)
    monkeypatch.setattr(w.requests, "get", fake.raw_get)
    monkeypatch.setattr(w.requests, "post", fake.raw_post)
    monkeypatch.setattr(w, "url_is_alive", lambda url, timeout=8: True)
    monkeypatch.setattr(w, "JAY_HOST_DELAY", 0)
    monkeypatch.setattr(w, "REQUEST_DELAY", 0)
    w._JAY_DESC_CACHE.clear()
    w._ASHBY_BOARDS.clear()
    w.JAY_UNREADABLE_SAMPLES.clear()
    w._JAY_HOST_LAST_HIT.clear()
    w.JAY_FETCH_STATS.update({"fetches": 0, "read": 0, "failed": 0, "over_budget": 0,
                              "blocked_hosts": set(), "by_source": {}})
    return fake


def job(title, company, url, source, **extra):
    d = {"title": title, "company": company, "url": url, "source": source, "location": ""}
    d.update(extra)
    d["_jid"] = w.make_seen_id(title, company, w.normalise_url(url))
    return d
