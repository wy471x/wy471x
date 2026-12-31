#!/usr/bin/env python3
"""Refresh the "Open Source" list in README.md.

Participation is defined as: opened an issue, merged a pull request, or
reviewed a pull request in the repository.

Categories and exclusions live in .github/oss.json. Repositories that are not
listed there are still reported, under the fallback category, and announced in
the workflow log so they can be filed properly.

Requires the `gh` CLI (GH_TOKEN is picked up from the environment).

    GH_TOKEN=... python3 .github/scripts/update-oss-list.py [--check]
"""

import json
import os
import re
import subprocess
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
README = os.path.join(ROOT, "README.md")
CONFIG = os.path.join(ROOT, ".github", "oss.json")
START = "<!-- OSS:START -->"
END = "<!-- OSS:END -->"
PROJECTS_START = "<!-- PROJECTS:START -->"
PROJECTS_END = "<!-- PROJECTS:END -->"

QUERIES = {
    "issue": "author:{user}+is:issue",
    "pr": "author:{user}+is:pr+is:merged",
    "review": "reviewed-by:{user}+is:pr",
}


def gh_api(path):
    proc = subprocess.run(
        ["gh", "api", path, "--paginate", "--jq", ".items[] | .repository_url"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(f"gh api failed for {path}\n{proc.stderr.strip()}")
    return [
        line.strip().replace("https://api.github.com/repos/", "")
        for line in proc.stdout.splitlines()
        if line.strip()
    ]


def collect(user):
    totals = Counter()
    for kind, template in QUERIES.items():
        repos = gh_api(f"search/issues?q={template.format(user=user)}&per_page=100")
        print(f"  {kind:7} {len(repos):3} hits across {len(set(repos))} repos")
        totals.update(repos)
    return totals


def build_section(totals, config):
    user = config["user"]
    excluded = set(config.get("exclude", []))
    fallback = config.get("fallback_category", "Others")

    candidates = {
        repo: n
        for repo, n in totals.items()
        if n > 0 and repo not in excluded and not repo.startswith(f"{user}/")
    }

    buckets = []
    filed = set()
    for category in config.get("categories", []):
        repos = [r for r in category["repos"] if r in candidates]
        filed.update(category["repos"])
        if repos:
            buckets.append((category["name"], repos))

    leftovers = [r for r in candidates if r not in filed]
    if leftovers:
        for index, (name, repos) in enumerate(buckets):
            if name == fallback:
                buckets[index] = (name, repos + leftovers)
                break
        else:
            buckets.append((fallback, leftovers))
        print(
            "::notice title=Uncategorized repositories::"
            + ", ".join(sorted(leftovers))
            + " — add them to .github/oss.json"
        )

    main_buckets = [(name, repos) for name, repos in buckets if name != fallback]
    fallback_repos = [
        repo
        for name, repos in buckets
        if name == fallback
        for repo in repos
    ]

    lines = []
    if main_buckets:
        lines.append("| Area | Repositories |")
        lines.append("| :--- | :--- |")
        for name, repos in main_buckets:
            ordered = sorted(repos, key=lambda r: (-candidates[r], r.lower()))
            links = "&nbsp;· ".join(f"[{repo}](https://github.com/{repo})" for repo in ordered)
            lines.append(f"| **{name}** | {links} |")

    if fallback_repos:
        ordered = sorted(fallback_repos, key=lambda r: (-candidates[r], r.lower()))
        if lines:
            lines.append("")
        lines.append("<details>")
        lines.append(f"<summary>More contributions ({len(ordered)})</summary>")
        lines.append("")
        for repo in ordered:
            lines.append(f"- [{repo}](https://github.com/{repo})")
        lines.append("")
        lines.append("</details>")

    return "\n".join(lines).rstrip() + "\n"


def collect_projects(user, topic):
    proc = subprocess.run(
        [
            "gh",
            "api",
            f"users/{user}/repos?type=owner&per_page=100",
            "--paginate",
            "--slurp",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(f"gh api failed for users/{user}/repos\n{proc.stderr.strip()}")
    pages = json.loads(proc.stdout)
    repos = [
        repo
        for page in pages
        for repo in page
        if not repo.get("fork")
        and not repo.get("private")
        and topic in (repo.get("topics") or [])
    ]
    repos.sort(
        key=lambda r: (r.get("stargazers_count", 0), r.get("pushed_at", "")),
        reverse=True,
    )
    print(f"  projects {len(repos):3} repos with topic '{topic}'")
    return repos


def clean_description(name, desc):
    text = (desc or "").strip()
    if not text:
        return ""
    tokens = [re.escape(part) for part in re.split(r"[-_]+", name) if part]
    if tokens:
        pattern = r"^" + r"[\s_-]+".join(tokens) + r"\s*[—–-]\s*"
        text = re.sub(pattern, "", text, flags=re.IGNORECASE).strip()
    return text.rstrip(".").strip()


def build_projects_section(repos, overrides=None):
    overrides = overrides or {}
    lines = []
    for repo in repos:
        name = repo["name"]
        url = repo["html_url"]
        if name in overrides:
            desc = overrides[name].strip()
        else:
            desc = clean_description(name, repo.get("description"))
        if desc:
            lines.append(f"- [**{name}**]({url}) — {desc}")
        else:
            lines.append(f"- [**{name}**]({url})")
    return ("\n".join(lines) + "\n") if lines else ""


def replace_block(readme, start, end, content):
    if start not in readme or end not in readme:
        raise SystemExit(f"README.md is missing the {start} / {end} markers")
    head, rest = readme.split(start, 1)
    _, tail = rest.split(end, 1)
    return f"{head}{start}\n{content}{end}{tail}"


def main():
    check_only = "--check" in sys.argv
    with open(CONFIG, encoding="utf-8") as fh:
        config = json.load(fh)

    print(f"Scanning participation for {config['user']}...")
    section = build_section(collect(config["user"]), config)

    projects_topic = config.get("projects_topic")
    projects_section = None
    if projects_topic:
        projects_section = build_projects_section(
            collect_projects(config["user"], projects_topic),
            config.get("project_descriptions"),
        )

    with open(README, encoding="utf-8") as fh:
        readme = fh.read()

    updated = replace_block(readme, START, END, section)
    if projects_section is not None:
        updated = replace_block(updated, PROJECTS_START, PROJECTS_END, projects_section)

    if updated == readme:
        print("README already up to date.")
        return

    if check_only:
        raise SystemExit("README is out of date (run without --check to rewrite).")

    with open(README, "w", encoding="utf-8") as fh:
        fh.write(updated)
    print("README.md updated.")


if __name__ == "__main__":
    main()
