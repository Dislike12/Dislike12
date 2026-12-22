#!/usr/bin/env python3
"""Fetch real GitHub data for the profile cards.

Every metric comes from the GitHub GraphQL API for the configured account.
Total contributions use one source for the whole profile:

  contributionsCollection {
    contributionCalendar { totalContributions weeks { contributionDays { ... } } }
  }

The statistics card, the contribution graph card and the languages card all
read the same saved profile/data/github.json, so their totals always agree.

Token lookup order:
  1. GITHUB_TOKEN environment variable
  2. `gh auth token` (local GitHub CLI session)

Usage:
  python3 profile/scripts/generate_stats.py
  python3 profile/scripts/generate_stats.py --username Dislike12
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "profile" / "data" / "github.json"

QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    name
    bio
    location
    followers { totalCount }
    pullRequests { totalCount }
    issues { totalCount }
    repositories(
      ownerAffiliations: OWNER
      first: 100
      isFork: false
      privacy: PUBLIC
      orderBy: { field: STARGAZERS, direction: DESC }
    ) {
      totalCount
      nodes {
        name
        url
        description
        stargazerCount
        primaryLanguage { name }
        languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
          edges { size node { name } }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays { date contributionCount weekday }
        }
      }
    }
  }
}
"""


def github_token() -> str:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip()
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except Exception as exc:  # pragma: no cover - depends on local CLI
        raise SystemExit(
            "No GitHub token found. Set GITHUB_TOKEN or sign in with `gh auth login`."
        ) from exc


def graphql(token: str, login: str) -> dict:
    payload = json.dumps({"query": QUERY, "variables": {"login": login}})
    proc = subprocess.run(
        [
            "curl", "-sS", "-X", "POST", "https://api.github.com/graphql",
            "-H", f"Authorization: Bearer {token}",
            "-H", "Content-Type: application/json",
            "-H", "User-Agent: dislike12-profile-cards",
            "--data-binary", "@-",
        ],
        input=payload,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise SystemExit(f"GitHub API request failed: {proc.stderr.strip()}")
    data = json.loads(proc.stdout)
    if data.get("errors"):
        raise SystemExit("GitHub API errors: " + "; ".join(e["message"] for e in data["errors"]))
    return data["data"]["user"]


def build_data(user: dict) -> dict:
    repos = user["repositories"]["nodes"]
    languages: dict[str, int] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            languages[name] = languages.get(name, 0) + edge["size"]

    calendar = user["contributionsCollection"]["contributionCalendar"]
    days = []
    for week_index, week in enumerate(calendar["weeks"]):
        for day in week["contributionDays"]:
            days.append(
                {
                    "date": day["date"],
                    "count": day["contributionCount"],
                    "weekday": day["weekday"],
                    "week": week_index,
                }
            )

    total_contributions = calendar["totalContributions"]
    return {
        "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "username": user["login"],
        "name": user["name"],
        "bio": user["bio"],
        "location": user["location"],
        "followers": user["followers"]["totalCount"],
        "scope": {
            "repositories": "ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC",
            "contributions": "contributionsCollection.contributionCalendar (default range)",
            "dateRange": [days[0]["date"] if days else None, days[-1]["date"] if days else None],
        },
        "stats": {
            "totalContributions": total_contributions,
            "prs": user["pullRequests"]["totalCount"],
            "issues": user["issues"]["totalCount"],
            "stars": sum(r["stargazerCount"] for r in repos),
            "repos": user["repositories"]["totalCount"],
        },
        "languages": [
            {"name": name, "size": size}
            for name, size in sorted(languages.items(), key=lambda item: -item[1])
        ],
        "contributions": {
            "total": total_contributions,
            "weeks": len(calendar["weeks"]),
            "days": days,
        },
        "repos": [
            {
                "name": r["name"],
                "url": r["url"],
                "description": r["description"] or "",
                "stars": r["stargazerCount"],
                "language": (r["primaryLanguage"] or {}).get("name"),
            }
            for r in repos
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", default="Dislike12")
    parser.add_argument("--output", type=Path, default=OUT)
    args = parser.parse_args()

    token = github_token()
    user = graphql(token, args.username)
    if user["login"].lower() != args.username.lower():
        raise SystemExit(f"Authenticated as {user['login']}, expected {args.username}.")
    data = build_data(user)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    s = data["stats"]
    print(
        f"Saved {args.output.relative_to(ROOT)}: total contributions={s['totalContributions']} "
        f"(calendar total), PRs={s['prs']}, issues={s['issues']}, stars={s['stars']}, "
        f"repos={s['repos']}, languages={len(data['languages'])}, "
        f"days={len(data['contributions']['days'])} "
        f"[{data['scope']['dateRange'][0]}..{data['scope']['dateRange'][1]}]"
    )


if __name__ == "__main__":
    sys.exit(main())
