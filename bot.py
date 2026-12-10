import json
import os
import re
import time
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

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

def clean_announcement_text(url):
    """Extract only the announcement body, without site navigation or page chrome."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        for node in soup(["script", "style", "nav", "footer", "header", "noscript", "form"]):
            node.decompose()

        # Prefer a dedicated article/content container when the site provides one.
        candidates = soup.select(
            "article, main, .entry-content, .post-content, .article-content, "
            ".offer-content, .content-detail, .single-content"
        )
        container = max(candidates, key=lambda node: len(node.get_text(" ", strip=True))) if candidates else soup

        # Paragraphs preserve the announcement structure and avoid menus/sidebar links.
        paragraphs = []
        for node in container.select("p, li"):
            value = " ".join(node.get_text(" ", strip=True).split())
            if len(value) >= 35 and value not in paragraphs:
                paragraphs.append(value)

        if not paragraphs:
            raw = " ".join(container.get_text(" ", strip=True).split())
            # Remove common page furniture if the site has no paragraph markup.
            for noise in ("تخطي إلى المحتوى الرئيسي", "الرئيسية", "اتصل بنا"):
                raw = raw.replace(noise, " ")
            paragraphs = [raw] if raw else []

        # Drop repeated page title/date/view counters; keep the actual announcement text.
        useful = []
        for paragraph in paragraphs:
            if re.search(r"^\\d+\\s+مشاهدة$", paragraph):
                continue
            if paragraph not in useful:
                useful.append(paragraph)

        result = " ".join(useful)
        result = re.sub(r"\\s+", " ", result).strip()
        return result[:1800]
    except requests.RequestException as exc:
        print(f"Impossible de lire le détail de {url}: {exc}")
        return ""

def translate_text(text, target_language):
    if not text:
        return ""
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={
                "client": "gtx", "sl": "auto", "tl": target_language,
                "dt": "t", "q": text[:1800]
            },
            timeout=25,
        )
        response.raise_for_status()
        data = response.json()
        return "".join(part[0] for part in data[0] if part and part[0]).strip()
    except (requests.RequestException, ValueError, TypeError, IndexError) as exc:
        print(f"Traduction vers {target_language} indisponible: {exc}")
        return ""

def short_summary(text, limit=650):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    shortened = text[:limit].rsplit(" ", 1)[0]
    return shortened.rstrip("،,;: ") + "…"

def normalize(value):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", value.lower())
                   if unicodedata.category(c) != "Mn")

def deadline_is_active(text):
    normalized = normalize(text)
    match = re.search(
        r"limite de depot\\s*:\\s*(\\d{1,2})\\s+([a-z]+)\\s+(\\d{4})",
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
        text = re.sub(r"\\s+", " ", " ".join(parser.parts)).strip()
        return text[:1000]
    except requests.RequestException as exc:
        print(f"Impossible de lire le détail de {url}: {exc}")
        return ""

def translate_to_arabic(text):
    if not text:
        return ""
    try:
        response = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "ar", "dt": "t", "q": text[:1200]},
            timeout=25,
        )
        response.raise_for_status()
        data = response.json()
        return "".join(part[0] for part in data[0] if part and part[0]).strip()
    except (requests.RequestException, ValueError, TypeError, IndexError) as exc:
        print(f"Traduction arabe indisponible: {exc}")
        return ""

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

    # GitHub schedule is in UTC. Morocco is UTC+1 in the normal period:
    # 12:00 Morocco corresponds to 11:00 UTC.
    utc_hour = datetime.now(timezone.utc).hour
    include_bilingual_summary = utc_hour >= 11

    print(f"Annonces détectées : {len(announcements)}")
    print(f"Nouvelles annonces avec délai non expiré : {len(new_items)}")
    print(f"Descriptif bilingue activé : {include_bilingual_summary}")

    for url, title in reversed(new_items):
        message = "📢 NOUVELLE ANNONCE DE RECRUTEMENT – MAROC\\n\\n"
        message += f"🇫🇷 FRANÇAIS\\n{title}"
        if include_bilingual_summary:
            arabic_text = clean_announcement_text(url) or title
            french_title = translate_text(title, "fr") or title
            french_text = translate_text(arabic_text, "fr")
            message = "📢 NOUVELLE ANNONCE DE RECRUTEMENT – MAROC\\n\\n"
            message += f"🇫🇷 FRANÇAIS\\n{french_title}"
            if french_text:
                message += f"\\n\\n📝 Descriptif :\\n{short_summary(french_text)}"
            else:
                message += "\\n\\n📝 Descriptif français indisponible pour le moment."
            message += f"\\n\\n🇲🇦 العربية\\n{title}\\n{short_summary(arabic_text)}"
        message += f"\\n\\n🔗 الإعلان الكامل / Annonce complète :\\n{url}\\n\\nSource : alwadifa-maroc.com"
        telegram_send(message)
        sent.add(url)
        print("Envoyé :", title[:160])
        time.sleep(1)

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(sent), f, ensure_ascii=False, indent=2)

    if not new_items:
        print("Aucun nouveau concours actif à envoyer.")

if __name__ == "__main__":
    main()
