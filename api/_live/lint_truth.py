#!/usr/bin/env python3
"""Offline fixture truth and first-party JS lint; python3 -I tools/lint_truth.py."""
import argparse
import ast
import json
from pathlib import Path
import re
import sys
import unittest
from urllib.parse import unquote, urlsplit, parse_qsl

ROOT = Path(__file__).resolve().parents[1]
SEVERITY = re.compile(r'\b(?:catastrophic|catastrophe|massive|devastating|devastation|apocalyptic|disastrous|horrific|terrifying|dire|calamitous)\b', re.I)
READINESS_FILES = {'kit.json', 'guidance.json', 'readiness-rules.json'}
FEAR = re.compile(r'\b(?:alarming|frightening|scary|dreadful|nightmarish|horrifying|fearsome|panic-inducing|doom-laden)\b', re.I)
HTTP_URL = re.compile(r'https?://[^\s<>"\x27`]+', re.I)
COMMERCE = re.compile(r'\b(?:buy|shop|purchase|affiliate|referral|product[ _-]?(?:url|link)s?|shopping)\b', re.I)
SHOPS = {'amzn.to', 'amazon.com', 'amazon.co.uk', 'amazon.ca', 'ebay.com', 'walmart.com',
         'target.com', 'bestbuy.com', 'homedepot.com', 'lowes.com', 'rei.com', 'costco.com',
         'aliexpress.com', 'etsy.com', 'unchartedsupplyco.com', 'jackery.com', 'ecoflow.com',
         'goalzero.com', 'generac.com', 'avantlink.com', 'shareasale.com', 'linksynergy.com',
         'anrdoezrs.net', 'tkqlhce.com', 'go2cloud.org', 'imp.i384100.net'}


def product_links(value, context=''):
    """Offline URL/context classifier; official sources are not shopping links."""
    bad = []
    for match in HTTP_URL.finditer(value.replace('&amp;', '&')):
        url = match.group().rstrip('.,;:)')
        try:
            p = urlsplit(url); host = (p.hostname or '').lower(); path = unquote(p.path).lower()
            query = {k.lower(): v.lower() for k, v in parse_qsl(p.query)}
        except ValueError:
            continue  # Malformed source URLs belong to schema validation.
        affiliate = any(k in {'tag', 'aff', 'affid', 'aff_id', 'affiliate', 'affiliate_id', 'referral', 'ref'}
                        or k.startswith(('aff_', 'affiliate_')) for k in query)
        affiliate |= any('affiliate' in v for k, v in query.items() if k.startswith('utm_'))
        shop = any(host == d or host.endswith('.' + d) for d in SHOPS)
        shop |= bool(re.match(r'^(?:shop|store|buy)\.', host))
        # USGS and NWS "products" are issuer data, not commercial products.
        commercial_path = host not in {'api.weather.gov', 'earthquake.usgs.gov'} and bool(
            re.search(r'/(?:products?|shop|store|collections|cart|checkout|dp|gp/product)(?:/|$)', path))
        contextual = bool(COMMERCE.search(context) or COMMERCE.search(HTTP_URL.sub('', value)))
        if affiliate or shop or commercial_path or contextual:
            bad.append(url)
    return bad
QUAKE = r'\b(?:earthquakes?|quakes?|aftershocks?|temblors?)\b'
PREDICTION = re.compile(
    rf'(?:\b(?:predict(?:s|ed|ing|ion|ions)?|forecast(?:s|ed|ing)?|expect(?:s|ed)?|anticipat(?:e|es|ed)|imminent|likely|probability|chance)\b.{{0,100}}{QUAKE}'
    rf'|{QUAKE}.{{0,100}}\b(?:will|going to|due|expected|predicted|forecast|imminent|likely|probability|chance)\b)', re.I)
COUNTRIES = ('United States|United Kingdom|United Arab Emirates|Saudi Arabia|South Korea|North Korea|'
             'China|Russia|Iran|Israel|Ukraine|Japan|Taiwan|India|Pakistan|France|Germany|Canada|Australia|'
             'Brazil|Mexico|Turkey|Türkiye|Yemen|Syria|Iraq|Qatar|Egypt|Indonesia|Singapore|Netherlands|'
             'Italy|Spain|Poland|South Africa|Vietnam|Philippines|Argentina|Chile|Norway|Sweden|Finland|'
             'Switzerland|New Zealand|Malaysia|Thailand|Bangladesh|Nigeria|Kenya|Ethiopia|Sudan|'
             'Afghanistan|Belarus|Cuba|Venezuela|Myanmar|Lebanon|Jordan|Oman|Kuwait|Bahrain|US|USA|UK|UAE')
COUNTRY_ACTOR = re.compile(rf'\b({COUNTRIES})(?:\s+[’\']s)?\s+(?:(?:government|authorities|officials|regulator|ministry)\s+)?'
    r'(?:announc\w*|impos\w*|ban\w*|launch\w*|approv\w*|restrict\w*|sanction\w*|attack\w*|invad\w*|block\w*|halt\w*|export\w*|deploy\w*|warn\w*|rais\w*|cut\w*|sign\w*|suspend\w*|clos\w*)\b', re.I)
# Values in these fields are identifiers/metadata rather than displayed narrative.
NON_NARRATIVE = {'id', 'event_id', 'evidence_id', 'evidence_ids', 'item_id', 'rule_id', 'question_id',
    'link_id', 'source_id', 'scenario_id', 'url', 'href', 'raw_file', 'card_path', 'frozen_copy',
    'body_sha256', 'file_sha256', 'sha256_received', 'domain', 'kind', 'status', 'lenses', 'watch_hits',
    'watch_keys', 'match_key', 'type', 'precision', 'iso', 'published', 'fetched', 'built_at',
    'published_at', 'fetched_at', 'last_read', 'time', 'read_health', 'accent', 'accent_token'}
QUOTED_FIELDS = {'quote', 'decision_quote', 'class', 'class_term', 'issuer_text', 'published_text',
                 'issuer_time_text', 'first_report_text', 'at_text'}


def row_id(obj, fallback):
    for key in ('id', 'event_id', 'evidence_id', 'question_id', 'link_id', 'scenario_id', 'item_id'):
        if isinstance(obj.get(key), str) and obj[key]:
            return obj[key]
    return fallback


def own_voice(value):
    # Only drop inline quotes when there is explicit nearby attribution.
    if re.search(r'\b(?:says?|said|states?|reported|according to|issuer|USGS|NWS|NOAA)\b|[’\']s (?:words|numbers)', value, re.I):
        value = re.sub(r'"[^"\n]*"|“[^”\n]*”', '', value)
    return value


def truth_phrases(value):
    findings = []
    value = own_voice(value)
    for sentence in re.split(r'(?<=[.!?;])\s+|\n', value):
        match = SEVERITY.search(sentence)
        if match:
            findings.append(('FAIL', 'severity adjective in our voice: ' + match.group(0)))
        # Negation applies to the prediction statement, not the whole paragraph.
        clean = re.sub(r'\b(?:no|not|never|without)\s+(?:an?\s+)?(?:earthquake\s+|quake\s+)?(?:predictions?|forecasts?)\b', '', sentence, flags=re.I)
        clean = re.sub(r'\b(?:cannot|can\s*not|can\x27t|do not|don\x27t|never)\s+(?:predict|forecast)\b[^.;]*', '', clean, flags=re.I)
        if not re.search(r'\b(?:we|our|NexusWatch)\b', clean, re.I) and (re.search(r'\bUSGS\b', clean) or re.search(r'\b(?:posted|published|issued)\b', clean, re.I)):
            clean = re.sub(r'\bAftershock Forecast\b', 'issuer product', clean, flags=re.I)
        if PREDICTION.search(clean):
            # Descriptive attribution to an existing issuer forecast is permitted;
            # a first-person prediction cannot hide behind an issuer name.
            attributed = re.search(r'\b(?:USGS[’\']s|according to USGS|USGS (?:says|reports|forecast)|issuer[’\']s)\b', clean, re.I)
            first_person = re.search(r'\b(?:we|our|NexusWatch)\b', clean, re.I)
            if not attributed or first_person and not re.search(r'not ours|not our(?:s| prediction)|not by us', clean, re.I):
                findings.append(('FAIL', 'quake-prediction phrasing in our voice'))
    return findings


def lint_document(doc, actors, filename=''):
    findings = []
    patterns = [(name, re.compile(r'(?<!\w)' + re.escape(name) + r'(?!\w)', re.I)) for name in actors]

    # Inspect every field, including source URLs, metadata and quoted material.
    # Narrative exclusions below must never hide VIEW leakage or shopping links.
    def policy(value, path='$', rid='$', context=''):
        if isinstance(value, dict):
            rid = row_id(value, rid if rid != '$' else path)
            if value.get('kind') == 'VIEW' and not (
                    filename == 'kit.json' and value.get('owner_stated') is True
                    and value.get('sample') is False
                    and any(isinstance(value.get(k), str) and value[k].strip() for k in ('text', 'title', 'statement'))):
                findings.append((rid, 'FAIL', 'VIEW allowed only on explicit owner_stated:true, sample:false kit stance lines'))
            local = ' '.join(str(value.get(k, '')) for k in ('label', 'title', 'purpose', 'rel'))
            for key, child in value.items():
                key_context = 'product link' if re.search(r'product|affiliate|shopping|purchase', key, re.I) else key
                policy(child, f'{path}.{key}', rid, f'{context} {key_context} {local}')
        elif isinstance(value, list):
            for i, child in enumerate(value):
                policy(child, f'{path}[{i}]', rid, context)
        elif isinstance(value, str):
            findings.extend((rid, 'FAIL', f'{path}: product/affiliate HTTP(S) link prohibited: {url}')
                            for url in product_links(value, context))
    policy(doc)

    def walk(value, path='$', sample=False, rid='$', quoted=False, readiness=False):
        if isinstance(value, dict):
            rid = row_id(value, rid if rid != '$' else path)
            readiness = readiness or isinstance(value.get('lenses'), list) and 'readiness' in value['lenses']
            # Inherit sample through nested claims: sample:false cannot launder a sample parent.
            sample = sample or value.get('sample') is True
            for key, child in value.items():
                if key in NON_NARRATIVE or key.startswith('_') or key == 'meta':
                    continue
                issuer_title = key == 'title' and value.get('issuer') == 'USGS' and value.get('sample') is not True
                walk(child, f'{path}.{key}', sample, rid, quoted or key in QUOTED_FIELDS or key == 'source' or issuer_title, readiness)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                walk(child, f'{path}[{i}]', sample, rid, quoted, readiness)
        elif isinstance(value, str):
            if sample:
                for name, pattern in patterns:
                    if pattern.search(value):
                        findings.append((rid, 'FAIL', f'{path}: real actor in sample item: {name}'))
                match = COUNTRY_ACTOR.search(value)
                if match or path.rsplit('.', 1)[-1] in {'actor', 'actor_name'} and re.fullmatch(COUNTRIES, value, re.I):
                    findings.append((rid, 'WARN', f'{path}: country is an actor in a sample item; use a generic actor'))
            if not quoted:
                findings.extend((rid, level, f'{path}: {message}') for level, message in truth_phrases(value))
                match = FEAR.search(own_voice(value)) if readiness else None
                if match:
                    findings.append((rid, 'FAIL', f'{path}: fear adjective in readiness copy: {match.group()}'))
    walk(doc, readiness=Path(filename).name in READINESS_FILES)
    return findings


# A deliberately conservative lexer, not a JavaScript parser. Unknown dynamic HTML
# requires review; unknown request targets fail. Comments/quoted URLs are not calls.