import json
import os
import re
import time
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin

import requests
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
import arabic_reshaper
from bidi.algorithm import get_display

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



def prepare_display_text(text):
    if re.search(r"[\u0600-\u06FF]", text):
        try:
            return get_display(arabic_reshaper.reshape(text))
        except Exception:
            return text
    return text


def poster_field(details, patterns):
    return extract_field(details, patterns)


def make_poster(title, details):
    """Build a clean 4:5 recruitment poster for Facebook."""
    width, height = 1080, 1350
    image = Image.new("RGB", (width, height), "#F2F4F7")
    draw = ImageDraw.Draw(image)
    regular = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    def font(size, strong=False):
        return ImageFont.truetype(bold if strong else regular, size)

    navy, blue, red = "#142B4A", "#315B82", "#C94752"
    draw.rounded_rectangle((42, 42, 1038, 1308), radius=38, fill="white")
    draw.rounded_rectangle((42, 42, 1038, 350), radius=38, fill=navy)
    draw.rectangle((42, 290, 1038, 350), fill=navy)
    draw.rounded_rectangle((88, 92, 245, 105), radius=6, fill=red)
    draw.text((88, 145), "CONCOURS PUBLIC", font=font(34, True), fill="white")
    draw.text((88, 205), "RECRUTEMENT", font=font(58, True), fill="white")

    title = prepare_display_text(title.strip())
    title_font = font(42, True)
    lines, current = [], ""
    for word in title.split():
        candidate = (current + " " + word).strip()
        if draw.textbbox((0, 0), candidate, font=title_font)[2] <= 870:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > 4:
        lines = lines[:4]
        lines[-1] = lines[-1].rstrip(" .") + "…"

    y = 405
    for line in lines:
        draw.text((90, y), line, font=title_font, fill=navy)
        y += 62
    y += 28

    fields = [
        ("ORGANISME", poster_field(details, [r"(?:organisme|établissement|etablissement|administration)\s*[:：-]\s*([^.!?]{3,150})"])),
        ("PROFIL", poster_field(details, [r"(?:profil recherché|profil recherche|conditions d'accès|conditions d'acces)\s*[:：-]\s*([^.!?]{3,150})"])),
        ("DIPLÔME SOUHAITÉ", poster_field(details, [r"(?:diplôme souhaité|diplome souhaite|diplôme exigé|diplome exige|diplôme demandé|diplome demande|diplôme requis|diplome requis|niveau d'études|niveau d'etudes|الشهادة المطلوبة|الدبلوم المطلوب|المستوى الدراسي)\s*[:：-]?\s*([^.!?،؛]{3,150})"])),
        ("SPÉCIALITÉ", poster_field(details, [r"(?:spécialité|specialite|spécialisation|specialisation|discipline|domaine de spécialité|domaine de specialite|التخصص|التخصصات)\s*[:：-]?\s*([^.!?،؛]{3,150})"])),
        ("LIEU", poster_field(details, [r"(?:lieu|ville|localisation)\s*[:：-]\s*([^,;.!?]{2,90})"])),
        ("DATE LIMITE", poster_field(details, [r"(?:date limite de candidature|date limite de dépôt|date limite de depot|dernier délai|dernier delai|limite de dépôt|limite de depot)\s*[:：-]?\s*([^.!?]{3,75})"])),
    ]
    for label, value in fields:
        if not value or y > 1080:
            continue
        draw.rounded_rectangle((88, y, 992, y + 122), radius=18, fill="#F0F3F7")
        draw.text((120, y + 15), label, font=font(21, True), fill=blue)
        value = prepare_display_text(value[:100])
        value_font = font(27)
        words, row, value_lines = value.split(), "", []
        for word in words:
            candidate = (row + " " + word).strip()
            if draw.textbbox((0, 0), candidate, font=value_font)[2] <= 820:
                row = candidate
            else:
                if row:
                    value_lines.append(row)
                row = word
        if row:
            value_lines.append(row)
        for index, line in enumerate(value_lines[:2]):
            draw.text((120, y + 53 + index * 34), line, font=value_font, fill=navy)
        y += 140

    draw.rounded_rectangle((88, 1160, 992, 1240), radius=18, fill=red)
    draw.text((540, 1200), "DÉTAILS ET CANDIDATURE", font=font(27, True),
              fill="white", anchor="mm")
    draw.text((540, 1270), "Source : Alwadifa Maroc", font=font(19),
              fill="#596579", anchor="mm")
    output = BytesIO()
    image.save(output, format="JPEG", quality=90, optimize=True)
    output.seek(0)
    return output


def telegram_send_photo(photo, caption):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    response = requests.post(
        url,
        data={"chat_id": CHAT_ID, "caption": caption[:1000]},
        files={"photo": ("concours.jpg", photo, "image/jpeg")},
        timeout=60,
    )
    response.raise_for_status()
    if not response.json().get("ok"):
        raise RuntimeError("Telegram a refusé l'envoi de l'affiche.")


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
        details = get_detail_text(url)
        poster = make_poster(title, details)
        telegram_send_photo(poster, f"📢 {title}")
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
