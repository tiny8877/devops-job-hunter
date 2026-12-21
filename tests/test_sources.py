from scraper.career_pages import CareerPagesSource
from scraper.linkedin import LinkedInPostsSource
from scraper.public_sources import HackerNewsWhoIsHiring, Remotive
from scraper.base import SourceError


def test_remotive_parsing_filters_irrelevant(fake_client, payloads, settings):
    c = fake_client({"remotive.com": payloads["remotive"]})
    out = Remotive({"search_terms": ["devops"]}, c, {}, {}, settings).fetch()
    assert [p.title for p in out] == ["Senior DevOps Engineer"]
    assert "hiring@fluxworks.test" in out[0].text  # mailto preserved in text
    assert out[0].posting_id == "remotive:101"


def test_hn_only_top_level_relevant_comments(fake_client, payloads, settings):
    c = fake_client({"author_whoishiring": payloads["hn_stories"], "story_46000000": payloads["hn_comments"]})
    st = {}
    src = HackerNewsWhoIsHiring({"lookback_days": 9999}, c, st, {}, settings)
    out = src.fetch()
    assert len(out) == 1
    p = out[0]
    assert p.company == "Gridline" and "Platform Engineer" in p.title and "REMOTE" in p.location
    assert p.url == "https://news.ycombinator.com/item?id=46000123"
    assert st["last_item_ts"]


def test_greenhouse_career_page(fake_client, payloads, settings):
    c = fake_client({"boards-api.greenhouse.io/v1/boards/acme": payloads["greenhouse"]})
    cfg = {"companies": [{"company": "Acme", "type": "greenhouse", "board": "acme"}]}
    out = CareerPagesSource(cfg, c, {}, {}, settings).fetch()
    assert len(out) == 1 and out[0].company == "Acme" and out[0].location == "Bengaluru, India"
    assert "Apply on our careers page" in out[0].text


def test_html_career_page_jsonld(fake_client, settings):
    html = """<html><head><script type="application/ld+json">{"@context":"https://schema.org","@type":"JobPosting",
      "title":"DevOps Engineer","datePosted":"2026-12-10","description":"<p>AKS and Terraform. Send your CV to careers@smallco.test</p>",
      "hiringOrganization":{"name":"SmallCo"},"jobLocation":{"address":{"addressLocality":"Jaipur","addressCountry":"IN"}}}
      </script></head><body></body></html>"""
    c = fake_client({"smallco.test/careers": html})
    out = CareerPagesSource({"companies": [{"company": "SmallCo", "type": "html", "url": "https://smallco.test/careers"}]},
                            c, {}, {}, settings).fetch()
    assert len(out) == 1 and out[0].company == "SmallCo" and "careers@smallco.test" in out[0].text
    assert out[0].location == "Jaipur, IN"


def test_linkedin_requires_search_key(fake_client, settings):
    src = LinkedInPostsSource({}, fake_client({}), {}, {"linkedin_queries": ["q"]}, settings, env={})
    try:
        src.fetch()
        raise AssertionError("expected SourceError")
    except SourceError as e:
        assert "API key" in str(e)


def test_linkedin_keeps_only_public_post_urls(fake_client, payloads, settings):
    c = fake_client({"api.search.brave.com": payloads["brave"]}, robots_allow=False)
    state = {}
    cfg = {"queries_per_run": 2}
    sc = {"linkedin_queries": ["q1", "q2", "q3"]}
    out = LinkedInPostsSource(cfg, c, state, sc, settings, env={"BRAVE_API_KEY": "k"}).fetch()
    assert len(out) == 1
    p = out[0]
    assert p.url == "https://www.linkedin.com/posts/jane-recruiter_hiring-azuredevops-activity-7405000000000000000-AbCd"
    assert p.evidence_type == "search_snippet" and "jobs@cloudnova.test" in p.text
    assert state["query_cursor"] == 2  # rotation persisted
    assert "robots.txt" in state["last_note"]
