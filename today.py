import datetime
import hashlib
import json
import os
import xml.etree.ElementTree as ET

import requests

API_URL = "https://api.github.com/graphql"
LOGIN = os.environ["USER_NAME"]
BIRTH = datetime.date(2006, 1, 1)
CACHE_FILE = os.path.join("cache", "loc.json")
SVG_FILES = ("dark_mode.svg", "light_mode.svg")
SVG_NS = "http://www.w3.org/2000/svg"

PROFILE_QUERY = """
query($login: String!) {
  user(login: $login) {
    id
    followers { totalCount }
    owned: repositories(ownerAffiliations: OWNER) { totalCount }
    involved: repositories(ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]) { totalCount }
  }
}
"""

STARS_QUERY = """
query($login: String!, $after: String) {
  user(login: $login) {
    repositories(first: 100, after: $after, ownerAffiliations: OWNER) {
      nodes { stargazerCount }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""

REPOS_QUERY = """
query($login: String!, $after: String) {
  user(login: $login) {
    repositories(first: 50, after: $after, ownerAffiliations: [OWNER, COLLABORATOR, ORGANIZATION_MEMBER]) {
      nodes {
        nameWithOwner
        defaultBranchRef { target { oid } }
      }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""

HISTORY_QUERY = """
query($owner: String!, $name: String!, $author: ID!, $after: String) {
  repository(owner: $owner, name: $name) {
    defaultBranchRef {
      target {
        ... on Commit {
          history(first: 100, after: $after, author: {id: $author}) {
            nodes { additions deletions }
            pageInfo { hasNextPage endCursor }
          }
        }
      }
    }
  }
}
"""

EMPTY_PAGE = {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}


class GitHub:
    def __init__(self, token):
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"bearer {token}"
        self.calls = 0

    def query(self, text, **variables):
        self.calls += 1
        response = self.session.post(API_URL, json={"query": text, "variables": variables}, timeout=60)
        if response.status_code != 200:
            raise RuntimeError(f"GitHub API {response.status_code}: {response.text[:300]}")
        body = response.json()
        if body.get("errors"):
            print("GitHub API warning:", body["errors"])
        if not body.get("data"):
            raise RuntimeError(f"GitHub API returned no data: {body.get('errors')}")
        return body["data"]

    def pages(self, text, pick, **variables):
        cursor = None
        while True:
            page = pick(self.query(text, after=cursor, **variables)) or EMPTY_PAGE
            yield from (node for node in page["nodes"] if node)
            if not page["pageInfo"]["hasNextPage"]:
                return
            cursor = page["pageInfo"]["endCursor"]


def user_repos(data):
    return data["user"]["repositories"]


def commit_history(data):
    repo = data.get("repository") or {}
    branch = repo.get("defaultBranchRef") or {}
    return (branch.get("target") or {}).get("history")


def load_cache():
    try:
        with open(CACHE_FILE) as handle:
            return json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_cache(entries):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, "w") as handle:
        json.dump(entries, handle, indent=1, sort_keys=True)
        handle.write("\n")


def scan_repo(gh, full_name, head, author_id):
    owner, name = full_name.split("/", 1)
    entry = {"head": head, "commits": 0, "added": 0, "deleted": 0}
    for commit in gh.pages(HISTORY_QUERY, commit_history, owner=owner, name=name, author=author_id):
        entry["commits"] += 1
        entry["added"] += commit["additions"]
        entry["deleted"] += commit["deletions"]
    return entry


def code_stats(gh, author_id):
    previous = load_cache()
    current = {}
    rescanned = 0
    try:
        for repo in gh.pages(REPOS_QUERY, user_repos, login=LOGIN):
            branch = repo.get("defaultBranchRef")
            if not branch:
                continue
            key = hashlib.sha256(repo["nameWithOwner"].encode()).hexdigest()
            head = branch["target"]["oid"]
            cached = previous.get(key)
            if cached and cached.get("head") == head:
                current[key] = cached
            else:
                current[key] = scan_repo(gh, repo["nameWithOwner"], head, author_id)
                rescanned += 1
    except Exception:
        save_cache({**previous, **current})
        raise
    save_cache(current)
    totals = {field: sum(entry[field] for entry in current.values()) for field in ("commits", "added", "deleted")}
    totals["rescanned"] = rescanned
    return totals


def years_since(birth, today):
    years = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
    return f"{years} year" + ("" if years == 1 else "s")


def write_svgs(values):
    ET.register_namespace("", SVG_NS)
    for path in SVG_FILES:
        tree = ET.parse(path)
        for node in tree.iter():
            key = node.get("id")
            if key in values:
                node.text = values[key]
        tree.write(path, encoding="utf-8", xml_declaration=True)


def main():
    gh = GitHub(os.environ["ACCESS_TOKEN"])
    today = datetime.date.today()

    profile = gh.query(PROFILE_QUERY, login=LOGIN)["user"]
    stars = sum(repo["stargazerCount"] for repo in gh.pages(STARS_QUERY, user_repos, login=LOGIN))
    code = code_stats(gh, profile["id"])

    values = {
        "uptime": years_since(BIRTH, today),
        "repos": f"{profile['owned']['totalCount']:,}",
        "contributed": f"{profile['involved']['totalCount']:,}",
        "stars": f"{stars:,}",
        "followers": f"{profile['followers']['totalCount']:,}",
        "commits": f"{code['commits']:,}",
        "loc": f"{code['added'] - code['deleted']:,}",
        "added": f"{code['added']:,}",
        "deleted": f"{code['deleted']:,}",
        "sync": today.isoformat(),
    }
    write_svgs(values)

    width = max(map(len, [*values, "repos rescanned"]))
    for key, value in values.items():
        print(f"{key:<{width}}  {value}")
    print(f"{'repos rescanned':<{width}}  {code['rescanned']}")
    print(f"{'api calls':<{width}}  {gh.calls}")


if __name__ == "__main__":
    main()
