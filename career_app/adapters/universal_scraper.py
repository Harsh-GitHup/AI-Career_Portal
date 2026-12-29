import asyncio
import base64
import hashlib
import html
import logging
import os
import urllib.parse

import httpx
from bs4 import BeautifulSoup

NS = "Not Specified"

logger = logging.getLogger(__name__)

CANONICAL_OPPORTUNITY_TYPES = {
    "job": "Job",
    "jobs": "Job",
    "internship": "Internship",
    "internships": "Internship",
    "course": "Course",
    "courses": "Course",
    "scheme": "Scheme",
    "schemes": "Scheme",
    "hackathon": "Hackathon",
    "hackathons": "Hackathon",
    "scholarship": "Scholarship",
    "scholarships": "Scholarship",
    "workshop": "Workshop",
    "workshops": "Workshop",
}


def _canonical_opportunity_type(opp_type: str) -> str:
    """Return a canonical opportunity type label."""
    cleaned = opp_type.strip()
    return CANONICAL_OPPORTUNITY_TYPES.get(cleaned.lower(), cleaned.title())


def _truncate_title(title: str, limit: int = 100) -> str:
    """Truncate a title to limit characters without chopping mid-word when possible."""
    cleaned = title.strip()
    if len(cleaned) <= limit:
        return cleaned
    if limit <= 0:
        return ""
    truncated = cleaned[:limit].rstrip()
    if not cleaned[limit].isspace():
        last_space = truncated.rfind(" ")
        if last_space >= limit // 2:
            return truncated[:last_space].rstrip(" ,;:-")
    return truncated


def _is_relevant_scraped_result(job_url: str, title: str, target_site: str) -> bool:
    """Reject off-domain Bing bleed-through, non-ASCII SEO spam, and low-quality pages."""
    if not job_url or len(title.strip()) <= 5:
        return False
    parsed = urllib.parse.urlparse(job_url)
    host = parsed.netloc.lower()
    if not host or parsed.scheme not in {"http", "https"}:
        return False

    # Enforce strict target-domain matching (allow official .gov.in portals for MMSKY schemes)
    expected_root = target_site.split("/")[0].lower()
    if expected_root == "mmsky.mp.gov.in":
        domain_ok = host.endswith(".gov.in") or host == "mmsky.mp.gov.in"
    else:
        domain_ok = host == expected_root or host.endswith("." + expected_root)
    if not domain_ok:
        return False

    # Reject non-ASCII spam (e.g. Chinese/Russian/Arabic unrelated Bing bleed-through)
    non_ascii = sum(1 for ch in title if ord(ch) > 127)
    if non_ascii > max(3, int(len(title) * 0.25)):
        return False

    title_lower = title.lower()
    blocked_phrases = (
        " jobs in ",
        " jobs at ",
        " salaries ",
        " jobs:",
        "lyrics",
        "contact us",
        "about youtube",
        "combine pdf",
        "combinar arquivos",
    )
    return not any(phrase in title_lower for phrase in blocked_phrases)


class UniversalScraperAdapter:
    def __init__(self):
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        }

    def _compute_hash(self, url: str) -> str:
        cleaned = url.strip()
        parsed = urllib.parse.urlsplit(cleaned)
        normalized = urllib.parse.urlunsplit(
            (
                parsed.scheme.lower(),
                parsed.netloc.lower(),
                parsed.path.rstrip("/"),
                parsed.query,
                parsed.fragment,
            )
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    async def _get(
        self,
        url: str,
        client: httpx.AsyncClient | None = None,
        **kwargs,
    ) -> httpx.Response:
        if client is not None:
            return await client.get(url, **kwargs)
        async with httpx.AsyncClient() as local_client:
            return await local_client.get(url, **kwargs)

    async def scrape_internshala(
        self, query: str, client: httpx.AsyncClient | None = None
    ) -> list[dict]:
        """Live scrape from Internshala"""
        results = []
        try:
            query_formatted = urllib.parse.quote(query.replace(" ", "-"))
            url = f"https://internshala.com/internships/keywords-{query_formatted}/"
            response = await self._get(
                url,
                client=client,
                headers=self.headers,
                follow_redirects=True,
                timeout=10.0,
            )

            if response.status_code != 200:
                logger.warning(
                    "Internshala returned status %s for query %r",
                    response.status_code,
                    query,
                )
                return results

            soup = BeautifulSoup(response.text, "html.parser")
            cards = soup.find_all("div", class_="individual_internship")

            for card in cards[:3]:
                title_elem = card.find("h2", class_="job-internship-name") or card.find(
                    "h3", class_="heading_4_5"
                )
                company_elem = (
                    card.find("p", class_="company-name")
                    or card.find("p", class_="company_name")
                    or card.find("a", class_="link_display_like_text")
                )
                if title_elem and company_elem:
                    title = title_elem.text.strip()
                    company = company_elem.text.strip()
                    link_tag = title_elem.find("a")
                    href = link_tag.get("href") if link_tag else None
                    href_str = href.strip() if isinstance(href, str) else ""
                    if href_str.startswith(("http://", "https://")):
                        job_url = href_str
                    elif href_str.startswith("/"):
                        job_url = "https://internshala.com" + href_str
                    else:
                        job_url = url

                    results.append(
                        {
                            "dedupe_hash": self._compute_hash(job_url),
                            "title": title,
                            "provider": f"Internshala - {company}",
                            "opportunity_type": "Internship",
                            "is_free": True,
                            "stipend_or_cost": NS,
                            "mode": NS,
                            "location": NS,
                            "url": job_url,
                            "description": f"Internship at {company} as {title}.",
                            "eligibility": "Students & Graduates",
                            "skills": [query],
                        }
                    )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Internshala scraping error: {e}")
        return results

    async def scrape_google_dorks(
        self,
        query: str,
        site: str,
        provider: str,
        opp_type: str,
        client: httpx.AsyncClient | None = None,
    ) -> list[dict]:
        """Live scrape relying on Bing syntax for sites that block bots"""
        results = []
        try:
            url = f"https://www.bing.com/search?q=site:{site}+{urllib.parse.quote(query)}+{urllib.parse.quote(opp_type)}"
            response = await self._get(
                url,
                client=client,
                headers=self.headers,
                follow_redirects=True,
                timeout=10.0,
            )

            if response.status_code != 200:
                logger.warning(
                    "Bing returned status %s for site %s (query %r)",
                    response.status_code,
                    site,
                    query,
                )
                return results

            soup = BeautifulSoup(response.text, "html.parser")
            results_items = soup.find_all("li", class_="b_algo")

            for item in results_items[:3]:
                h2_elem = item.find("h2")
                if not h2_elem:
                    continue

                link_elem = h2_elem.find("a", href=True)
                caption_elem = item.find("div", class_="b_caption")

                if link_elem:
                    job_url = link_elem["href"]
                    # Decode Bing tracking URL
                    if "bing.com/ck" in job_url:
                        parsed = urllib.parse.urlparse(job_url)
                        params = urllib.parse.parse_qs(parsed.query)
                        if "u" in params:
                            u_val = params["u"][0]
                            if u_val.startswith("a1"):
                                b64_str = u_val[2:]
                                b64_str += "=" * ((4 - len(b64_str) % 4) % 4)
                                try:
                                    job_url = base64.b64decode(
                                        b64_str.replace("-", "+").replace("_", "/")
                                    ).decode("utf-8")
                                except Exception as e:  # noqa: BLE001
                                    logger.warning(f"Error decoding base64 URL: {e}")

                    title = html.unescape(link_elem.text.strip())
                    desc = (
                        html.unescape(caption_elem.text.strip()) if caption_elem else ""
                    )

                    if not _is_relevant_scraped_result(job_url, title, site):
                        continue

                    results.append(
                        {
                            "dedupe_hash": self._compute_hash(job_url),
                            "title": _truncate_title(title),
                            "provider": provider,
                            "opportunity_type": _canonical_opportunity_type(opp_type),
                            "is_free": True,
                            "stipend_or_cost": NS,
                            "mode": NS,
                            "location": NS,
                            "url": job_url,
                            "description": desc,
                            "eligibility": "Varies",
                            "skills": [query],
                        }
                    )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Bing scraping error for {site}: {e}")
        return results

    async def fetch_adzuna_jobs(
        self, query: str, client: httpx.AsyncClient | None = None
    ) -> list[dict]:
        """Fetch live jobs using the Adzuna API."""
        results = []
        app_id = os.getenv("ADZUNA_APP_ID")
        app_key = os.getenv("ADZUNA_APP_KEY")
        if not app_id or not app_key:
            return results

        try:
            url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
            params = {
                "app_id": app_id,
                "app_key": app_key,
                "results_per_page": 5,
                "what": query,
            }
            response = await self._get(url, client=client, params=params, timeout=10.0)

            if response.status_code != 200:
                logger.warning(
                    "Adzuna API returned status %s for query %r",
                    response.status_code,
                    query,
                )
                return results

            data = response.json()
            for job in data.get("results", []):
                job_url = (job.get("redirect_url") or "").strip()
                title = (job.get("title") or "").strip()
                if not job_url or not title:
                    continue
                raw_desc = (job.get("description") or "").strip()
                description = (
                    f"{raw_desc[:200]}..." if len(raw_desc) > 200 else raw_desc
                )
                results.append(
                    {
                        "dedupe_hash": self._compute_hash(job_url),
                        "title": title,
                        "provider": f"Adzuna - {job.get('company', {}).get('display_name', 'Unknown')}",
                        "opportunity_type": "Job",
                        "is_free": True,
                        "stipend_or_cost": "Salary",
                        "mode": "Hybrid",
                        "location": job.get("location", {}).get(
                            "display_name", "India"
                        ),
                        "url": job_url,
                        "description": description,
                        "eligibility": "Varies",
                        "skills": [query],
                    }
                )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Adzuna API error: {e}")
        return results

    async def fetch_youtube_tutorials(
        self, query: str, client: httpx.AsyncClient | None = None
    ) -> list[dict]:
        """Fetch free tutorials using the YouTube Data API v3."""
        results = []
        api_key = os.getenv("YOUTUBE_API_KEY")
        if not api_key:
            return results

        try:
            url = "https://www.googleapis.com/youtube/v3/search"
            params = {
                "part": "snippet",
                "q": f"{query} tutorial course",
                "type": "video",
                "maxResults": 5,
                "key": api_key,
            }
            response = await self._get(url, client=client, params=params, timeout=10.0)

            if response.status_code != 200:
                logger.warning(
                    "YouTube API returned status %s for query %r",
                    response.status_code,
                    query,
                )
                return results

            data = response.json()
            for item in data.get("items", []):
                video_id = item.get("id", {}).get("videoId")
                if not video_id:
                    continue
                snippet = item.get("snippet", {})
                video_url = f"https://www.youtube.com/watch?v={video_id}"
                raw_desc = html.unescape(snippet.get("description", "") or "")
                description = (
                    f"{raw_desc[:200]}..." if len(raw_desc) > 200 else raw_desc
                )
                results.append(
                    {
                        "dedupe_hash": self._compute_hash(video_url),
                        "title": html.unescape(snippet.get("title", "")),
                        "provider": f"YouTube - {html.unescape(snippet.get('channelTitle', ''))}",
                        "opportunity_type": "Course",
                        "is_free": True,
                        "stipend_or_cost": NS,
                        "mode": NS,
                        "location": NS,
                        "url": video_url,
                        "description": description,
                        "eligibility": "Everyone",
                        "skills": [query],
                    }
                )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"YouTube API error: {e}")
        return results

    async def _run_bing_queries(
        self,
        specs: list[tuple[str, str, str, str]],
        client: httpx.AsyncClient,
    ) -> list[dict]:
        """Run Bing dork queries sequentially with a 1.0s pause strictly between queries."""
        results: list[dict] = []
        for idx, (query, site, provider, opp_type) in enumerate(specs):
            results.extend(
                await self.scrape_google_dorks(
                    query, site, provider, opp_type, client=client
                )
            )
            if idx < len(specs) - 1:
                await asyncio.sleep(1.0)
        return results

    async def _run_with_semaphore(
        self, semaphore: asyncio.Semaphore, coro
    ) -> list[dict]:
        async with semaphore:
            return await coro

    async def fetch_jobs_and_internships(
        self, query: str, client: httpx.AsyncClient | None = None
    ) -> list[dict]:
        """Fetch jobs and internships, running non-Bing hosts concurrently and Bing queries sequentially."""
        bing_specs = [
            (query, "naukri.com/job-listings", "Naukri", "job"),
            (query, "linkedin.com/jobs", "LinkedIn", "job"),
            (query, "aicte-india.org", "AICTE", "internship"),
            (query, "unstop.com", "Unstop", "job"),
            (query, "unstop.com", "Unstop", "internship"),
            (query, "jobaaz.com", "Jobaaz", "job"),
            (query, "jobaaz.com", "Jobaaz", "internship"),
        ]

        async def _execute(active_client: httpx.AsyncClient) -> list[dict]:
            semaphore = asyncio.Semaphore(3)
            batches = await asyncio.gather(
                self._run_with_semaphore(
                    semaphore, self.scrape_internshala(query, client=active_client)
                ),
                self._run_with_semaphore(
                    semaphore, self.fetch_adzuna_jobs(query, client=active_client)
                ),
                self._run_bing_queries(bing_specs, client=active_client),
            )
            results: list[dict] = []
            for batch in batches:
                results.extend(batch)
            return results

        if client is not None:
            return await _execute(client)
        async with httpx.AsyncClient() as local_client:
            return await _execute(local_client)

    async def fetch_schemes_and_courses(
        self, query: str, client: httpx.AsyncClient | None = None
    ) -> list[dict]:
        """Fetch hackathons, courses, scholarships, workshops, and schemes (YouTube concurrently, Bing sequentially)."""
        bing_specs = [
            ("hackathon", "unstop.com", "Unstop", "Hackathon"),
            (query, "unstop.com", "Unstop", "course"),
            (query, "jobaaz.com", "Jobaaz", "course"),
            ("scholarship", "buddy4study.com", "Buddy4Study", "Scholarship"),
            ("workshop", "eventbrite.com", "Eventbrite", "Workshop"),
            ("scheme", "mmsky.mp.gov.in", "MMSKY", "Scheme"),
            ("course", "nptel.ac.in", "NPTEL", "Course"),
        ]

        async def _execute(active_client: httpx.AsyncClient) -> list[dict]:
            semaphore = asyncio.Semaphore(3)
            batches = await asyncio.gather(
                self._run_with_semaphore(
                    semaphore, self.fetch_youtube_tutorials(query, client=active_client)
                ),
                self._run_bing_queries(bing_specs, client=active_client),
            )
            results: list[dict] = []
            for batch in batches:
                results.extend(batch)
            return results

        if client is not None:
            return await _execute(client)
        async with httpx.AsyncClient() as local_client:
            return await _execute(local_client)

    async def _fetch_all_async(self, target_role: str) -> list[dict]:
        async with httpx.AsyncClient() as client:
            jobs = await self.fetch_jobs_and_internships(target_role, client=client)
            await asyncio.sleep(1.0)
            schemes = await self.fetch_schemes_and_courses(target_role, client=client)
            return jobs + schemes

    def fetch_all(self, target_role: str) -> list[dict]:
        """Synchronous wrapper for Celery tasks using a shared AsyncClient."""
        return asyncio.run(self._fetch_all_async(target_role))
