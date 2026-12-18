"""Hourly public promotion monitor. Python 3.11+, no dependencies."""
import argparse
import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

UTC = timezone.utc
LOG = logging.getLogger("voucher-monitor")
OFFICIAL = "training.linuxfoundation.org"
BUNDLE_URL = "https://training.linuxfoundation.org/certification/cka-cks-exam-bundle/"
MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE = rf"{MONTH}\s+\d{{1,2}},?\s+20\d{{2}}"
DATE_RE = re.compile(DATE, re.I)
BUNDLE = re.compile(r"\bbundles?\b|\bkubestronaut\b|\bcertification pathways?\b", re.I)
PROMO = re.compile(r"sale|discount|promo|sav(?:e|ings)|black.friday|cyber.week|cyber.monday|flash|birthday|deal|offer", re.I)
CODE = re.compile(r"\b(?i:coupon(?:\s+code)?|promo(?:tional)?\s+code|copy\s+code|use\s+code|with\s+code|code)\s*[:\-]?\s*([A-Z0-9][A-Z0-9_-]{3,30})\b")
PERCENT = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*%")
UP_TO = re.compile(r"(?:up\s*to|upto|as\s+much\s+as)\s*\d", re.I)
EXPIRED = re.compile(r"\b(?:expired|ended|no longer (?:active|valid)|sold out)\b", re.I)
DATE_RANGE = re.compile(rf"(?:between|from|valid\s+(?:from)?|starts?\s+on)\s+({DATE})\s*,?\s*(?:and|to|through|until|[-–—])\s+({DATE})", re.I)
END = re.compile(rf"(?:offer\s+(?:ends?|extended\s+until)|ends?\s+(?:on\s+)?|expires?\s*:?\s*(?:on\s+)?|valid\s+(?:until|through)|deadline\s*:?|extended\s+until|ends?\s*:|until)\s*({DATE})", re.I)
SHORT_RANGE = re.compile(rf"({MONTH})\s+(\d{{1,2}})\s*[-–—]\s*(?:( {MONTH})\s+)?(\d{{1,2}}),?\s+(20\d{{2}})", re.I | re.X)
# Range without a year on the first date, but explicit year on the second.
CROSS_RANGE = re.compile(rf"(?:between|from)\s+({MONTH}\s+\d{{1,2}})\s+(?:and|to|through|until|[-–—])\s+({DATE})", re.I)


class Page(HTMLParser):
    """Keep heading / paragraph / list / table boundaries and links."""
    blocks = {"h1","h2","h3","h4","h5","h6","p","li","tr","div","section","article","main","br"}
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.rows, self.links, self.buf = [], [], []
        self.tag = ""
        self.skip = 0
        self.anchor = None
        self.anchor_text = []
        self.feed(html)
        self.flush()

    def flush(self):
        s = " ".join("".join(self.buf).split())
        if s:
            self.rows.append((self.tag, s))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script","style","noscript","svg","nav","footer","header"}:
            self.skip += 1
        if self.skip:
            return
        if tag in self.blocks:
            self.flush()
            self.tag = tag
        if tag in {"td","th"}:
            self.buf.append(" | ")
        if tag == "a":
            self.anchor = dict(attrs).get("href")
            self.anchor_text = []

    def handle_endtag(self, tag):
        if self.skip:
            if tag in {"script","style","noscript","svg","nav","footer","header"}:
                self.skip -= 1
            return
        if tag == "a" and self.anchor:
            self.links.append((self.anchor, " ".join("".join(self.anchor_text).split())))
            self.anchor = None
        if tag in self.blocks:
            self.flush()
            self.tag = ""

    def handle_data(self, data):
        if not self.skip:
            self.buf.append(data)
            if self.anchor:
                self.anchor_text.append(data)


@dataclass(frozen=True)
class Deal:
    name: str
    code: str
    percent: float
    expires: datetime
    source: str
    start: datetime | None = None

    @property
    def key(self):
        # Same code/discount across sources and all categories is one campaign.
        return hashlib.sha256(f"{self.code.upper()}|{self.percent:g}".encode()).hexdigest()[:24]


def parse_date(s):
    s = s.replace(",", "")
    for fmt in ("%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s.replace("Sept ", "Sep "), fmt).replace(tzinfo=UTC)
        except ValueError:
            pass
    raise ValueError("Unrecognized date")


def dates(text):
    """Only explicit promotion validity windows. Never use publication dates."""
    # Prefer purchase restrictions; other dates may be gift-redemption windows.
    m = re.search(r"restrictions\s*:", text, re.I)
    if m:
        text = text[m.end():].split(". ")[0]
    pairs = DATE_RANGE.findall(text)
    if pairs:
        a,b = pairs[0]
        start,end = parse_date(a),parse_date(b)
    elif (m := CROSS_RANGE.search(text)):
        end = parse_date(m[2])
        start = parse_date(f"{m[1]} {end.year}")
        if start > end:
            start = start.replace(year=start.year-1)
    elif (m := END.search(text)):
        start,end = None,parse_date(m[1])
    elif (m := SHORT_RANGE.search(text)):
        start = parse_date(f"{m[1]} {m[2]} {m[5]}")
        end = parse_date(f"{m[3] or m[1]} {m[4]} {m[5]}")
    else:
        return None, None
    # Explicit midnight or hour cutoff, otherwise end of given UTC date.
    cutoff = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\s*(?:UTC|GMT)\b", text, re.I)
    end = end.replace(hour=int(cutoff[1]), minute=int(cutoff[2]), second=59) if cutoff else end + timedelta(days=1,seconds=-1)
    return start,end


def active(start,end,now):
    return end is not None and now <= end and (start is None or now >= start)


def in_scope(name, cfg):
    if not BUNDLE.search(name) and not re.search(r"companion courses|certification\s*\+|(?:CKA|CKAD|CKS|KCNA|KCSA|LFCA|LFCS)\s*\+\s*(?:CKA|CKAD|CKS|KCNA|KCSA|LFCA|LFCS)",name,re.I):
        return False
    if cfg["scope"] == "cka_cks":
        if not (re.search(r"\bCKA\b",name,re.I) and re.search(r"\bCKS\b",name,re.I)):
            return False
    return all(term.casefold() in name.casefold() for term in cfg.get("include_terms", []))


def extract(page, url, cfg, now):
    """Extract exact percent + coupon + scope + explicit date.
    Conservative: no checkout simulation, no 'up to' or historical section alerts.
    """
    rows = page.rows
    official = urlsplit(url).hostname == OFFICIAL
    full = "\n".join(s for _,s in rows)
    global_start,global_end = dates(full) if official else (None,None)
    results = []
    # Treat each heading as separate scope. Allow next short paragraph to hold
    # category discount/code; never inherit an unrelated heading's percent.
    headings = [i for i,(tag,_) in enumerate(rows) if tag.startswith("h")]
    # Official landing pages have group headings and immediately following terms.
    # Tracker campaign headings can cover multiple lists; expired headings block
    # all subordinate items. Require explicit dates in each tracker section.
    if official:
        groups = [(i, min(i+5, next((j for j in headings if j>i),len(rows)))) for i in headings]
        # Also detect standalone direct offer statements.
        groups += [(i,i+1) for i,(_,s) in enumerate(rows) if BUNDLE.search(s)]
    else:
        starts = [i for i,(tag,_) in enumerate(rows) if tag in {"h1","h2","h3"}]
        groups = [(i,next((j for j in starts if j>i),len(rows))) for i in starts]
    for a,b in groups:
        title = rows[a][1]
        body = " ".join(s for _,s in rows[a:b])
        if EXPIRED.search(title) or re.search(r"\b(?:offer|sale|promotion|coupon)\s+(?:has\s+)?(?:expired|ended)\b",body,re.I):
            continue
        start,end = (global_start,global_end) if official else dates(body)
        if not active(start,end,now):
            continue
        if official:
            # Capture named products listed beneath an official bundle category.
            # Stop at the next category or a distinct promotion heading.
            child_names = []
            if BUNDLE.search(title) and re.search(r"bundles?\s*\(\d+\)|power bundles|cert only bundles|cert and course bundles",title,re.I):
                for j in headings:
                    if j<=a:
                        continue
                    child=rows[j][1]
                    if re.search(r"bundles?\s*\(\d+\)|\bsave\s+\d|\bterms\b|\bconditions\b",child,re.I):
                        break
                    if in_scope(child,cfg):
                        child_names.append(child)
            if not in_scope(title,cfg) and not child_names:
                # Sitewide statements may qualify only when bundles are explicitly included.
                if not (cfg["scope"]=="all_bundles" and not cfg.get("include_terms") and re.search(r"\bsitewide\b",body,re.I) and BUNDLE.search(body)):
                    continue
            quotes = [body]
        else:
            # Coupon tracker: each individual offer paragraph/list item must
            # mention bundles and exact percent, not the sale's headline maximum.
            quotes = [s for _,s in rows[a:b] if in_scope(s,cfg)]
        for quote in quotes:
            if UP_TO.search(quote) or EXPIRED.search(quote):
                continue
            # A single exact percent and a single coupon code are required.
            percentages = {float(x) for x in PERCENT.findall(quote)}
            codes = set(CODE.findall(quote))
            if len(percentages)!=1 or len(codes)!=1:
                continue
            percent = percentages.pop()
            code = codes.pop()
            if not (cfg["minimum_discount"] <= percent < 100):
                continue
            if code in {"SAVE","COPY","WITH","HERE","CHECKOUT","BUNDLE","CODE","DISCOUNT"}:
                continue
            name = (title + (": " + "; ".join(child_names[:8]) if child_names else "")) if official else quote[:180]
            results.append(Deal(name,code,percent,end,url,start))
    # Detect sitewide promo explicitly mentioning bundles in the actual terms.
    # Limit percent/code to a single direct statement and adjacent short lines.
    if official and active(global_start,global_end,now) and cfg["scope"]=="all_bundles" and not cfg.get("include_terms"):
        if BUNDLE.search(full) and re.search(r"\bsitewide\b",full,re.I):
            for i,(_,s) in enumerate(rows):
                if not re.search(r"\bsitewide\b",s,re.I):
                    continue
                snippet = " ".join(x for _,x in rows[max(0,i-1):i+3])
                if UP_TO.search(snippet):
                    continue
                ps = set(PERCENT.findall(snippet))
                cs = set(CODE.findall(snippet))
                if len(ps)==1 and len(cs)==1 and cfg["minimum_discount"]<=float(next(iter(ps)))<100:
                    results.append(Deal("Sitewide offer including bundles",next(iter(cs)),float(next(iter(ps))),global_end,url,global_start))
    return results


def fetch(url):
    req = Request(url, headers={"User-Agent":"CertificationVoucherMonitor/1.0 (personal hourly price alert)", "Accept":"text/html"})
    with urlopen(req,timeout=18) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}")
        final = response.geturl()
        data = response.read(4_000_001)
        if len(data)>4_000_000:
            raise RuntimeError("Page too large")
        return Page(data.decode(response.headers.get_content_charset() or "utf-8",errors="replace")),final


def discover(page, base):
    for href, label in page.links:
        url = urljoin(base,href).split("#")[0].split("?")[0]
        p = urlsplit(url)
        if p.scheme!="https" or p.hostname not in {OFFICIAL,"hubs.la"}:
            continue
        if PROMO.search(p.path+" "+label) and not re.search(r"/(?:tag|category|author|certification|training|resources)/",p.path):
            if p.path not in {"/","/blog/"}:
                yield url


def collect(cfg,now):
    deals, failures, successful = [], [], 0
    queue = list(dict.fromkeys(cfg["official_discovery"]+cfg["official_campaigns"]+cfg["trackers"]))
    seen = set()
    discovered = 0
    while queue:
        url=queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            page,final=fetch(url)
            if urlsplit(final).hostname not in {OFFICIAL,"github.com","kube.promo","www.kube.promo"}:
                raise RuntimeError("Unexpected final hostname")
            if not page.rows:
                raise RuntimeError("No readable text")
            results=extract(page,final,cfg,now)
            deals.extend(results)
            successful+=1
            LOG.info("%s: %d qualifying candidates",url,len(results))
            if urlsplit(final).hostname==OFFICIAL:
                for link in discover(page,final):
                    if link not in seen and link not in queue and discovered<cfg["max_discovered_pages"]:
                        queue.append(link)
                        discovered+=1
        except Exception as exc:
            failures.append(url)
            LOG.warning("Source unavailable or parse failed: %s (%s)",url,type(exc).__name__)
    # Prefer official source evidence; consolidate names with same code/discount.
    grouped={}
    for d in deals:
        grouped.setdefault(d.key,[]).append(d)
    merged=[]
    for records in grouped.values():
        records.sort(key=lambda x: (urlsplit(x.source).hostname!=OFFICIAL,-x.expires.timestamp()))
        best=records[0]
        names="; ".join(dict.fromkeys(x.name for x in records if x.source==best.source))
        merged.append(Deal(names[:350],best.code,best.percent,best.expires,best.source,best.start))
    return merged,failures,successful


def configured():
    channels=[]
    if os.getenv("NTFY_URL"):
        channels.append("ntfy")
    gmail=[os.getenv(k) for k in ("GMAIL_USER","GMAIL_APP_PASSWORD","EMAIL_TO")]
    if any(gmail) and not all(gmail):
        raise ValueError("Set all three Gmail secrets or none")
    if all(gmail):
        channels.append("gmail")
    return channels


def notify(channel, title, body, link):
    if channel=="ntfy":
        url=os.environ["NTFY_URL"]
        parts=urlsplit(url)
        if parts.scheme!="https" or parts.username or parts.password or not parts.path.strip("/"):
            raise ValueError("NTFY_URL must be an HTTPS topic URL")
        headers={"Title":title,"Priority":"high","Tags":"tada,moneybag","Click":link}
        if token:=os.getenv("NTFY_TOKEN"):
            headers["Authorization"]="Bearer "+token
        # No redirects: avoid sending the token to a different host.
        from urllib.request import build_opener, HTTPRedirectHandler
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):
                return None
        with build_opener(NoRedirect()).open(Request(url,data=body.encode(),headers=headers,method="POST"),timeout=20) as resp:
            if not 200<=resp.status<300:
                raise RuntimeError("ntfy notification failed")
    elif channel=="gmail":
        msg=EmailMessage()
        msg["From"]=os.environ["GMAIL_USER"]
        msg["To"]=os.environ["EMAIL_TO"]
        msg["Subject"]=title
        msg.set_content(body+"\n\n"+link)
        with smtplib.SMTP_SSL("smtp.gmail.com",465,context=ssl.create_default_context(),timeout=20) as smtp:
            smtp.login(os.environ["GMAIL_USER"],os.environ["GMAIL_APP_PASSWORD"].replace(" ",""))
            smtp.send_message(msg)
    else:
        raise ValueError("Unknown channel")


def save_state(path,state):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(state,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    temp.replace(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=["scan","dry-run","test"],default="scan")
    parser.add_argument("--config",type=Path,default=Path("config.json"))
    parser.add_argument("--state",type=Path,default=Path("state/alerts.json"))
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    cfg=json.loads(args.config.read_text())
    if cfg["scope"] not in {"all_bundles","cka_cks"} or not 0<cfg["minimum_discount"]<100:
        parser.error("Invalid config scope or threshold")
    channels=configured() if args.mode!="dry-run" else []
    if not channels and args.mode!="dry-run":
        parser.error("Configure NTFY_URL and/or the Gmail secrets")
    if args.mode=="test":
        failed=False
        for c in channels:
            try:
                notify(c,"Voucher monitor test","Test only: notifications work. No real voucher was detected.",BUNDLE_URL)
                LOG.info("%s test sent",c)
            except Exception as exc:
                LOG.error("%s test failed (%s)",c,type(exc).__name__)
                failed=True
        return int(failed)
    now=datetime.now(UTC)
    deals,failures,successful=collect(cfg,now)
    if not successful:
        LOG.error("All sources failed; no conclusions possible.")
        return 1
    state=json.loads(args.state.read_text()) if args.state.exists() else {"sent":{}}
    if not isinstance(state.get("sent"),dict):
        raise ValueError("Invalid alert state; refusing to reset history")
    error=False
    for deal in deals:
        title=f"Linux Foundation bundle: {deal.percent:g}% off"
        kl=deal.expires.astimezone(timezone(timedelta(hours=8)))
        body=f"{deal.name}\nDiscount: {deal.percent:g}%\nVoucher: {deal.code}\nEnds: {kl:%Y-%m-%d %H:%M} MYT\nSource: {deal.source}\nPublished offer; confirm eligibility and final price at checkout."
        LOG.info("%s | %s | %s",title,deal.code,deal.source)
        if args.mode=="dry-run":
            continue
        # Channel-level dedup: retries failed channels without repeating successful ones.
        sent=state["sent"].setdefault(deal.key,{})
        for channel in channels:
            if channel in sent:
                continue
            try:
                notify(channel,title,body,deal.source)
                sent[channel]=now.isoformat()
                save_state(args.state,state)
                LOG.info("%s alert sent",channel)
            except Exception as exc:
                LOG.error("%s notification failed (%s)",channel,type(exc).__name__)
                error=True
    LOG.info("Scan complete: %d eligible campaigns; %d source failures",len(deals),len(failures))
    # Partial source failures are visible in logs; total failure fails the job.
    return int(error)


if __name__=="__main__":
    raise SystemExit(main())
