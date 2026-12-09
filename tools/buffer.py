"""Minimal Buffer GraphQL client (https://developers.buffer.com)."""
import json, os, urllib.error, urllib.request

URL = "https://api.buffer.com"
THUMB_MS = 150  # the cover is shown in the first 0.4 s of every clip (see cover.py)


def gql(query, variables=None):
    key = os.environ.get("BUFFER_API_KEY", "").strip().strip('"').strip("'")
    if not key:
        raise SystemExit("Falta el secreto BUFFER_API_KEY en GitHub.")
    req = urllib.request.Request(URL, json.dumps({"query": query, "variables": variables or {}}).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:300]
        if e.code in (401, 403):
            raise SystemExit(f"Buffer rechaza la clave ({e.code}: {body}). Genera otra en la cuenta de gaming "
                             "con account:read, posts:read y posts:write y cámbiala en BUFFER_API_KEY.")
        raise
    if data.get("errors"):
        raise RuntimeError(f"Buffer: {data['errors']}")
    return data["data"]


def organization_id():
    orgs = gql("query { account { organizations { id name } } }")["account"]["organizations"]
    want = os.environ.get("BUFFER_ORGANIZATION_ID")
    return want or orgs[0]["id"]


def channels(org_id):
    q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service name isDisconnected } }"
    return gql(q, {"o": org_id})["channels"]


def scheduled_count(org_id, channel_id):
    q = ("query($o: OrganizationId!, $c: [ChannelId!]) { posts(first: 100, input: {organizationId: $o, "
         "filter: {channelIds: $c, status: [scheduled, sending]}}) { edges { node { id } } } }")
    return len(gql(q, {"o": org_id, "c": [channel_id]})["posts"]["edges"])


def create_video_post(channel, text, video_url, title, category_id):
    inp = {"channelId": channel["id"], "schedulingType": "automatic", "mode": "addToQueue",
           "text": text, "assets": [{"video": {"url": video_url, "metadata": {"thumbnailOffset": THUMB_MS}}}]}
    if channel["service"] == "youtube":
        inp["metadata"] = {"youtube": {"title": title[:100], "categoryId": category_id,
                                       "privacy": "public", "madeForKids": False}}
    q = ("mutation($i: CreatePostInput!) { createPost(input: $i) { "
         "... on PostActionSuccess { post { id dueAt } } ... on MutationError { message } } }")
    res = gql(q, {"i": inp})["createPost"]
    if "message" in res and not res.get("post"):
        raise RuntimeError(f"Buffer ({channel['service']}): {res['message']}")
    return res["post"]


def scheduled_posts(org_id, channel_ids):
    q = ("query($o: OrganizationId!, $c: [ChannelId!]) { posts(first: 100, input: {organizationId: $o, "
         "filter: {channelIds: $c, status: [scheduled]}}) { edges { node { id text channelId dueAt assets { source } } } } }")
    return [e["node"] for e in gql(q, {"o": org_id, "c": channel_ids})["posts"]["edges"]]


def delete_post(post_id):
    return gql("mutation($i: DeletePostInput!) { deletePost(input: $i) { __typename } }", {"i": {"id": post_id}})


def edit_post_text(post_id, text, youtube_title=None, category_id="20"):
    q = "mutation($i: EditPostInput!) { editPost(input: $i) { __typename } }"
    if youtube_title:
        try:
            return gql(q, {"i": {"id": post_id, "text": text, "metadata": {"youtube": {
                "title": youtube_title[:100], "categoryId": category_id, "privacy": "public", "madeForKids": False}}}})
        except Exception as e:
            print("    (título de YouTube no editable, solo descripción):", str(e)[:120])
    return gql(q, {"i": {"id": post_id, "text": text}})


def edit_post_video(post_id, video_url):
    return gql("mutation($i: EditPostInput!) { editPost(input: $i) { __typename } }",
               {"i": {"id": post_id, "assets": [{"video": {"url": video_url, "metadata": {"thumbnailOffset": THUMB_MS}}}]}})
