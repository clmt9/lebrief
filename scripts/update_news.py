#!/usr/bin/env python3
"""Build data/news.json from public RSS feeds. No API key and no invented summaries."""
from __future__ import annotations
import email.utils, html, json, re, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "news.json"
CATEGORIES = ["France", "Monde", "Politique", "Sport", "Économie", "Sciences & tech", "Culture", "Faits divers"]
# Feeds are deliberately public RSS sources. If one is temporarily unavailable,
# the others continue to be processed.
FEEDS = [
    ("Le Monde", "https://www.lemonde.fr/rss/une.xml", None),
    ("Le Monde", "https://www.lemonde.fr/international/rss_full.xml", "Monde"),
    ("Le Monde", "https://www.lemonde.fr/politique/rss_full.xml", "Politique"),
    ("Le Monde", "https://www.lemonde.fr/sport/rss_full.xml", "Sport"),
    ("Le Monde", "https://www.lemonde.fr/economie/rss_full.xml", "Économie"),
    ("Le Monde", "https://www.lemonde.fr/sciences/rss_full.xml", "Sciences & tech"),
    ("Le Monde", "https://www.lemonde.fr/culture/rss_full.xml", "Culture"),
    ("Franceinfo", "https://www.franceinfo.fr/titres.rss", None),
    ("Franceinfo", "https://www.franceinfo.fr/politique.rss", "Politique"),
    ("Franceinfo", "https://www.franceinfo.fr/sports.rss", "Sport"),
    ("Franceinfo", "https://www.franceinfo.fr/economie.rss", "Économie"),
    ("Franceinfo", "https://www.franceinfo.fr/sciences.rss", "Sciences & tech"),
]

RULES = [
    ("Faits divers", ["enquête", "garde à vue", "incendie", "accident", "disparition", "meurtre", "procès", "police", "gendarmerie", "blessé", "mort", "décès"]),
    ("Sport", ["football", "foot", "ligue 1", "ligue des champions", "tennis", "rugby", "basket", "cyclisme", " formule 1", "f1", "olympique", "match", "transfert", "championnat"]),
    ("Économie", ["économie", "économique", "entreprise", "bourse", "inflation", "emploi", "chômage", "budget", "impôt", "banque", "croissance", "prix", "industrie"]),
    ("Sciences & tech", ["science", "scientifique", "recherche", "espace", "nasa", "technologie", "intelligence artificielle", " ia ", "climat", "énergie", "santé", "médicament", "découverte"]),
    ("Culture", ["culture", "cinéma", "film", "musique", "livre", "littérature", "exposition", "artiste", "festival", "série", "théâtre"]),
    ("Politique", ["gouvernement", "président", "ministre", "assemblée nationale", "sénat", "élection", "député", "parti", "parlement", "loi", "elysée", "commission européenne"]),
]


def clean(value: str) -> str:
    value = re.sub(r"<script\b[^>]*>.*?</script>", " ", value or "", flags=re.I | re.S)
    value = re.sub(r"<style\b[^>]*>.*?</style>", " ", value, flags=re.I | re.S)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def text_of(node, names):
    for name in names:
        found = node.find(name)
        if found is not None and found.text:
            return found.text.strip()
    return ""


def parse_date(raw: str):
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        except ValueError:
            return None


def guess_category(title: str, summary: str) -> str:
    blob = f" {title} {summary} ".lower()
    for category, words in RULES:
        if any(word in blob for word in words):
            return category
    if any(w in blob for w in ["france", "français", "française", "paris", "région", "mairie", "territoire"]):
        return "France"
    return "Monde"


def fetch_feed(source, url, forced_category):
    req = Request(url, headers={"User-Agent": "LeBrief-RSS/1.0 (+GitHub Actions)", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
    with urlopen(req, timeout=20) as response:
        raw = response.read(4_000_000)
    root = ET.fromstring(raw)
    entries = root.findall(".//item")
    # Atom support
    if not entries:
        entries = root.findall(".//{http://www.w3.org/2005/Atom}entry")
    results = []
    for item in entries:
        title = clean(text_of(item, ["title", "{http://www.w3.org/2005/Atom}title"]))
        summary = clean(text_of(item, ["{http://purl.org/rss/1.0/modules/content/}encoded", "description", "summary", "{http://www.w3.org/2005/Atom}summary", "{http://www.w3.org/2005/Atom}content"]))
        link = text_of(item, ["link"])
        if not link:
            atom_link = item.find("{http://www.w3.org/2005/Atom}link")
            if atom_link is not None:
                link = atom_link.attrib.get("href", "")
        date_raw = text_of(item, ["pubDate", "published", "updated", "{http://www.w3.org/2005/Atom}published", "{http://www.w3.org/2005/Atom}updated"])
        published = parse_date(date_raw)
        if not title or not link or not published:
            continue
        if published > datetime.now(timezone.utc) + timedelta(hours=12):
            continue
        if published < datetime.now(timezone.utc) - timedelta(hours=36):
            continue
        # Écarter les récapitulatifs qui remontent souvent dans les flux plusieurs jours après les faits.
        headline = title.lower()
        if any(term in headline for term in ("récap sport", "récapitulatif", "revue de presse", "le récap", "récap du week-end", "récap du weekend")):
            continue
        category = forced_category or guess_category(title, summary)
        if category not in CATEGORIES:
            category = "Monde"
        # Use the fullest text actually supplied by the RSS publisher.
        # Do not fabricate missing context or paraphrase beyond the source.
        full_text = summary[:3600] if summary else title
        excerpt = full_text[:1800]
        results.append({
            "category": category,
            "title": title[:240],
            "summary": excerpt,
            "detail": full_text,
            "publishedAt": published.isoformat().replace("+00:00", "Z"),
            "source": source,
            "url": link,
            "facts": [],
            "context": "Contenu issu du flux RSS publié par la source. Sa longueur dépend des informations fournies par le média ; consulte l’article original pour le contexte complet."
        })
    return results


def main():
    now = datetime.now(timezone.utc)
    candidates = []
    failures = []
    for source, url, category in FEEDS:
        try:
            candidates.extend(fetch_feed(source, url, category))
            print(f"OK {source}: {url}")
        except Exception as exc:
            failures.append(f"{url}: {type(exc).__name__}: {exc}")
            print(f"WARN {url}: {exc}")

    # Garder temporairement les articles récents si un flux les retire trop vite.
    # La limite stricte de 36 h évite de recycler les mêmes sujets plusieurs jours.
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
            for item in old.get("articles", []):
                dt = parse_date(item.get("publishedAt", ""))
                if dt and dt >= now - timedelta(hours=36):
                    candidates.append(item)
        except Exception:
            pass

    unique = {}
    for item in candidates:
        key = re.sub(r"\W+", " ", item["title"].lower()).strip()
        if not key:
            continue
        current = unique.get(key)
        if current is None or item.get("publishedAt", "") > current.get("publishedAt", ""):
            unique[key] = item

    articles = list(unique.values())
    articles.sort(key=lambda x: x.get("publishedAt", ""), reverse=True)
    # Garder une sélection fraîche et équilibrée, jusqu'à 8 articles par rubrique.
    selected, counts = [], {cat: 0 for cat in CATEGORIES}
    for item in articles:
        cat = item.get("category", "Monde")
        if cat not in counts or counts[cat] >= 8:
            continue
        selected.append(item)
        counts[cat] += 1
    selected.sort(key=lambda x: x.get("publishedAt", ""), reverse=True)

    if not selected:
        raise SystemExit("No RSS article could be retrieved; keeping the previous published JSON unchanged.")
    payload = {
        "generatedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "timezone": "Europe/Paris",
        "articleCount": len(selected),
        "sourcesChecked": len(FEEDS),
        "sourcesWithErrors": len(failures),
        "freshnessWindowHours": 36,
        "articles": selected,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(selected)} articles to {OUT}")
    if failures:
        print("Some feeds failed (others were still used):\n" + "\n".join(failures))

if __name__ == "__main__":
    main()
