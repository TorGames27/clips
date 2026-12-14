"""Anuncia en Discord (#clips-y-momentos) cada clip cuando ya ha salido en TikTok o YouTube,
con el enlace a la publicación de tu perfil (así las visualizaciones cuentan allí).

Usa un webhook del canal: secreto DISCORD_WEBHOOK_URL en GitHub. Sin él, no hace nada.
El enlace de cada publicación se pide a Buffer (externalLink). Si Buffer aún no lo tiene,
el clip espera a la siguiente pasada; nunca se manda el vídeo de GitHub.
"""
import datetime as dt, json, os, urllib.error, urllib.request

MAX_PER_RUN = 4  # como mucho 4 avisos por pasada, para no llenar el canal
NAMES = {"tiktok": "TikTok", "youtube": "YouTube"}


def _parse(t):
    try:
        return dt.datetime.fromisoformat(t.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def _key(service, t):
    d = _parse(t)
    return (service, d.strftime("%Y-%m-%dT%H:%M")) if d else None


def _due(clip):
    times = [_parse(t) for t in (clip.get("due") or {}).values() if t]
    times = [t for t in times if t]
    return min(times) if times else None


def _post(url, payload):
    req = urllib.request.Request(url, json.dumps(payload).encode(), headers={
        "Content-Type": "application/json", "User-Agent": "TorGames27-clips (github.com/TorGames27/clips)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()


def _published_links():
    """{(servicio, 'AAAA-MM-DDTHH:MM' de dueAt): enlace} de las publicaciones ya enviadas en Buffer."""
    import buffer
    org = buffer.organization_id()
    q = ("query($o: OrganizationId!, $a: String) { posts(first: 100, after: $a, input: {organizationId: $o, "
         "filter: {status: [sent]}}) { edges { node { dueAt channelService externalLink } } "
         "pageInfo { hasNextPage endCursor } } }")
    links, after = {}, None
    for _ in range(5):
        page = buffer.gql(q, {"o": org, "a": after})["posts"]
        for e in page["edges"]:
            n = e["node"]
            k = _key(n.get("channelService"), n.get("dueAt"))
            if k and n.get("externalLink"):
                links[k] = n["externalLink"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    return links


def announce(state, repo, branch, twitch_login="TorGames27"):
    """Marca con 'discord' los clips ya anunciados. Devuelve cuántos ha anunciado."""
    url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if not url:
        return 0
    now = dt.datetime.now(dt.timezone.utc)
    ready = []
    for clip in state["queued"] + state["pending"]:
        due = _due(clip)
        if clip.get("discord") or not due or due > now:
            continue
        if now - due > dt.timedelta(days=3):  # clips antiguos: no se anuncian tarde
            clip["discord"] = "omitido"
            continue
        ready.append((due, clip))
    if not ready:
        return 0
    try:
        links = _published_links()
    except Exception as e:  # sin enlaces no se anuncia nada (nunca el vídeo de GitHub)
        print(f"  ✘ discord: no se pudieron leer los enlaces de Buffer: {e}")
        return 0
    sent = 0
    for _, clip in sorted(ready, key=lambda x: x[0]):
        if sent >= MAX_PER_RUN:
            break
        found = []
        for service, t in (clip.get("due") or {}).items():
            k = _key(service, t)
            if k in links:
                found.append((service, links[k]))
        if not found:
            print(f"  … discord: {clip['file']} aún sin enlace publicado, espera")
            continue
        game = clip.get("game") or ""
        lines = [f"🎬 **{clip.get('title', 'Nuevo clip')}**" + (f" · {game}" if game else "")]
        for i, (service, link) in enumerate(found):
            # el primero sin <> para que Discord muestre la vista previa del vídeo
            lines.append(f"▶️ {NAMES.get(service, service)}: " + (link if i == 0 else f"<{link}>"))
        lines.append(f"Recién salido del directo 🍻 ¿Te lo perdiste? → <https://twitch.tv/{twitch_login}>")
        try:
            _post(url, {"username": "Clips del Bar", "content": "\n".join(lines)[:1900],
                        "allowed_mentions": {"parse": []}})
            clip["discord"] = now.isoformat()
            sent += 1
            print(f"  → discord: {clip['file']} ({', '.join(s for s, _ in found)})")
        except (urllib.error.URLError, OSError) as e:
            print(f"  ✘ discord: {e}")
            break
    return sent
