import json
import os
import re
import time
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests

BASE_URL = "https://alwadifa-maroc.com"
LIST_URL = BASE_URL + "/offre/public"
STATE_FILE = "sent_ids.json"
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
HEADERS = {"User-Agent": "ConcoursMarocBot/1.0 (public recruitment monitoring)"}

MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12,
}


class CompetitionParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self.current_href = None
        self.current_text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            if "/offre/show/id/" in href:
                self.current_href = urljoin(BASE_URL, href)
                self.current_text = []

    def handle_data(self, data):
        if self.current_href:
            value = " ".join(data.split())
            if value:
                self.current_text.append(value)

    def handle_endtag(self, tag):
        if tag == "a" and self.current_href:
            title = " ".join(" ".join(self.current_text).split())
            if title:
                self.items.append((self.current_href, title))
            self.current_href = None
            self.current_text = []


class DetailTextParser(HTMLParser):
    """Extract readable announcement text while ignoring page navigation."""
    SKIP_TAGS = {"script", "style", "nav", "header", "footer", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth:
            value = " ".join(data.split())
            if value:
                self.parts.append(value)


def normalize(value):
    import unicodedata
    return "".join(
        c for c in unicodedata.normalize("NFD", value.lower())
        if unicodedata.category(c) != "Mn"
    )


def deadline_is_active(text):
    normalized = normalize(text)
    match = re.search(
        r"limite de depot\s*:?\s*(\d{1,2})\s+([a-z]+)\s+(\d{4})",
        normalized
    )
    if not match:
        return True
    day, month_name, year = match.groups()
    month = MONTHS.get(month_name)
    if not month:
        return True
    try:
        return date(int(year), month, int(day)) >= date.today()
    except ValueError:
        return True


def get_detail_text(url):
    try:
        response = requests.get(url, headers=HEADERS, timeout=30)
        response.raise_for_status()
        parser = DetailTextParser()
        parser.feed(response.text)
        text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
        return text
    except requests.RequestException as exc:
        print(f"Impossible de lire le détail de {url}: {exc}")
        return ""


def extract_field(text, patterns):
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            value = re.sub(r"\s+", " ", match.group(1)).strip(" :.-")
            if value:
                return value[:160]
    return ""


def make_message(title, url):
    details = get_detail_text(url)
    lines = [
        "📢 CONCOURS DE RECRUTEMENT",
        "",
        f"📌 Poste : {title}",
    ]

    organisme = extract_field(details, [
        r"(?:organisme|établissement|etablissement|administration)\s*[:：-]\s*([^.!?\n]{3,160})",
    ])
    ville = extract_field(details, [
        r"(?:lieu|ville|localisation|lieu d'affectation)\s*[:：-]\s*([^,;.!?\n]{2,100})",
    ])
    deadline = extract_field(details, [
        r"(?:date limite de candidature|date limite de dépôt|date limite de depot|dernier délai|dernier delai|limite de dépôt|limite de depot)\s*[:：-]?\s*([^.!?\n]{3,80})",
    ])
    profil = extract_field(details, [
        r"(?:profil recherché|profil recherche|conditions d'accès|conditions d'acces)\s*[:：-]\s*([^.!?\n]{3,160})",
    ])
    diplome = extract_field(details, [
        r"(?:diplôme souhaité|diplome souhaite|diplôme exigé|diplome exige|diplôme demandé|diplome demande|diplôme requis|diplome requis|niveau d'études|niveau d'etudes|الشهادة المطلوبة|الدبلوم المطلوب|المستوى الدراسي)\s*[:：-]?\s*([^.!?،؛]{3,150})",
    ])
    specialite = extract_field(details, [
        r"(?:spécialité|specialite|spécialisation|specialisation|discipline|domaine de spécialité|domaine de specialite|التخصص|التخصصات)\s*[:：-]?\s*([^.!?،؛]{3,150})",
    ])

    if organisme:
        lines.append(f"🏛️ Organisme : {organisme}")
    if profil:
        lines.append(f"👤 Profil : {profil}")
    if diplome:
        lines.append(f"🎓 Diplôme souhaité : {diplome}")
    if specialite:
        lines.append(f"🧩 Spécialité : {specialite}")
    if ville:
        lines.append(f"📍 Lieu : {ville}")
    if deadline:
        lines.append(f"📅 Date limite : {deadline}")

    lines.extend([
        "",
        f"🔗 Détails et candidature : {url}",
        "",
        "Source : Alwadifa Maroc",
    ])
    return "\n".join(lines)



def telegram_send(message):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": CHAT_ID, "text": message, "disable_web_page_preview": True},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError("Telegram a refusé l'envoi du message.")


def main():
    if not BOT_TOKEN or not CHAT_ID:
        raise SystemExit("Configuration manquante : TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID.")

    response = requests.get(LIST_URL, headers=HEADERS, timeout=40)
    response.raise_for_status()

    parser = CompetitionParser()
    parser.feed(response.text)

    announcements = {}
    for url, title in parser.items:
        announcements[url] = title

    if not announcements:
        raise SystemExit(
            "Aucune annonce détectée sur Alwadifa-Maroc. "
            "La structure du site a peut-être changé ; aucun message n'a été envoyé."
        )

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            sent = set(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        sent = set()

    new_items = [
        (url, title) for url, title in announcements.items()
        if url not in sent and deadline_is_active(title)
    ][:5]

    for url, title in reversed(new_items):
        telegram_send(make_message(title, url))
        sent.add(url)
        print("Envoyé :", title[:160])
        time.sleep(1)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(sent), f, ensure_ascii=False, indent=2)

    if not new_items:
        print("Aucun nouveau concours actif à envoyer.")


if __name__ == "__main__":
    main()
